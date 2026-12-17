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
    version="1.0",
    instructions=(
        "Warcraft III（重制版）资源库与 MDX 预览器的工具集。\n"
        "文件都在解包目录 extracted/ 下，路径形如 'War3.w3mod/Units/Undead/Acolyte/Acolyte.mdx'。\n"
        "常用流程：\n"
        "  1) list_folders / search_files 找文件（例：search_files('grunt', kind='model')）\n"
        "  2) viewer_show(path) 让正在运行的 CASC Unpacker 显示它（.mdx→3D，文本/图片/音频/视频按类型预览）\n"
        "  3) viewer_set_animation('Walk') 切动画；viewer_command('play'|'pause'|'speed 0.5'|'reset'|'skeleton on') 控制\n"
        "  4) model_info(path) 看模型结构（序列/骨骼/几何体/贴图）\n"
        "  5) convert_to_gltf(path) 导出 glTF 文件夹（.gltf + .bin + textures/*.png）\n"
        "如果 viewer_status() 显示 viewer_running=false，可先 open_in_viewer() 启动窗口。\n"
        "所有 path 参数都接受相对路径（'War3.w3mod/...'）、带冒号的 CASC 路径或完整绝对路径。"
    ),
    icons=_server_icon(),
)


# ---------------------------------------------------------------- discovery
@server.tool()
def viewer_status() -> dict:
    """总状态：解包目录文件数、CASC 是否可用、CASC Unpacker 是否在运行（及端口）。"""
    port = _viewer_port()
    if not core.casc_ready:
        try:
            core.open_casc()
        except Exception:  # noqa: BLE001
            pass
    try:
        count = len(vs._file_list())
    except Exception:  # noqa: BLE001
        count = 0
    return {
        "viewer_running": bool(port),
        "port": port,
        "extracted_folder": EXTRACTED,
        "file_count": count,
        "casc_available": bool(core.casc_ready),
        "exports_folder": EXPORTS,
    }


@server.tool()
def list_folders(path: str = "") -> dict:
    """列出某个文件夹下的子文件夹（逐级浏览）。path 为空表示根目录。"""
    j = vs.tree_list(_rel(path))
    return {"path": j["path"], "folders": j["dirs"]}


@server.tool()
def list_files(path: str = "") -> dict:
    """列出某个文件夹下的文件：name / size / ext / kind（model|text|image|audio|video|other）。"""
    j = vs.tree_list(_rel(path))
    return {"path": j["path"], "files": j["files"]}


@server.tool()
def search_files(query: str, kind: str = "", limit: int = 50) -> dict:
    """按文件名子串搜索全部已解包文件（如 'grunt'、'footman.mdx'、'acolyte'）。
    kind 可选过滤：model / text / image / audio / video / other。"""
    items = vs.find_files(query, 400 if kind else limit)
    if kind:
        items = [i for i in items if i.get("kind") == kind][:limit]
    return {"query": query, "kind": kind or None, "count": len(items), "items": items}


@server.tool()
def file_info(path: str) -> dict:
    """文件/文件夹属性：完整路径、大小（字节）、修改时间、扩展名、kind。"""
    info = vs.file_info(_rel(path))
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
    rel = _rel(path)
    j = vs.read_text(rel)
    text = j["text"][:max_chars]
    return {"path": rel, "encoding": j["encoding"], "chars": len(text),
            "truncated": bool(j["truncated"] or len(j["text"]) > max_chars), "text": text}


@server.tool()
def get_image(path: str):
    """把图片文件（.dds/.blp/.tga/.png/.jpg）作为图像返回，LLM 可以直接“看”。"""
    rel = _rel(path)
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
    rel = _rel(path)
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
    rel = _rel(path)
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
    rel = _rel(path)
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
    rel = _rel(path) if path else ""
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
    return _remote({"action": "show", "path": _rel(path)})


@server.tool()
def viewer_open_folder(path: str = "") -> dict:
    """让 CASC Unpacker 的中间文件列表切到某个文件夹（对应左栏点击）。"""
    return _remote({"action": "folder", "path": _rel(path)})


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
