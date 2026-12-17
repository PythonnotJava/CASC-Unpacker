"""GLB -> .gltf package folder: <name>.gltf + <name>.bin + textures/*.png."""
from __future__ import annotations

import json
import os
import re
import struct


def split_glb(glb: bytes):
    magic, _ver, _total = struct.unpack_from("<III", glb, 0)
    off = 12
    chunks = []
    while off + 8 <= len(glb):
        clen, ctype = struct.unpack_from("<II", glb, off)
        off += 8
        chunks.append((ctype, glb[off:off + clen]))
        off += clen
    doc = json.loads(chunks[0][1].decode("utf-8"))
    binary = chunks[1][1] if len(chunks) > 1 else b""
    return doc, binary


def glb_to_gltf_folder(glb: bytes, name: str, dest_root: str) -> str:
    """Write <dest_root>/<name>/<name>.gltf (+ .bin, textures/) and return the folder."""
    doc, binary = split_glb(glb)
    folder = os.path.join(dest_root, name)
    tex_dir = os.path.join(folder, "textures")
    os.makedirs(tex_dir, exist_ok=True)

    used = set()
    for i, img in enumerate(doc.get("images") or []):
        if "bufferView" not in img:
            continue
        bv = doc["bufferViews"][img["bufferView"]]
        start = bv.get("byteOffset", 0)
        data = binary[start:start + bv["byteLength"]]
        base = re.sub(r'[<>:"/\\|?*]', "_", img.get("name") or f"image{i}") or f"image{i}"
        fn, k = base, 1
        while fn.lower() in used:
            k += 1
            fn = f"{base}_{k}"
        used.add(fn.lower())
        with open(os.path.join(tex_dir, fn + ".png"), "wb") as fh:
            fh.write(data)
        img.pop("bufferView", None)
        img.pop("mimeType", None)
        img["uri"] = f"textures/{fn}.png"

    with open(os.path.join(folder, name + ".bin"), "wb") as fh:
        fh.write(binary)
    doc["buffers"] = [{"uri": name + ".bin", "byteLength": len(binary)}]
    asset = doc.setdefault("asset", {"version": "2.0"})
    if "CASC Unpacker" not in str(asset.get("generator", "")):
        asset["generator"] = (asset.get("generator", "") + " | CASC Unpacker").strip(" |")

    with open(os.path.join(folder, name + ".gltf"), "w", encoding="utf-8") as fh:
        json.dump(doc, fh, ensure_ascii=False, separators=(",", ":"))
    return folder
