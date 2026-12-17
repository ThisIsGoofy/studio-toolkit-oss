"""Writes original, synthetic test assets at and over Roblox's documented import limits.

Standard library only; every byte is generated here (no downloaded or real game assets).
  picnic_crate.glb       a small valid prop: a 2-unit cube, one material, a 256 px PNG texture inside
  pebble_20000.obj       one OBJ object with exactly 20,000 triangles (at the limit)
  pebble_20001.obj       one OBJ object with 20,001 triangles (one over)
  grass_4096.png         a 4096 x 4096 texture (at the limit)
  grass_4097.png         a 4097 x 4097 texture (one pixel over)
  wiggle_4_bones.glb     a skinned strip, every vertex weighted to 4 bones (at the limit)
  wiggle_6_bones.glb     the same strip, every vertex weighted to 6 bones (over)
manifest.json lists each file with what it was built to have (the ground truth).
Usage: python gen_assets.py --out DIR
"""
from __future__ import annotations

import argparse
import json
import struct
import zlib
from pathlib import Path


# ------------------------------------------------------------------ PNG

def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def png(width: int, height: int) -> bytes:
    """RGB grass-like stripes, streamed through zlib row by row."""
    a = bytes((96, 168, 72))
    b = bytes((120, 190, 90))
    rows = [b"\x00" + b"".join(a if (x // 32 + k) % 2 else b for x in range(width)) for k in (0, 1)]
    z = zlib.compressobj(9)
    parts = [z.compress(rows[(y // 32) % 2]) for y in range(height)]
    parts.append(z.flush())
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", b"".join(parts)) + _chunk(b"IEND", b"")


# ------------------------------------------------------------------ OBJ

def obj_triangles(n: int, name: str) -> str:
    """One object, a flat ribbon of quads split in two, plus one extra triangle when n is odd."""
    quads = n // 2
    cols = 100
    rows = (quads + cols - 1) // cols
    lines = [f"# {name}: synthetic test mesh with {n} triangles (demos/roblox/asset-validation)", f"o {name}"]
    for r in range(rows + 1):
        for c in range(cols + 1):
            lines.append(f"v {c * 0.01:.2f} {((r * 7 + c * 3) % 5) * 0.002:.3f} {r * 0.01:.2f}")
    tris = 0
    for q in range(quads):
        r, c = divmod(q, cols)
        i0 = r * (cols + 1) + c + 1
        i1, i2, i3 = i0 + 1, i0 + cols + 1, i0 + cols + 2
        lines.append(f"f {i0} {i1} {i3}")
        lines.append(f"f {i0} {i3} {i2}")
        tris += 2
    if n % 2:
        lines.append("f 1 2 3")
        tris += 1
    assert tris == n
    return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ GLB

class Glb:
    def __init__(self) -> None:
        self.bin = bytearray()
        self.views: list[dict] = []
        self.accessors: list[dict] = []

    def view(self, data: bytes, target: int | None = None) -> int:
        while len(self.bin) % 4:
            self.bin += b"\x00"
        v = {"buffer": 0, "byteOffset": len(self.bin), "byteLength": len(data)}
        if target:
            v["target"] = target
        self.bin += data
        self.views.append(v)
        return len(self.views) - 1

    def accessor(self, fmt: str, comps: int, ctype: int, typ: str, values: list, target: int | None = None,
                 minmax: bool = False) -> int:
        data = b"".join(struct.pack("<" + fmt * comps, *v) if comps > 1 else struct.pack("<" + fmt, v) for v in values)
        acc = {"bufferView": self.view(data, target), "componentType": ctype, "count": len(values), "type": typ}
        if minmax:
            acc["min"] = [min(v[i] for v in values) for i in range(comps)]
            acc["max"] = [max(v[i] for v in values) for i in range(comps)]
        self.accessors.append(acc)
        return len(self.accessors) - 1

    def write(self, doc: dict) -> bytes:
        doc.update(asset={"version": "2.0", "generator": "demos/roblox/asset-validation gen_assets.py"},
                   buffers=[{"byteLength": len(self.bin)}], bufferViews=self.views, accessors=self.accessors)
        js = json.dumps(doc, separators=(",", ":")).encode("utf-8")
        js += b" " * (-len(js) % 4)
        bn = bytes(self.bin) + b"\x00" * (-len(self.bin) % 4)
        total = 12 + 8 + len(js) + 8 + len(bn)
        return (struct.pack("<III", 0x46546C67, 2, total) + struct.pack("<II", len(js), 0x4E4F534A) + js
                + struct.pack("<II", len(bn), 0x004E4942) + bn)


def crate_glb() -> bytes:
    g = Glb()
    pos, uv, idx = [], [], []
    faces = [((1, 0, 0), (0, 1, 0), (0, 0, 1)), ((-1, 0, 0), (0, 0, 1), (0, 1, 0)), ((0, 1, 0), (0, 0, 1), (1, 0, 0)),
             ((0, -1, 0), (1, 0, 0), (0, 0, 1)), ((0, 0, 1), (1, 0, 0), (0, 1, 0)), ((0, 0, -1), (0, 1, 0), (1, 0, 0))]
    for n, u, v in faces:
        base = len(pos)
        for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            pos.append(tuple(float(n[i] + su * u[i] + sv * v[i]) for i in range(3)))
            uv.append(((su + 1) / 2, (sv + 1) / 2))
        idx += [base, base + 1, base + 2, base, base + 2, base + 3]
    p = g.accessor("f", 3, 5126, "VEC3", pos, 34962, minmax=True)
    t = g.accessor("f", 2, 5126, "VEC2", uv, 34962)
    i = g.accessor("H", 1, 5123, "SCALAR", idx, 34963)
    img = g.view(png(256, 256))
    return g.write({"scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"name": "PicnicCrate", "mesh": 0}],
                    "meshes": [{"name": "PicnicCrate", "primitives": [{"attributes": {"POSITION": p, "TEXCOORD_0": t},
                                                                     "indices": i, "material": 0}]}],
                    "materials": [{"name": "CrateWood", "pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}],
                    "textures": [{"source": 0}], "images": [{"bufferView": img, "mimeType": "image/png"}]})


def skinned_glb(influences: int) -> bytes:
    """A 2-quad strip; every vertex gets `influences` equal non-zero weights (JOINTS_n/WEIGHTS_n sets)."""
    g = Glb()
    pos = [(float(x), float(y), 0.0) for y in (0, 1, 2) for x in (0, 1)]
    idx = [0, 1, 3, 0, 3, 2, 2, 3, 5, 2, 5, 4]
    bones = max(influences, 4)
    attrs = {"POSITION": g.accessor("f", 3, 5126, "VEC3", pos, 34962, minmax=True)}
    sets = (influences + 3) // 4
    for s in range(sets):
        joints, weights = [], []
        for _ in pos:
            js = [s * 4 + k for k in range(4)]
            ws = [1.0 / influences if s * 4 + k < influences else 0.0 for k in range(4)]
            joints.append(tuple(j if w else 0 for j, w in zip(js, ws)))
            weights.append(tuple(ws))
        attrs[f"JOINTS_{s}"] = g.accessor("B", 4, 5121, "VEC4", joints, 34962)
        attrs[f"WEIGHTS_{s}"] = g.accessor("f", 4, 5126, "VEC4", weights, 34962)
    i = g.accessor("H", 1, 5123, "SCALAR", idx, 34963)
    nodes = [{"name": "Wiggle", "mesh": 0, "skin": 0}]
    joint_nodes = list(range(1, bones + 1))
    nodes.append({"name": "Bone0", "children": joint_nodes[1:]} if bones > 1 else {"name": "Bone0"})
    for b in range(1, bones):
        nodes.append({"name": f"Bone{b}", "translation": [0.0, b * 0.4, 0.0]})
    return g.write({"scene": 0, "scenes": [{"nodes": [0, 1]}], "nodes": nodes,
                    "meshes": [{"name": "Wiggle", "primitives": [{"attributes": attrs, "indices": i}]}],
                    "skins": [{"joints": joint_nodes, "skeleton": 1}]})


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    out = Path(ap.parse_args().out)
    out.mkdir(parents=True, exist_ok=True)
    files = {
        "picnic_crate.glb": (crate_glb, {"kind": "valid prop", "triangles": 12, "texture_px": 256}),
        "pebble_20000.obj": (lambda: obj_triangles(20000, "Pebble").encode(), {"kind": "at limit", "triangles": 20000}),
        "pebble_20001.obj": (lambda: obj_triangles(20001, "Pebble").encode(), {"kind": "over limit", "triangles": 20001}),
        "grass_4096.png": (lambda: png(4096, 4096), {"kind": "at limit", "texture_px": 4096}),
        "grass_4097.png": (lambda: png(4097, 4097), {"kind": "over limit", "texture_px": 4097}),
        "wiggle_4_bones.glb": (lambda: skinned_glb(4), {"kind": "at limit", "influences": 4}),
        "wiggle_6_bones.glb": (lambda: skinned_glb(6), {"kind": "over limit", "influences": 6}),
    }
    manifest = {}
    for name, (make, truth) in files.items():
        data = make()
        (out / name).write_bytes(data)
        manifest[name] = {**truth, "bytes": len(data)}
        print(f"wrote {name} ({len(data):,} bytes)")
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
