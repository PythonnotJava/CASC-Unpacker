"""MCP server for CASC Unpacker — lets an LLM browse and drive the Warcraft III asset library.

    python C:\\Users\\25654\\Desktop\\CASC\\mcp\\server.py        # stdio transport (MCP)

It talks to the same data as the desktop viewer:
  * the extracted CASC folder  (C:\\Users\\25654\\Desktop\\CASC\\extracted)
  * MDX parsing / glTF export  (wc3files + gltf_export, same code as the viewer)
  * the running CASC Unpacker window, through /api/remote (show a file, switch animation …)
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CASC = os.path.dirname(HERE)
if CASC not in sys.path:
    sys.path.insert(0, CASC)

from mcp.server import MCPServer
from mcp.types import Icon

import viewer_core as vc
import viewer_server as vs
from gltf_export import glb_to_gltf_folder
from mcp.server.mcpserver import Image
from wc3files import mdl

EXTRACTED = vs.EXTRACTED
core = vc.core
core.set_extracted_root(EXTRACTED)

EXPORTS = os.path.join(CASC, "exports")
EXE = os.path.join(CASC, "CASC Unpacker.exe")


# --------------------------------------------------------------------- helpers
def _rel(path: str) -> str:
    """Normalise any spelling of a path to 'War3.w3mod/Units/...' (relative to extracted/)."""
    p = (path or "").strip().replace("\\", "/")
    base = os.path.abspath(EXTRACTED).replace("\\", "/")
    if p.lower().startswith(base.lower() + "/"):
        p = p[len(base) + 1:]
    elif ":" in p and not (len(p) > 1 and p[1] == ":"):
        p = p.replace(":", "/", 1)
    p = p.strip("/")
    parts = [x for x in p.split("/") if x and x not in (".", "..")]
    return "/".join(parts)


def _bytes(rel: str) -> bytes:
    """Read a file straight out of the CASC store."""
    return vs.read_bytes(rel)


# ---------------------------------------------------------- path resolving
_lower_map = None


def _lower_index():
    """lower-case path -> real path (built once over all ~175k entries)."""
    global _lower_map
    if _lower_map is None:
        m = {}
        for k in vs._entries:
            m.setdefault(k.lower(), k)
        _lower_map = m
    return _lower_map


_LOCALE_MARKS = ("_de.w3mod", "_fr.w3mod", "_es.w3mod", "_ru.w3mod", "_it.w3mod", "_pl.w3mod",
                 "_cz.w3mod", "_ko.w3mod", "_zh.w3mod", "_zhcn.w3mod", "_locales")


def _variant(rel: str) -> str:
    """'sd' (经典 War3.w3mod) | 'hd' (_HD.w3mod) | 'locale' (本地化)"""
    for part in rel.split("/")[1:]:
        low = part.lower()
        if low in ("_hd.w3mod", "_teen.w3mod"):
            return "hd"
        if low in _LOCALE_MARKS or low.endswith(".w3mod"):
            return "locale"
    return "sd"


def _score(rel: str) -> float:
    """Lower = better candidate: SD first, short path, Units first, .mdx first."""
    low = rel.lower()
    v = _variant(rel)
    s = 0.0 if v == "sd" else (30.0 if v == "hd" else 60.0)
    s += len(rel) / 50.0
    if "/units/" in low:
        s -= 10
    if low.endswith(".mdx"):
        s -= 3
    return s


def _clean_path(path: str) -> str:
    p = (path or "").strip().replace("\\", "/").strip("/")
    low = p.lower()
    i = low.find("/extracted/")
    if low.startswith("extracted/"):
        p = p[len("extracted/"):]
    elif i >= 0:
        p = p[i + len("/extracted/"):]
    if len(p) > 1 and p[1] == ":" and p[0].isalpha():
        pass                                   # Windows drive path: leave it
    elif ":" in p:                             # CASC style 'War3.w3mod:Units/…'
        p = p.replace(":", "/")
    parts = [x for x in p.split("/") if x and x not in (".", "..")]
    return "/".join(parts)


def _resolve_candidates(path: str, limit: int = 20):
    """Best-effort candidates for any spelling of a path
    (case-insensitive, missing 'War3.w3mod/' prefix, back slashes, no extension, suffix)."""
    p = _clean_path(path)
    if not p:
        return []
    ents = vs._entries
    lower = _lower_index()
    out, seen = [], set()

    def add(rel):
        if rel and rel not in seen:
            seen.add(rel)
            out.append(rel)

    pl = p.lower()
    for q in (p, "War3.w3mod/" + p, pl, "war3.w3mod/" + pl):
        if q in ents:
            add(q)
        r = lower.get(q)
        if r:
            add(r)
    if out:
        return sorted(out, key=_score)[:limit]

    tails = [pl, "war3.w3mod/" + pl]
    if "." not in pl.rsplit("/", 1)[-1]:
        tails += [t + ".mdx" for t in tails] + [t + ".dds" for t in tails]
    hits = []
    for lk, rel in lower.items():
        for t in tails:
            if lk.endswith("/" + t):
                hits.append(rel)
                break
    if hits:
        return sorted(hits, key=_score)[:limit]

    stem = pl.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    if len(stem) >= 3:
        hits = [rel for lk, rel in lower.items() if stem in lk.rsplit("/", 1)[-1]]
        return sorted(hits, key=_score)[:limit]
    return []


def resolve(path: str) -> str:
    """First candidate, or the bare normalised path when nothing matches."""
    r = _rel(path)
    if not r or r in vs._entries or r in vs._dirset:
        return r
    cands = _resolve_candidates(path)
    return cands[0] if cands else r


def _viewer_port():
    """Port of a running CASC Unpacker (it writes %TEMP%\\casc_unpacker_port.txt), or None."""
    try:
        with open(os.path.join(tempfile.gettempdir(), "casc_unpacker_port.txt"), "r") as fh:
            port = int(fh.read().strip())
    except Exception:  # noqa: BLE001
        return None
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1.5) as r:
            if r.status == 200:
                return port
    except Exception:  # noqa: BLE001
        return None
    return None


def _remote(cmd: dict):
    port = _viewer_port()
    if not port:
        return {"ok": False, "error": "CASC Unpacker 没在运行（先调用 open_in_viewer，或手动打开 CASC Unpacker.exe）"}
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/remote",
        data=json.dumps(cmd).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read())
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)}


def _wait_viewer(seconds=20):
    t0 = time.time()
    while time.time() - t0 < seconds:
        if _viewer_port():
            return True
        time.sleep(0.4)
    return False


def _server_icon():
    try:
        png = os.path.join(CASC, "web", "lib", "logo.png")
        if os.path.isfile(png):
            b64 = base64.b64encode(open(png, "rb").read()).decode("ascii")
            return [Icon(src="data:image/png;base64," + b64, mime_type="image/png", sizes=["64x64"])]
    except Exception:  # noqa: BLE001
        pass
    return None


# ---------------------------------------------------------------------- server
server = MCPServer(
    "casc-unpacker",
    title="CASC Unpacker",
    version="1.1",
    instructions=(
        "Warcraft III（重制版）资源库 + MDX 预览器（CASC Unpacker）的工具集。数据直读本机 CASC，没有解包目录。\n"
        "【结构速记】\n"
        "  根 = War3.w3mod（SD 经典美术，默认用这个）+ x86_64（程序 exe/dll，无关）。\n"
        "  War3.w3mod 下：Units/<种族>/<名字>/<名字>.mdx（Human、Orc、NightElf、Undead、Creeps、Critters、Demon、Naga、Other），\n"
        "  Buildings/、Doodads/、Objects/Spawnmodels/（血花/特效）、Textures/ 与 ReplaceableTextures/（贴图）、\n"
        "  Sound/ 与 _Locales/（语音/本地化）、_HD.w3mod/（重制高清，目录同构）、_DE.w3mod/（德语）。\n"
        "  类型：.mdx 模型 / .dds .blp .tga 贴图 / .ogg .mp3 .flac 音频 / .slk .txt 数据表 / .pkb 粒子包。\n"
        "  同一个东西常有 SD / _HD / _DE / _Teen 多套同名 —— search_files 默认只搜 SD 且同名折叠。\n"
        "【常用流程】\n"
        "  0) describe_library() 先看整库地图（根/目录/类型/示例）；不确定路径写法用 resolve_path('units\\\\undead\\\\acolyte\\\\acolyte.mdx')\n"
        "  1) search_files('grunt', kind='model') 找文件；list_folders/list_files 逐级看\n"
        "  2) viewer_show(path) 让运行中的 CASC Unpacker 显示它（open_in_viewer() 可先启动）\n"
        "  3) viewer_set_animation('Walk')；viewer_command('play'|'pause'|'speed 0.5'|'reset'|'skeleton on')\n"
        "  4) model_info(path) 看模型结构；get_image(path) 看贴图；read_text(path) 读文本\n"
        "  5) convert_to_gltf(path) 导出 glTF 文件夹（.gltf + .bin + textures/*.png）\n"
        "所有 path 参数都做了容错（大小写、缺 War3.w3mod/ 前缀、反斜杠、无扩展名），也可先用 resolve_path() 看候选。"
    ),
    icons=_server_icon(),
)


_booted = False


def _ensure_data():
    """First call: open CASC (path from casc_unpacker.json, else the known candidates)."""
    global _booted
    if not _booted:
        _booted = True
        try:
            cfg = vs.load_config()
            inst = cfg.get("install")
            if inst and os.path.isfile(os.path.join(inst, ".build.info")):
                vs.set_install(inst)
        except Exception:  # noqa: BLE001
            pass
    vs._ensure_ready()


# ---------------------------------------------------------------- discovery
@server.tool()
def viewer_status() -> dict:
    """总状态：库文件数、CASC 是否可用、CASC Unpacker 窗口是否在运行（及端口）。"""
    port = _viewer_port()
    _ensure_data()
    try:
        count = len(vs._entries)
    except Exception:  # noqa: BLE001
        count = 0
    return {
        "viewer_running": bool(port),
        "port": port,
        "install": core.install_path,
        "file_count": count,
        "casc_available": bool(core.casc_ready),
        "exports_folder": EXPORTS,
    }


@server.tool()
def describe_library() -> dict:
    """整库结构地图：根目录含义、一级目录计数、种族/类型分布、路径约定、示例。先看这个再搜索。"""
    _ensure_data()
    ents = vs._entries
    roots, sub, races, exts = {}, {}, {}, {}
    for k in ents:
        parts = k.split("/")
        roots[parts[0]] = roots.get(parts[0], 0) + 1
        exts[os.path.splitext(parts[-1])[1].lower()] = \
            exts.get(os.path.splitext(parts[-1])[1].lower(), 0) + 1
        if parts[0] == "War3.w3mod" and len(parts) > 2:
            sub[parts[1]] = sub.get(parts[1], 0) + 1
        if len(parts) > 3 and parts[0] == "War3.w3mod" and parts[1] == "Units":
            races[parts[2]] = races.get(parts[2], 0) + 1
    examples = [p for p in (
        "War3.w3mod/Units/Undead/Acolyte/Acolyte.mdx",
        "War3.w3mod/Units/Human/Footman/Footman.mdx",
        "War3.w3mod/Units/Human/Knight/Knight.mdx",
        "War3.w3mod/Units/Orc/Grunt/grunt.mdx",
        "War3.w3mod/Buildings/Human/TownHall/TownHall.mdx",
        "War3.w3mod/Doodads/…",
    ) if p in ents or "…" in p]
    return {
        "total": len(ents),
        "roots": roots,
        "root_hint": {
            "War3.w3mod": "SD 经典美术 + 数据（默认用这个）",
            "x86_64": "程序 exe/dll（与模型无关）",
        },
        "war3_children_top": dict(sorted(sub.items(), key=lambda x: -x[1])[:20]),
        "variants": {
            "_HD.w3mod": "重制高清（内部目录同构，如 _HD.w3mod/Units/Orc/Grunt/grunt.mdx）",
            "_DE.w3mod": "德语本地化资源", "_Locales": "多语言音频/文本",
            "_Teen.w3mod": "青少年版（在 _HD.w3mod 下）", "_Deprecated.w3mod": "旧版弃用资源",
        },
        "units_races": dict(sorted(races.items(), key=lambda x: -x[1])),
        "ext_top": {k: v for k, v in sorted(exts.items(), key=lambda x: -x[1])[:15] if k},
        "kind_legend": {
            "model": ".mdx", "image": ".dds .blp .tga .png .jpg",
            "audio": ".ogg .mp3 .flac .wav", "video": ".mp4 .webm .avi …",
            "text": ".txt .slk .fdf .j .lua .ai .json .xml …",
        },
        "path_patterns": [
            "单位: War3.w3mod/Units/<Race>/<Name>/<name>.mdx（Race: Human Orc NightElf Undead Creeps Critters Demon Naga Other）",
            "建筑: War3.w3mod/Buildings/<Race>/<Name>/<name>.mdx",
            "装饰/地形: War3.w3mod/Doodads/…、War3.w3mod/Environment/…",
            "血花/生成特效: War3.w3mod/Objects/Spawnmodels/<Race>/<Type>/<name>.mdx",
            "贴图: War3.w3mod/Textures/<name>.dds、War3.w3mod/ReplaceableTextures/…",
            "语音: War3.w3mod/Units/<Race>/<Name>/*.ogg；多语言在 War3.w3mod/_Locales/…",
            "数据表: War3.w3mod/Units/*.slk / *.txt（unitdata.slk 等）",
        ],
        "examples": examples,
        "tips": [
            "search_files('grunt', kind='model') → 默认只搜 SD、同名折叠（variants 给其它版本）",
            "要高清: search_files('grunt', kind='model', root='hd')；全库: root='all'",
            "不确定路径写法: resolve_path('units\\\\undead\\\\acolyte\\\\acolyte.mdx') 或 resolve_path('acolyte')",
            "看结构: model_info(path)；看贴图: get_image(path)；导出: convert_to_gltf(path)；显示: viewer_show(path)",
        ],
    }


@server.tool()
def resolve_path(path: str, limit: int = 10) -> dict:
    """把随便写法的路径解析成 CASC 里的真实路径（大小写不敏感 / 自动补 War3.w3mod/ / 反斜杠 / 无扩展名 / 后缀匹配）。
    返回 {ok, path, candidates}。"""
    _ensure_data()
    r = _rel(path)
    if r in vs._entries or r in vs._dirset:
        return {"ok": True, "path": r, "candidates": [r]}
    cands = _resolve_candidates(path, limit)
    return {"ok": bool(cands), "path": cands[0] if cands else None, "candidates": cands}


@server.tool()
def list_folders(path: str = "") -> dict:
    """列出某个文件夹下的子文件夹（逐级浏览）。path 为空表示根目录。"""
    _ensure_data()
    j = vs.tree_list(resolve(path))
    return {"path": j["path"], "folders": j["dirs"]}


@server.tool()
def list_files(path: str = "") -> dict:
    """列出某个文件夹下的文件：name / size / ext / kind（model|text|image|audio|video|other）。"""
    _ensure_data()
    j = vs.tree_list(resolve(path))
    return {"path": j["path"], "files": j["files"]}


@server.tool()
def search_files(query: str, kind: str = "", limit: int = 50, root: str = "sd") -> dict:
    """按文件名子串搜索（如 'grunt'、'footman.mdx'、'acolyte'）。
    kind: model / text / image / audio / video / other
    root: sd（默认，War3.w3mod 经典）| hd（_HD.w3mod 高清）| de（本地化）| all（全部）
    同名多套（SD/_HD/_DE/_Teen）会自动折叠成一条，variants 给出套数。"""
    _ensure_data()
    q = (query or "").lower().strip()
    if not q:
        return {"query": query, "count": 0, "items": []}
    root = (root or "sd").lower()
    groups = {}
    for rel in vs._entries:
        low = rel.lower()
        if q not in low:
            continue
        if root in ("sd", "hd", "de", "locale"):
            v = _variant(rel)
            if root == "sd" and v != "sd":
                continue
            if root == "hd" and v != "hd":
                continue
            if root in ("de", "locale") and v != "locale":
                continue
        ext = os.path.splitext(rel)[1].lower()
        k = vs.KIND_BY_EXT.get(ext, "other")
        if kind and k != kind:
            continue
        groups.setdefault(low.rsplit("/", 1)[-1], []).append((rel, k, ext))
    items = []
    for base, rels in groups.items():
        rels.sort(key=lambda t: _score(t[0]))
        rel, k, ext = rels[0]
        items.append({"rel": rel, "name": base, "ext": ext, "kind": k,
                      "size": vs._size_of(vs._entries[rel]), "variants": len(rels)})
    items.sort(key=lambda it: (it["ext"] != ".mdx", _score(it["rel"])))
    items = items[:limit]
    return {"query": query, "kind": kind or None, "root": root, "count": len(items), "items": items}


@server.tool()
def file_info(path: str) -> dict:
    """文件/文件夹属性：完整路径、大小（字节）、修改时间、扩展名、kind。"""
    _ensure_data()
    info = vs.file_info(resolve(path))
    info["mtime_str"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(info["mtime"]))
    if info.get("dir") is False:
        info["size_human"] = _human(info["size"])
    return info


def _human(n):
    if n >= 1048576:
        return f"{n / 1048576:.1f} MB"
    if n >= 1024:
        return f"{n / 1024:.0f} KB"
    return f"{n} B"


# ------------------------------------------------------------------ content
@server.tool()
def read_text(path: str, max_chars: int = 200000) -> dict:
    """读取文本类文件（.txt .slk .fdf .j .lua .ai .json .xml ...）的内容。"""
    _ensure_data()
    rel = resolve(path)
    j = vs.read_text(rel)
    text = j["text"][:max_chars]
    return {"path": rel, "encoding": j["encoding"], "chars": len(text),
            "truncated": bool(j["truncated"] or len(j["text"]) > max_chars), "text": text}


@server.tool()
def get_image(path: str):
    """把图片文件（.dds/.blp/.tga/.png/.jpg）作为图像返回，LLM 可以直接“看”。"""
    _ensure_data()
    rel = resolve(path)
    data = _bytes(rel)
    mime, body = vs.image_response(data)
    if mime not in ("image/png", "image/jpeg", "image/gif", "image/webp"):
        return f"{rel}: 不是可识别的图片（{len(data)} 字节）"
    if mime == "image/png":
        return [f"{rel}（{len(body) // 1024} KB PNG）", Image(data=body, format="png")]
    return [f"{rel}（{mime}, {len(body) // 1024} KB）", Image(data=body, format=mime.split("/")[1])]


# -------------------------------------------------------------------- model
@server.tool()
def model_info(path: str) -> dict:
    """解析 MDX 模型结构：名称、版本、动画序列、骨骼/挂点、几何体（保留/丢弃）、贴图、三角面数。"""
    _ensure_data()
    rel = resolve(path)
    data = _bytes(rel)
    m = mdl.ModelFile()
    m.read(data)
    d = m.get_data()
    geosets = d.get("geosets") or []
    total_tris = sum(len(g.get("faces") or []) // 3 for g in geosets)
    kept, dropped = vc.filter_geosets(d)
    seqs = []
    for s in d.get("sequences") or []:
        a, b = (s.get("interval") or [0, 0])[:2]
        seqs.append({"name": s.get("name", ""), "ms": b - a, "seconds": round((b - a) / 1000.0, 2)})
    return {
        "path": rel,
        "name": m.name,
        "version": m.version,
        "sequences": seqs,
        "bones": len(d.get("bones") or []),
        "attachments": [a.get("node", {}).get("name", "") for a in (d.get("attachments") or [])],
        "geosets": {"total": len(geosets), "kept": len(kept), "dropped": [f"#{i}:{r}" for i, r in dropped]},
        "triangles": total_tris,
        "materials": len(d.get("materials") or []),
        "textures": [t.get("path") for t in (d.get("textures") or []) if t.get("path")],
        "has_particles": bool(d.get("particleEmitters2") or d.get("particleEmitters")),
    }


@server.tool()
def convert_to_gltf(path: str, out_dir: str = "") -> dict:
    """把 .mdx 转成 glTF 文件夹（<名字>.gltf + <名字>.bin + textures/*.png）。
    out_dir 默认 CASC\\exports；返回写入的文件夹与转换报告。"""
    _ensure_data()
    rel = resolve(path)
    data = _bytes(rel)
    name = os.path.splitext(os.path.basename(rel))[0]
    glb, report = core.convert(data, os.path.basename(rel))
    dest_root = out_dir or EXPORTS
    os.makedirs(dest_root, exist_ok=True)
    folder = glb_to_gltf_folder(glb, name, dest_root)
    return {"folder": folder, "gltf": os.path.join(folder, name + ".gltf"),
            "bin": os.path.join(folder, name + ".bin"), "report": report}


@server.tool()
def export_file(path: str, dest_dir: str = "") -> dict:
    """把文件原样复制到目标文件夹（默认 CASC\\exports）；返回复制后的路径。"""
    _ensure_data()
    rel = resolve(path)
    data = _bytes(rel)
    dest_root = dest_dir or EXPORTS
    os.makedirs(dest_root, exist_ok=True)
    dst = os.path.join(dest_root, os.path.basename(rel))
    with open(dst, "wb") as fh:
        fh.write(data)
    return {"ok": True, "src": rel, "dest": dst, "bytes": len(data)}


# ------------------------------------------------------------------- viewer
@server.tool()
def open_in_viewer(path: str = "", wait: bool = True) -> dict:
    """启动 CASC Unpacker（若已运行则复用）；给了 path 就立刻显示它（.mdx 走 3D，其它按类型预览）。"""
    rel = resolve(path) if path else ""
    port = _viewer_port()
    started = False
    if not port:
        if not os.path.isfile(EXE):
            return {"ok": False, "error": f"找不到 {EXE}"}
        subprocess.Popen([EXE], creationflags=0x08000000)
        started = True
        if wait:
            if not _wait_viewer(25):
                return {"ok": False, "error": "CASC Unpacker 启动超时"}
        else:
            return {"ok": True, "started": True, "note": "窗口启动中，稍后再用 viewer_show"}
    if rel:
        time.sleep(0.6)
        return {"ok": True, "started": started, **_remote({"action": "show", "path": rel})}
    return {"ok": True, "started": started, "port": _viewer_port()}


@server.tool()
def viewer_show(path: str) -> dict:
    """让正在运行的 CASC Unpacker 立刻显示/预览某个文件（.mdx → 3D；文本/图片/音频/视频 → 预览面板）。"""
    _ensure_data()
    return _remote({"action": "show", "path": resolve(path)})


@server.tool()
def viewer_open_folder(path: str = "") -> dict:
    """让 CASC Unpacker 的中间文件列表切到某个文件夹（对应左栏点击）。"""
    _ensure_data()
    return _remote({"action": "folder", "path": resolve(path)})


@server.tool()
def viewer_set_animation(name_or_index) -> dict:
    """切换当前模型的动画：sequence 名称（如 'Stand'、'Walk'、'Attack'、'Death'）或序号（0,1,2…）。"""
    s = str(name_or_index).strip()
    value = int(s) if s.lstrip("-").isdigit() else s
    return _remote({"action": "animation", "value": value})


@server.tool()
def viewer_command(command: str) -> dict:
    """控制当前预览：play / pause / reset / close_preview / skeleton on|off / rotate on|off / speed 0.5"""
    parts = (command or "").strip().split(None, 1)
    if not parts:
        return {"ok": False, "error": "empty command"}
    a = parts[0].lower()
    v = parts[1].strip() if len(parts) > 1 else None
    if a in ("play", "pause", "reset", "close_preview"):
        return _remote({"action": a})
    if a == "speed":
        try:
            return _remote({"action": "speed", "value": float(v)})
        except Exception:  # noqa: BLE001
            return {"ok": False, "error": "speed 需要一个数字，例如 'speed 0.5'"}
    if a in ("skeleton", "rotate"):
        return _remote({"action": a, "value": str(v).lower() in ("1", "on", "true", "yes")})
    return {"ok": False, "error": f"未知命令 {a}；可用: play pause reset close_preview skeleton rotate speed"}


if __name__ == "__main__":
    server.run()
