"""Core of the CASC Unpacker: turn MDX bytes into glTF (GLB) bytes.

Uses the `wc3files` package:
  * MDX parser + MDX -> glTF writer (skins, all sequences as animations),
  * local CASC reader to pull the textures (Reforged ships .dds, MDX says .blp).
Also accepts textures dropped by the user (matched by file name).
"""
from __future__ import annotations

import json
import os
import struct
import threading

from wc3files import casc, mdl
from wc3files.mdl import gltf as wc3gltf

# Where a Warcraft III Reforged install may live (the folder holding .build.info)
INSTALL_CANDIDATES = [
    os.environ.get("WC3_DIR", ""),
    r"D:\Battle\Warcraft III",
    r"C:\Program Files (x86)\Warcraft III",
    r"C:\Program Files\Warcraft III",
    r"D:\Warcraft III",
    r"E:\Warcraft III",
]
TARGET_HEIGHT_M = 1.9

SAMPLE_MODELS = [
    "War3.w3mod:Units/Undead/Acolyte/Acolyte.mdx",
    "War3.w3mod:Units/Human/Footman/Footman.mdx",
    "War3.w3mod:Units/Human/Knight/Knight.mdx",
    "War3.w3mod:Units/Orc/Grunt/grunt.mdx",
    "War3.w3mod:Units/Human/Peasant/peasant.mdx",
    "War3.w3mod:Units/NightElf/Archer/Archer.mdx",
    "War3.w3mod:Units/Undead/FrostWyrm/FrostWyrm.mdx",
]


def _axis_point(p):
    """WC3 (Z up, faces +X) -> glTF (Y up, faces +Z). Same rotation as wc3files."""
    return (p[1], p[2], p[0])


def _alpha_at_rest(d):
    """Geoset alpha at the start of the first sequence (or the static value)."""
    seqs = d.get("sequences") or []
    t0 = (seqs[0].get("interval") or [0, 0])[0] if seqs else 0
    out = {}
    for ga in d.get("geosetAnimations") or []:
        gid = ga.get("geosetId")
        if not isinstance(gid, int) or gid < 0:
            continue
        tr = (ga.get("tracks") or {}).get("KGAO")
        val = ga.get("alpha", 1.0)
        if tr and tr.get("keys"):
            for k in tr["keys"]:
                if k["frame"] <= t0:
                    val = k["value"]
                else:
                    break
        out[gid] = val
    return out


def filter_geosets(d):
    """Drop effect geosets (additive), extra LODs and never-visible ones.

    Conservative: every rule is skipped if it would leave nothing to draw, so a
    model that is all-additive (ghosts, wisps, missiles) still shows up."""
    geosets = d.get("geosets") or []
    mats = d.get("materials") or []
    alphas = _alpha_at_rest(d)
    idx = list(range(len(geosets)))

    def is_additive(g):
        mi = g.get("materialId", 0)
        layers = (mats[mi].get("layers") or []) if 0 <= mi < len(mats) else []
        return bool(layers) and all((l.get("filterMode", 0) or 0) >= 3 for l in layers)

    lod0 = [i for i in idx if (geosets[i].get("levelOfDetail") or 0) == 0] or idx
    vis = [i for i in lod0 if alphas.get(i, 1.0) > 0.01] or lod0
    solid = [i for i in vis if not is_additive(geosets[i])] or vis
    keep = set(solid)

    dropped = []
    for i in idx:
        if i in keep:
            continue
        if i not in vis:
            dropped.append((i, "hidden"))
        elif i not in solid:
            dropped.append((i, "additive"))
        else:
            dropped.append((i, "LOD"))
    kept = [geosets[i] for i in sorted(keep)]
    if kept:
        d["geosets"] = kept
    return kept, dropped


def _model_summary(d, name, version):
    """Short description of a parsed MDX (no geometry needed)."""
    geosets = d.get("geosets") or []
    seqs = []
    for s in d.get("sequences") or []:
        a, b = (s.get("interval") or [0, 0])[:2]
        seqs.append({"name": s.get("name", ""), "seconds": round((b - a) / 1000.0, 2)})
    return {
        "name": name,
        "version": version,
        "sequences": seqs,
        "bones": len(d.get("bones") or []),
        "attachments": [a.get("node", {}).get("name", "") for a in (d.get("attachments") or [])],
        "geosets": len(geosets),
        "triangles": sum(len(g.get("faces") or []) // 3 for g in geosets),
        "materials": len(d.get("materials") or []),
        "textures": [t.get("path") for t in (d.get("textures") or []) if t.get("path")],
        "lights": len(d.get("lights") or []),
        "particles": len(d.get("particleEmitters2") or []) + len(d.get("particleEmitters") or []),
        "cameras": len(d.get("cameras") or []),
        "ribbons": len(d.get("ribbonEmitters") or []),
        "helpers": len(d.get("helpers") or []),
    }


class NoGeometry(ValueError):
    """A model without any drawable geoset (lights / particles / camera only)."""

    def __init__(self, summary):
        self.summary = summary
        bits = []
        if summary.get("lights"):
            bits.append(f"灯光 {summary['lights']}")
        if summary.get("particles"):
            bits.append(f"粒子 {summary['particles']}")
        if summary.get("cameras"):
            bits.append(f"镜头 {summary['cameras']}")
        if summary.get("ribbons"):
            bits.append(f"飘带 {summary['ribbons']}")
        for k in ("bones", "helpers"):
            if summary.get(k):
                bits.append(f"{k} {summary[k]}")
        extra = "，".join(bits)
        super().__init__("这个模型没有网格几何体" + (f"（只含 {extra}）" if extra else ""))


def describe_model(mdx_bytes, name="model.mdx"):
    """Parse an MDX and return a JSON-friendly summary (see _model_summary)."""
    model = mdl.ModelFile()
    model.read(mdx_bytes)
    d = model.get_data()
    return _model_summary(d, model.name or name, model.version)


def fix_common_root(glb: bytes) -> bytes:
    """wc3files emits every node as a skin joint but keeps several scene roots.
    glTF asks for one common root joint: wrap the roots under a synthetic node."""
    magic, ver, total = struct.unpack_from("<III", glb, 0)
    if magic != 0x46546C67:
        return glb
    off, chunks = 12, []
    while off + 8 <= len(glb):
        clen, ctype = struct.unpack_from("<II", glb, off)
        off += 8
        chunks.append((ctype, glb[off:off + clen]))
        off += clen
    doc = json.loads(chunks[0][1].decode("utf-8"))
    if not doc.get("skins") or not doc.get("nodes"):
        return glb
    binary = bytearray(chunks[1][1]) if len(chunks) > 1 else bytearray()

    nodes = doc["nodes"]
    scene = doc["scenes"][doc.get("scene", 0)]
    scene_nodes = scene.get("nodes") or []
    mesh_node = next((i for i in scene_nodes if "mesh" in nodes[i]), None)
    roots = [i for i in scene_nodes if i != mesh_node]
    if mesh_node is None or not roots:
        return glb

    root_idx = len(nodes)
    nodes.append({"name": "root_joint", "children": roots})
    scene["nodes"] = [mesh_node, root_idx]

    skin = doc["skins"][0]
    acc = doc["accessors"][skin["inverseBindMatrices"]]
    bv = doc["bufferViews"][acc["bufferView"]]
    n = acc["count"]
    start = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
    ibm = bytes(binary[start:start + n * 64])
    while len(binary) % 4:
        binary.append(0)
    new_off = len(binary)
    binary += ibm
    binary += struct.pack("<16f", 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1)
    doc["bufferViews"].append({"buffer": 0, "byteOffset": new_off, "byteLength": (n + 1) * 64})
    doc["accessors"].append({"bufferView": len(doc["bufferViews"]) - 1,
                             "componentType": 5126, "count": n + 1, "type": "MAT4"})
    skin["inverseBindMatrices"] = len(doc["accessors"]) - 1
    skin["joints"].append(root_idx)
    skin["skeleton"] = root_idx

    while len(binary) % 4:
        binary.append(0)
    doc["buffers"] = [{"byteLength": len(binary)}]
    text = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    text += b" " * (-len(text) % 4)
    total = 12 + 8 + len(text) + 8 + len(binary)
    return (struct.pack("<III", 0x46546C67, 2, total)
            + struct.pack("<II", len(text), 0x4E4F534A) + text
            + struct.pack("<II", len(binary), 0x004E4942) + bytes(binary))


class Core:
    def __init__(self):
        self.lock = threading.RLock()
        self.storage = None
        self.install_path = None
        self.casc_error = None
        self.casc_ready = False
        self.entries = []          # list of (path, locale)
        self.dropped_textures = {}  # stem(lower) -> bytes
        self.initial_mdx = None     # bytes (from the command line)
        self.initial_name = None
        self.extracted_root = None  # unpacked CASC folder (…/extracted)

    def set_extracted_root(self, path):
        if path and os.path.isdir(path):
            self.extracted_root = path

    # ------------------------------------------------------------------ CASC
    def open_casc(self, path=None):
        """Open a Warcraft III install (the folder holding .build.info).

        path=None -> try the known candidates (WC3_DIR env var, D:\\Battle\\…, …).
        Calling it with another path re-opens the store at that path."""
        if self.casc_ready and (path is None or
                                (self.install_path or "").lower() == os.path.abspath(path).lower()):
            return True
        with self.lock:
            cands = [path] if path else []
            for c in INSTALL_CANDIDATES:
                if c and c not in cands:
                    cands.append(c)
            self.casc_ready = False
            self.storage = None
            self.entries = []
            self.casc_error = None
            for cand in cands:
                if not cand or not os.path.isfile(os.path.join(cand, ".build.info")):
                    continue
                try:
                    s = casc.CascStorage()
                    s.open(cand)
                    self.storage = s
                    self.entries = [(e.path, e.locale) for e in s.files()]
                    self.install_path = os.path.abspath(cand)
                    self.casc_ready = True
                    self.casc_error = None
                    return True
                except Exception as e:  # noqa: BLE001
                    self.casc_error = f"{cand}: {e}"
            if not self.casc_error:
                self.casc_error = "no Warcraft III install with .build.info found"
            return False

    def health(self):
        return {
            "casc": self.casc_ready,
            "install": self.install_path,
            "casc_error": self.casc_error,
            "files": len(self.entries),
            "version": getattr(self.storage, "version", None),
            "samples": [p for p in SAMPLE_MODELS
                        if any(e[0].lower() == p.lower() for e in self.entries)],
        }

    def search(self, query, limit=60):
        q = (query or "").lower().strip()
        out = []
        for path, _locale in self.entries:
            low = path.lower()
            if not low.endswith(".mdx"):
                continue
            if "_de.w3mod" in low or "_hd.w3mod" in low or "_teen" in low:
                continue
            if "war3.w3mod:" not in low:
                continue
            if q and q not in low:
                continue
            out.append(path)
            if len(out) >= limit:
                break
        return out

    def read_casc(self, path):
        with self.lock:
            return self.storage.read(path)

    # -------------------------------------------------------------- textures
    def add_texture(self, name, data):
        stem = os.path.splitext(os.path.basename(name))[0].lower()
        with self.lock:
            self.dropped_textures[stem] = data

    def texture_bytes(self, path):
        p = path.replace("\\", "/")
        stem = p.rsplit(".", 1)[0]
        base = stem.rsplit("/", 1)[-1].lower()
        with self.lock:
            if base in self.dropped_textures:
                return self.dropped_textures[base]
            if stem.lower() in self.dropped_textures:
                return self.dropped_textures[stem.lower()]
            if self.extracted_root:
                for pref in ("War3.w3mod", "War3.w3mod/_HD.w3mod"):
                    for ext in (".dds", ".blp", ".tga", ".png"):
                        fp = os.path.join(self.extracted_root, pref, *stem.split("/")) + ext
                        if os.path.isfile(fp):
                            try:
                                with open(fp, "rb") as fh:
                                    return fh.read()
                            except OSError:
                                pass
            if self.casc_ready:
                for pref in ("War3.w3mod:", "War3.w3mod:_HD.w3mod:", ""):
                    for ext in (".dds", ".blp", ".tga", ".png"):
                        try:
                            return self.read_casc(pref + stem + ext)
                        except Exception:  # noqa: BLE001
                            continue
        return None

    # ------------------------------------------------------------ conversion
    def convert(self, mdx_bytes, name="model.mdx"):
        model = mdl.ModelFile()
        model.read(mdx_bytes)
        d = model.get_data()

        kept, dropped = filter_geosets(d)
        if not kept:
            raise NoGeometry(_model_summary(d, model.name or name, model.version))
        zs = [v for g in kept for v in g["vertices"][2::3]]
        height = (max(zs) - min(zs)) or 1.0
        scale = height / TARGET_HEIGHT_M

        glb, report = wc3gltf.model_to_gltf(d, scale=scale, textures=self.texture_bytes)
        glb = fix_common_root(glb)
        report = dict(report)
        report["name"] = model.name or name
        report["version"] = model.version
        report["sequences"] = [s.get("name", "") for s in (d.get("sequences") or [])]
        report["dropped_geosets"] = [f"#{i}:{r}" for i, r in dropped]
        return glb, report

    def convert_casc(self, path):
        data = self.read_casc(path)
        return self.convert(data, os.path.basename(path))

    def set_initial(self, path):
        try:
            self.initial_mdx = open(path, "rb").read()
            self.initial_name = os.path.basename(path)
        except OSError:
            self.initial_mdx = None


core = Core()
