"""Smoke test for the CASC Unpacker backend (server + conversion)."""
import json
import time
import urllib.parse
import urllib.request

from viewer_core import core
from viewer_server import start_server, warm_casc_async


def call(url, data=None, timeout=120):
    req = urllib.request.Request(url, data=data,
                                 headers={"Content-Type": "application/octet-stream"} if data is not None else {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read(), dict(r.headers)


def main():
    httpd, port = start_server(0)
    warm_casc_async()
    base = f"http://127.0.0.1:{port}"

    for _ in range(120):
        if core.casc_ready:
            break
        time.sleep(0.5)
    st, body, _ = call(base + "/api/health")
    h = json.loads(body)
    print("health:", {k: h[k] for k in ("casc", "files", "version", "casc_error")})
    print("samples:", h["samples"][:3])

    st, body, _ = call(base + "/api/search?q=acolyte&limit=10")
    items = json.loads(body)["items"]
    print("search acolyte:", len(items), items[:2])

    st, body, hdr = call(base + "/api/convert_casc?path=" + urllib.parse.quote("War3.w3mod:Units/Undead/Acolyte/Acolyte.mdx"), b"")
    print("convert_casc:", st, len(body), body[:4])
    print("  report:", urllib.parse.unquote(hdr.get("X-Report", ""))[:400])

    # drag/drop path: raw bytes to /api/convert
    mdx = open(r"C:\Users\25654\Desktop\GltfModel\wc3\extracted\Acolyte.mdx", "rb").read()
    st, body, hdr = call(base + "/api/convert?name=Acolyte.mdx", mdx)
    print("convert bytes:", st, len(body), body[:4])

    # texture upload
    st, body, _ = call(base + "/api/texture?name=Acolyte.blp", b"hello")
    print("texture:", st, body[:80])

    # index page
    with urllib.request.urlopen(base + "/") as r:
        print("index:", r.status, len(r.read()))
    print("OK")


if __name__ == "__main__":
    main()
