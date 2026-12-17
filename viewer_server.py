"""Tiny local HTTP server for the CASC Unpacker (stdlib only).

Everything is read straight out of the Warcraft III CASC store (no extracted copy):
  * the file list comes from CascStorage.files()  (an in-memory virtual tree)
  * file bytes are read on demand: index lookup -> BLTE decode (wc3files)
"""
from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from gltf_export import glb_to_gltf_folder
from viewer_core import NoGeometry, core, describe_model

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")


def _app_dir():
    """Folder the exe sits in (or the script folder when run from source)."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


# kept only so old absolute paths (…\CASC\extracted\…\x.mdx) still normalise
EXTRACTED = os.environ.get("MDXVIEWER_EXTRACTED") or os.path.join(_app_dir(), "extracted")
core.set_extracted_root(EXTRACTED)

IMG_EXT = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".dds", ".blp", ".tga", ".ico"}
AUDIO_EXT = {".mp3", ".ogg", ".flac", ".wav"}
VIDEO_EXT = {".mp4", ".webm", ".mkv", ".avi", ".wmv", ".mov", ".mpg", ".mpeg"}
TEXT_EXT = {".txt", ".slk", ".fdf", ".j", ".lua", ".ini", ".md", ".csv", ".xml", ".json",
            ".html", ".htm", ".log", ".cfg", ".wts", ".ai", ".pld", ".mmp", ".shd", ".lsp",
            ".doo", ".imp", ".toc", ".mdl", ".jass", ".w3t", ".w3r", ".srt"}

KIND_BY_EXT = {".mdx": "model"}
KIND_BY_EXT.update({e: "image" for e in IMG_EXT})
KIND_BY_EXT.update({e: "audio" for e in AUDIO_EXT})
KIND_BY_EXT.update({e: "video" for e in VIDEO_EXT})
KIND_BY_EXT.update({e: "text" for e in TEXT_EXT})

MIME = {
    ".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".flac": "audio/flac", ".wav": "audio/wav",
    ".mp4": "video/mp4", ".webm": "video/webm", ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo", ".wmv": "video/x-ms-wmv", ".mov": "video/quicktime",
    ".mpg": "video/mpeg", ".mpeg": "video/mpeg",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
    ".bmp": "image/bmp", ".webp": "image/webp",
}

# ------------------------------------------------------------------ state
_ready = threading.Event()
_entries = {}        # rel -> RootEntry        ('War3.w3mod/Units/…')
_dirs = {}           # rel dir -> set(child dir names)
_dirset = set()      # every directory path (for file_info)
_files = {}          # rel dir -> [rel file paths]
_size_cache = {}     # content_key -> bytes
_kind_cache = {}     # rel -> kind (for unknown extensions)
_mtime_cache = {}
_stats = {"count": 0, "gb": 0.0, "unique": 0}


def _norm(rel):
    """Normalise a user path to 'War3.w3mod/Units/…' (relative to the CASC root)."""
    p = (rel or "").strip().replace("\\", "/")
    base = os.path.abspath(EXTRACTED).replace("\\", "/").lower()
    if p.lower().startswith(base + "/"):
        p = p[len(base) + 1:]
    p = p.strip("/")
    parts = [x for x in p.split("/") if x and x not in (".", "..")]
    return "/".join(parts)


def _size_of(entry):
    ck = entry.content_key
    n = _size_cache.get(ck)
    if n is None:
        try:
            n = int(core.storage.encoding.size_of(bytes.fromhex(ck)))
        except Exception:  # noqa: BLE001
            n = 0
        _size_cache[ck] = n
    return n


def _mtime_of(entry):
    ck = entry.content_key
    if ck in _mtime_cache:
        return _mtime_cache[ck]
    t = 0
    try:
        st = core.storage
        located = st.index.find(st.encoding.find(bytes.fromhex(ck)))
        path = os.path.join(st.data_path, "data", f"data.{located.archive:03d}")
        t = int(os.path.getmtime(path))
    except Exception:  # noqa: BLE001
        pass
    _mtime_cache[ck] = t
    return t


def read_bytes(rel):
    """Bytes of a file in the CASC store."""
    _ensure_ready()
    rel = _norm(rel)
    entry = _entries.get(rel)
    if entry is None:
        raise FileNotFoundError(rel)
    with core.lock:
        return core.storage.read(entry)


def _is_text(head):
    if not head:
        return True
    if b"\x00" in head:
        return False
    printable = sum(1 for c in head if c in (9, 10, 13) or c >= 32)
    return printable / len(head) > 0.92


def kind_of(rel, ext=None):
    _ensure_ready()
    rel = _norm(rel)
    if ext is None:
        ext = os.path.splitext(rel)[1].lower()
    k = KIND_BY_EXT.get(ext)
    if k:
        return k
    if rel in _kind_cache:
        return _kind_cache[rel]
    k = "other"
    try:
        entry = _entries.get(rel)
        if entry is not None and _size_of(entry) <= 300_000:
            if _is_text(read_bytes(rel)[:4096]):
                k = "text"
    except Exception:  # noqa: BLE001
        pass
    _kind_cache[rel] = k
    return k


def _build_index():
    entries, dirs, files = {}, {}, {}
    for e in core.storage.files():
        rel = e.path.replace(":", "/")
        entries[rel] = e
    for rel in entries:
        parts = rel.split("/")
        for i in range(0, len(parts) - 1):
            parent = "/".join(parts[:i])
            dirs.setdefault(parent, set()).add(parts[i])
        files.setdefault("/".join(parts[:-1]), []).append(rel)
    _entries.clear()
    _entries.update(entries)
    _dirs.clear()
    _dirs.update(dirs)
    _dirset.clear()
    for parent, kids in dirs.items():
        for k in kids:
            _dirset.add((parent + "/" + k).lstrip("/"))
    _files.clear()
    _files.update(files)


def _build_stats():
    seen = set()
    total = 0
    for rel, e in _entries.items():
        ck = e.content_key
        if ck in seen:
            continue
        seen.add(ck)
        total += _size_of(e)
    _stats.update(count=len(_entries), gb=round(total / 1e9, 2), unique=len(seen))


def _warm():
    try:
        if not core.open_casc():
            return
        with core.lock:
            if not _entries:
                _build_index()
        if not _stats["count"]:
            _build_stats()
        _ready.set()
    except Exception:  # noqa: BLE001
        pass


def _ensure_ready(timeout=60):
    if _ready.is_set():
        return True
    if not _ready.is_set():
        _warm()
    return _ready.wait(timeout)


# ----------------------------------------------------------- install path
CONFIG = os.path.join(_app_dir(), "casc_unpacker.json")


def load_config():
    try:
        with open(CONFIG, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001
        return {}


def save_config(cfg):
    try:
        with open(CONFIG, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, ensure_ascii=False, indent=2)
    except OSError:
        pass


def set_install(path):
    """(Re)open the CASC store at `path`, rebuild the index, remember the path."""
    _ready.clear()
    with core.lock:
        _entries.clear()
        _dirs.clear()
        _dirset.clear()
        _files.clear()
        _size_cache.clear()
        _kind_cache.clear()
        _mtime_cache.clear()
    _stats.update(count=0, gb=0.0, unique=0)
    ok = core.open_casc(path)
    if ok:
        with core.lock:
            _build_index()
        _build_stats()
        save_config({"install": core.install_path})
        _ready.set()
    return {"ok": ok, "install": core.install_path, "error": core.casc_error,
            "files": _stats["count"], "gb": _stats["gb"]}


def _file_list():
    _ensure_ready()
    return list(_entries.keys())


# ---------------------------------------------------------------- queries
def tree_list(rel):
    _ensure_ready()
    rel = _norm(rel)
    dirs = sorted(_dirs.get(rel, ()), key=str.lower)
    files = []
    for frel in _files.get(rel, ()):
        name = frel.rsplit("/", 1)[-1]
        e = _entries[frel]
        ext = os.path.splitext(name)[1].lower()
        files.append({"name": name, "size": _size_of(e), "ext": ext, "kind": kind_of(frel, ext)})
    files.sort(key=lambda f: f["name"].lower())
    return {"path": rel, "dirs": dirs, "files": files}


def find_files(q, limit=200):
    _ensure_ready()
    q = (q or "").lower().strip()
    if not q:
        return []
    hits = [p for p in _entries if q in p.lower()]
    hits.sort(key=lambda p: (not p.lower().endswith(".mdx"), len(p)))
    out = []
    for p in hits[:limit]:
        ext = os.path.splitext(p)[1].lower()
        out.append({"rel": p, "ext": ext, "size": _size_of(_entries[p]), "kind": kind_of(p, ext)})
    return out


def file_info(rel):
    _ensure_ready()
    rel = _norm(rel)
    if not rel or rel in _dirset:
        name = rel.rsplit("/", 1)[-1] if rel else "CASC"
        return {"rel": rel, "name": name, "full": rel, "dir": True, "ext": "", "size": 0,
                "mtime": 0, "kind": "dir",
                "items": len(_dirs.get(rel, ())) + len(_files.get(rel, ()))}
    entry = _entries.get(rel)
    if entry is None:
        raise FileNotFoundError(rel)
    ext = os.path.splitext(rel)[1].lower()
    return {"rel": rel, "name": rel.rsplit("/", 1)[-1], "full": rel, "dir": False, "ext": ext,
            "size": _size_of(entry), "mtime": _mtime_of(entry), "kind": kind_of(rel, ext)}


def decode_text(data):
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace"), "utf-16"
    if data[:3] == b"\xef\xbb\xbf":
        return data[3:].decode("utf-8", errors="replace"), "utf-8"
    for enc in ("utf-8", "gb18030"):
        try:
            return data.decode(enc), enc
        except UnicodeDecodeError:
            pass
    return data.decode("latin-1", errors="replace"), "latin-1"


def read_text(rel, max_bytes=400_000):
    data = read_bytes(rel)[:max_bytes]
    text, enc = decode_text(data)
    size = _size_of(_entries[_norm(rel)])
    return {"text": text, "encoding": enc, "truncated": size > len(data), "size": size}


def _png_of(data):
    from wc3files.img import BlpFile, DdsFile, TgaFile, write_png
    if data[:4] in (b"BLP1", b"BLP2"):
        im = BlpFile()
    elif data[:4] == b"DDS ":
        im = DdsFile()
    else:
        im = TgaFile()
    im.read(data)
    return write_png(im.width, im.height, im.get_rgba())


def image_response(data):
    """(mime, bytes) for a png/jpg/gif/bmp/webp or a blp/dds/tga file."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png", data
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg", data
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif", data
    if data[:2] == b"BM":
        return "image/bmp", data
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp", data
    try:
        return "image/png", _png_of(data)
    except Exception:  # noqa: BLE001
        return "application/octet-stream", data


def content_disposition(name):
    """RFC 5987 header so downloads keep the proper file name (not 'raw')."""
    from urllib.parse import quote
    ascii_name = name.encode("ascii", "replace").decode("ascii").replace('"', "_") or "file"
    return f"inline; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name, safe='')}"


# ------------------------------------------------------- temp materialising
_TMP_ROOT = os.path.join(tempfile.gettempdir(), "casc_unpacker_cache")


def materialize(rel):
    """Write a CASC file to a temp file and return its path (needed by os.startfile etc.)."""
    rel = _norm(rel)
    dest = os.path.join(_TMP_ROOT, *rel.split("/"))
    if not os.path.isfile(dest):
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "wb") as fh:
            fh.write(read_bytes(rel))
    return dest


# ------------------------------------------------------- OS integration
class _OPENASINFO(ctypes.Structure):
    _fields_ = [("pcszFile", ctypes.c_wchar_p), ("pcszClass", ctypes.c_wchar_p),
                ("oaifInFlags", ctypes.c_uint)]


def open_with_default(path):
    os.startfile(path)  # noqa: S606


def open_with_dialog(path):
    info = _OPENASINFO(path, None, 0x1 | 0x4)     # OAIF_ALLOW_REGISTRATION | OAIF_EXEC
    try:
        res = ctypes.windll.shell32.SHOpenWithDialog(None, ctypes.byref(info))
        return res == 0
    except Exception:  # noqa: BLE001
        return False


class _OPENFILENAMEW(ctypes.Structure):
    _fields_ = [
        ("lStructSize", ctypes.c_ulong), ("hwndOwner", ctypes.c_void_p),
        ("hInstance", ctypes.c_void_p), ("lpstrFilter", ctypes.c_wchar_p),
        ("lpstrCustomFilter", ctypes.c_wchar_p), ("nMaxCustFilter", ctypes.c_ulong),
        ("nFilterIndex", ctypes.c_ulong), ("lpstrFile", ctypes.c_wchar_p),
        ("nMaxFile", ctypes.c_ulong), ("lpstrFileTitle", ctypes.c_wchar_p),
        ("nMaxFileTitle", ctypes.c_ulong), ("lpstrInitialDir", ctypes.c_wchar_p),
        ("lpstrTitle", ctypes.c_wchar_p), ("Flags", ctypes.c_ulong),
        ("nFileOffset", ctypes.c_ushort), ("nFileExtension", ctypes.c_ushort),
        ("lpstrDefExt", ctypes.c_wchar_p), ("lCustData", ctypes.c_void_p),
        ("lpfnHook", ctypes.c_void_p), ("lpTemplateName", ctypes.c_wchar_p),
        ("pvReserved", ctypes.c_void_p), ("dwReserved", ctypes.c_ulong),
        ("FlagsEx", ctypes.c_ulong),
    ]


def save_dialog(default_name):
    buf = ctypes.create_unicode_buffer(1024)
    buf.value = default_name
    ofn = _OPENFILENAMEW()
    ofn.lStructSize = ctypes.sizeof(_OPENFILENAMEW)
    ofn.lpstrFile = ctypes.cast(buf, ctypes.c_wchar_p)
    ofn.nMaxFile = 1024
    ofn.lpstrTitle = "导出到…"
    ofn.Flags = 0x2 | 0x8 | 0x800 | 0x80000      # OVERWRITEPROMPT|NOCHANGEDIR|PATHMUSTEXIST|EXPLORER
    if ctypes.windll.comdlg32.GetSaveFileNameW(ctypes.byref(ofn)):
        return buf.value
    return None


class _BROWSEINFOW(ctypes.Structure):
    _fields_ = [("hwndOwner", ctypes.c_void_p), ("pidlRoot", ctypes.c_void_p),
                ("pszDisplayName", ctypes.c_wchar_p), ("lpszTitle", ctypes.c_wchar_p),
                ("ulFlags", ctypes.c_uint), ("lpfn", ctypes.c_void_p),
                ("lParam", ctypes.c_void_p), ("iImage", ctypes.c_int)]


def pick_folder(title="选择文件夹"):
    """Native 'browse for folder' dialog. Blocks the calling thread until closed."""
    try:
        shell32 = ctypes.windll.shell32
        ole32 = ctypes.windll.ole32
        try:
            ole32.CoInitializeEx(None, 2)
        except Exception:  # noqa: BLE001
            pass
        bi = _BROWSEINFOW()
        bi.lpszTitle = title
        bi.ulFlags = 0x00000001 | 0x00000010        # RETURNONLYFSDIRS | NEWDIALOGSTYLE
        shell32.SHBrowseForFolderW.restype = ctypes.c_void_p
        pidl = shell32.SHBrowseForFolderW(ctypes.byref(bi))
        if not pidl:
            return None
        buf = ctypes.create_unicode_buffer(520)
        shell32.SHGetPathFromIDListW(pidl, buf)
        ole32.CoTaskMemFree(ctypes.c_void_p(pidl))
        return buf.value or None
    except Exception:  # noqa: BLE001
        return None


def clipboard_file(path):
    """Put a file on the Windows clipboard (so Explorer can paste it)."""
    ps = "Set-Clipboard -LiteralPath '" + path.replace("'", "''") + "'"
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                       creationflags=0x08000000, timeout=30, check=False)
        return True
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------- remote queue
_remote_lock = threading.Lock()
_remote_commands = []


class Handler(BaseHTTPRequestHandler):
    server_version = "CASCUnpacker/1.3"

    # ------------------------------------------------------------- helpers
    def _send(self, code, body=b"", ctype="application/octet-stream", headers=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _glb(self, glb, report, name):
        hdr = json.dumps(report, ensure_ascii=True)
        self._send(200, glb, "model/gltf-binary", {
            "X-Report": urllib.parse.quote(hdr, safe=""),
            "X-Model-Name": urllib.parse.quote(name, safe=""),
        })

    def log_message(self, fmt, *args):
        pass

    # ---------------------------------------------------------------- GET
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        if path in ("/", "/index.html"):
            return self._file(os.path.join(WEB_DIR, "index.html"), "text/html; charset=utf-8")
        if path.startswith("/lib/"):
            name = os.path.basename(path)
            ctype = "application/javascript; charset=utf-8" if name.endswith(".js") else "application/octet-stream"
            return self._file(os.path.join(WEB_DIR, "lib", name), ctype)
        if path == "/api/health":
            h = core.health()
            h["source"] = {"mode": "casc", "count": _stats["count"], "gb": _stats["gb"],
                           "unique": _stats["unique"], "ready": _ready.is_set()}
            h["extracted"] = {"path": EXTRACTED, "exists": os.path.isdir(EXTRACTED),
                              "count": 0, "gb": 0, "unique": 0}
            return self._json(h)
        if path == "/api/tree":
            try:
                return self._json(tree_list((query.get("path") or [""])[0]))
            except Exception as e:  # noqa: BLE001
                return self._json({"error": str(e)}, 400)
        if path == "/api/find":
            try:
                return self._json({"items": find_files((query.get("q") or [""])[0],
                                                       int((query.get("limit") or ["200"])[0]))})
            except Exception as e:  # noqa: BLE001
                return self._json({"error": str(e)}, 400)
        if path == "/api/info":
            try:
                return self._json(file_info((query.get("path") or [""])[0]))
            except Exception as e:  # noqa: BLE001
                return self._json({"error": str(e)}, 400)
        if path == "/api/model_info":
            try:
                rel = _norm((query.get("path") or [""])[0])
                return self._json(describe_model(read_bytes(rel), rel.rsplit("/", 1)[-1]))
            except Exception as e:  # noqa: BLE001
                return self._json({"error": str(e)}, 400)
        if path == "/api/text":
            try:
                return self._json(read_text((query.get("path") or [""])[0]))
            except Exception as e:  # noqa: BLE001
                return self._json({"error": str(e)}, 400)
        if path == "/api/image":
            try:
                rel = _norm((query.get("path") or [""])[0])
                data = read_bytes(rel)
                mime, body = image_response(data)
                base, ext = os.path.splitext(rel.rsplit("/", 1)[-1])
                out_ext = ".png" if mime == "image/png" else (".jpg" if mime == "image/jpeg" else ext.lower())
                return self._send(200, body, mime, {
                    "Content-Disposition": content_disposition(base + out_ext)})
            except Exception as e:  # noqa: BLE001
                return self._json({"error": str(e)}, 400)
        if path == "/api/raw":
            try:
                return self._serve_raw((query.get("path") or [""])[0])
            except Exception as e:  # noqa: BLE001
                return self._json({"error": str(e)}, 400)
        if path == "/api/search":
            if not core.casc_ready:
                return self._json({"items": [], "error": core.casc_error or "CASC not ready"}, 503)
            q = (query.get("q") or [""])[0]
            limit = int((query.get("limit") or ["60"])[0])
            return self._json({"items": core.search(q, limit)})
        if path == "/api/initial":
            if core.initial_mdx:
                try:
                    glb, report = core.convert(core.initial_mdx, core.initial_name or "model.mdx")
                    return self._glb(glb, report, core.initial_name or "model.mdx")
                except NoGeometry as e:
                    return self._json({"error": str(e), "no_geometry": True, "summary": e.summary}, 400)
                except Exception as e:  # noqa: BLE001
                    return self._json({"error": str(e)}, 400)
            return self._send(204)
        if path == "/api/remote/poll":
            with _remote_lock:
                cmds = list(_remote_commands)
                _remote_commands.clear()
            return self._json({"commands": cmds})
        return self._json({"error": "not found"}, 404)

    # --------------------------------------------------------------- POST
    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""

        if path == "/api/convert":
            name = (query.get("name") or ["model.mdx"])[0]
            try:
                glb, report = core.convert(body, name)
                return self._glb(glb, report, name)
            except NoGeometry as e:
                return self._json({"error": str(e), "no_geometry": True, "summary": e.summary}, 400)
            except Exception as e:  # noqa: BLE001
                return self._json({"error": str(e), "type": type(e).__name__}, 400)

        if path == "/api/convert_file":
            try:
                rel = _norm((query.get("path") or [""])[0])
                glb, report = core.convert(read_bytes(rel), rel.rsplit("/", 1)[-1])
                return self._glb(glb, report, rel.rsplit("/", 1)[-1])
            except NoGeometry as e:
                return self._json({"error": str(e), "no_geometry": True, "summary": e.summary}, 400)
            except Exception as e:  # noqa: BLE001
                return self._json({"error": str(e), "type": type(e).__name__}, 400)

        if path == "/api/convert_casc":
            target = (query.get("path") or [""])[0]
            if not core.casc_ready:
                return self._json({"error": core.casc_error or "CASC not ready"}, 503)
            try:
                glb, report = core.convert(read_bytes(target), os.path.basename(_norm(target)))
                return self._glb(glb, report, os.path.basename(_norm(target)))
            except Exception as e:  # noqa: BLE001
                return self._json({"error": f"{type(e).__name__}: {e}"}, 400)

        if path == "/api/texture":
            name = (query.get("name") or ["texture.png"])[0]
            core.add_texture(name, body)
            return self._json({"ok": True, "name": name, "bytes": len(body)})

        if path == "/api/open":
            try:
                rel = _norm((query.get("path") or [""])[0])
                mode = (query.get("mode") or ["default"])[0]
                real = materialize(rel)
                if mode == "choose":
                    ok = open_with_dialog(real)
                else:
                    open_with_default(real)
                    ok = True
                return self._json({"ok": ok, "temp": real})
            except Exception as e:  # noqa: BLE001
                return self._json({"error": f"{type(e).__name__}: {e}"}, 400)

        if path == "/api/export":
            try:
                rel = _norm((query.get("path") or [""])[0])
                data = read_bytes(rel)
                dest = save_dialog(rel.rsplit("/", 1)[-1])
                if not dest:
                    return self._json({"ok": False, "cancelled": True})
                with open(dest, "wb") as fh:
                    fh.write(data)
                return self._json({"ok": True, "dest": dest, "bytes": len(data)})
            except Exception as e:  # noqa: BLE001
                return self._json({"error": f"{type(e).__name__}: {e}"}, 400)

        if path == "/api/export_gltf":
            try:
                rel = (query.get("path") or [""])[0]
                if rel:
                    rel = _norm(rel)
                    data = read_bytes(rel)
                    name = os.path.splitext(rel.rsplit("/", 1)[-1])[0]
                else:
                    data = body
                    name = os.path.splitext((query.get("name") or ["model.mdx"])[0])[0]
                if not data:
                    return self._json({"error": "no model given"}, 400)
                glb, _report = core.convert(data, name + ".mdx")
                dest = pick_folder("选择导出文件夹（会在其中新建 " + name + " 文件夹）")
                if not dest:
                    return self._json({"ok": False, "cancelled": True})
                folder = glb_to_gltf_folder(glb, name, dest)
                return self._json({"ok": True, "dest": folder})
            except Exception as e:  # noqa: BLE001
                return self._json({"error": f"{type(e).__name__}: {e}"}, 400)

        if path == "/api/clipboard":
            try:
                rel = _norm((query.get("path") or [""])[0])
                ok = clipboard_file(materialize(rel))
                return self._json({"ok": ok})
            except Exception as e:  # noqa: BLE001
                return self._json({"error": f"{type(e).__name__}: {e}"}, 400)

        if path == "/api/remote":
            try:
                cmd = json.loads(body.decode("utf-8")) if body else {}
                if not isinstance(cmd, dict) or not cmd.get("action"):
                    return self._json({"error": "need {action: ...}"}, 400)
                with _remote_lock:
                    _remote_commands.append(cmd)
                return self._json({"ok": True, "queued": len(_remote_commands)})
            except Exception as e:  # noqa: BLE001
                return self._json({"error": str(e)}, 400)

        if path == "/api/pick_install":
            try:
                p = pick_folder("请选择 Warcraft III 安装目录（包含 .build.info 的文件夹）")
                if not p:
                    return self._json({"ok": False, "cancelled": True})
                if not os.path.isfile(os.path.join(p, ".build.info")):
                    return self._json({"ok": False, "error": "这个文件夹里没有 .build.info"})
                return self._json(set_install(p))
            except Exception as e:  # noqa: BLE001
                return self._json({"error": str(e)}, 400)

        if path == "/api/set_install":
            try:
                cmd = json.loads(body.decode("utf-8")) if body else {}
                p = cmd.get("path") or (query.get("path") or [""])[0]
                return self._json(set_install(p))
            except Exception as e:  # noqa: BLE001
                return self._json({"error": str(e)}, 400)

        return self._json({"error": "not found"}, 404)

    # --------------------------------------------------------------- raw
    def _serve_raw(self, rel):
        rel = _norm(rel)
        data = read_bytes(rel)
        size = len(data)
        ext = os.path.splitext(rel)[1].lower()
        mime = MIME.get(ext, "application/octet-stream")
        disp = content_disposition(rel.rsplit("/", 1)[-1])
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            a, _, b = rng[6:].partition("-")
            try:
                start = int(a) if a else 0
                end = int(b) if b else size - 1
            except ValueError:
                start, end = 0, size - 1
            end = min(end, size - 1)
            if start > end or start >= size:
                return self._send(416, b"", "text/plain")
            return self._send(206, data[start:end + 1], mime, {
                "Accept-Ranges": "bytes",
                "Content-Range": f"bytes {start}-{end}/{size}",
                "Content-Disposition": disp,
            })
        return self._send(200, data, mime, {"Accept-Ranges": "bytes", "Content-Disposition": disp})

    # -------------------------------------------------------------- static
    def _file(self, file_path, ctype):
        try:
            with open(file_path, "rb") as fh:
                data = fh.read()
        except OSError:
            return self._json({"error": "not found"}, 404)
        self._send(200, data, ctype)


def start_server(port=0):
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd, httpd.server_address[1]


def warm_casc_async():
    threading.Thread(target=_warm, daemon=True).start()
