"""CASC Unpacker — a small desktop viewer for Warcraft III .mdx models and other assets.

    CASC Unpacker.exe                 open an empty viewer (drag a .mdx into the window)
    CASC Unpacker.exe path\\to\\x.mdx   open the viewer with that model
    CASC Unpacker.exe --server-only   only run the local server (prints the port)

The window is an Edge WebView2 (pywebview) showing web/index.html; the local
server converts the .mdx to glTF (wc3files) and serves the textures from the
local Warcraft III CASC install / the extracted folder when one is found.
"""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import traceback

TITLE = "CASC Unpacker"


def _log(text):
    try:
        p = os.path.join(tempfile.gettempdir(), "casc_unpacker.log")
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(time.strftime("[%H:%M:%S] ") + text + "\n")
    except OSError:
        pass


def _icon_path():
    bases = [getattr(sys, "_MEIPASS", None), os.path.dirname(os.path.abspath(__file__))]
    if getattr(sys, "frozen", False):
        bases.append(os.path.dirname(sys.executable))
    for b in bases:
        if not b:
            continue
        p = os.path.join(b, "assets", "app.ico")
        if os.path.isfile(p):
            return p
    return None


def _apply_window_icon():
    """WM_SETICON on the created window (pywebview has no icon option)."""
    try:
        import ctypes
        ico = _icon_path()
        if not ico:
            return
        u = ctypes.windll.user32
        u.LoadImageW.restype = ctypes.c_void_p
        hwnd = 0
        for _ in range(200):
            time.sleep(0.1)
            hwnd = u.FindWindowW(None, TITLE)
            if hwnd:
                break
        if not hwnd:
            return
        for size, which in ((16, 0), (32, 1)):
            h = u.LoadImageW(None, ico, 1, size, size, 0x10)   # IMAGE_ICON, LR_LOADFROMFILE
            if h:
                u.SendMessageW(hwnd, 0x0080, which, h)          # WM_SETICON (ICON_SMALL / ICON_BIG)
    except Exception:  # noqa: BLE001
        pass


def main():
    args = list(sys.argv[1:])
    server_only = "--server-only" in args
    rest = [a for a in args if not a.startswith("--")]

    from viewer_core import core
    from viewer_server import load_config, pick_folder, set_install, start_server, warm_casc_async

    if rest and os.path.isfile(rest[0]):
        core.set_initial(rest[0])
        _log(f"initial model: {rest[0]}")

    port_wanted = int(os.environ.get("MDXVIEWER_PORT", "0") or 0)
    httpd, port = start_server(port_wanted)
    _log(f"server on 127.0.0.1:{port}")

    # ---- Warcraft III install path --------------------------------------
    install = (load_config().get("install") or "")
    if not (install and os.path.isfile(os.path.join(install, ".build.info"))):
        install = ""
        if not server_only:
            picked = pick_folder("请选择 Warcraft III 安装目录（包含 .build.info 的文件夹）")
            if picked and os.path.isfile(os.path.join(picked, ".build.info")):
                install = picked
                _log(f"picked install: {install}")
    if install:
        threading.Thread(target=set_install, args=(install,), daemon=True).start()
    else:
        warm_casc_async()

    try:
        with open(os.path.join(tempfile.gettempdir(), "casc_unpacker_port.txt"), "w") as fh:
            fh.write(str(port))
    except OSError:
        pass

    if server_only:
        print(port, flush=True)
        while True:
            time.sleep(1)

    import webview
    webview.settings["ALLOW_DOWNLOADS"] = True    # HTML5 下载 / 媒体控件的“下载”按钮
    webview.create_window(TITLE, f"http://127.0.0.1:{port}/",
                          width=1300, height=840, min_size=(900, 600))
    threading.Thread(target=_apply_window_icon, daemon=True).start()
    webview.start()


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001
        _log(traceback.format_exc())
        raise
