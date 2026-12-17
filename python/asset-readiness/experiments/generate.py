"""Experiment kit generator: boundary-case assets for upgrading rules to VERIFIED.

Writes GLB/PNG files at, below and above the thresholds in the rules file, plus manifest.json
(what each file is for, which rule it probes, what tig-asset says about it). It never uploads,
publishes or opens anything. See RUNBOOK.md for the attended import steps.

Usage (from python/asset-readiness):
    python experiments/generate.py --out DIR [--rules FILE] [--overwrite] [--only CASE ...]
"""
from __future__ import annotations

import argparse
import json
import os
import struct
import sys
import zlib
from typing import Any

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_RULES = os.path.join(HERE, "..", "src", "asset_readiness", "rules", "roblox-import.v0.json")


# ------------------------------------------------------------------ writers
def png_gray(w: int, h: int) -> bytes:
    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    comp = zlib.compressobj(6)
    row = b"\x00" + bytes((x * 255 // max(w - 1, 1)) & 0xFF for x in range(w))
    body = b"".join(comp.compress(row) for _ in range(h)) + comp.flush()
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", body) + chunk(b"IEND", b""))


class Doc:
    def __init__(self) -> None:
        self.d: dict[str, Any] = {"asset": {"version": "2.0", "generator": "tig-asset experiments"},
                                  "scene": 0, "scenes": [{"nodes": []}], "nodes": [], "meshes": [],
                                  "accessors": [], "bufferViews": []}
        self.bin = bytearray()

    def view(self, data: bytes) -> int:
        while len(self.bin) % 4:
            self.bin += b"\x00"
        self.d["bufferViews"].append({"buffer": 0, "byteOffset": len(self.bin), "byteLength": len(data)})
        self.bin += data
        return len(self.d["bufferViews"]) - 1

    def acc(self, arr: np.ndarray, typ: str, ct: int, minmax: bool = True) -> int:
        a: dict[str, Any] = {"bufferView": self.view(arr.tobytes()), "componentType": ct,
                             "count": int(arr.shape[0]), "type": typ}
        if minmax:
            a2 = arr.reshape(arr.shape[0], -1)
            a["min"], a["max"] = a2.min(0).tolist(), a2.max(0).tolist()
        self.d["accessors"].append(a)
        return len(self.d["accessors"]) - 1

    def grid(self, tris: int, size: float = 1.0, extra: dict | None = None, uv: bool = True,
             material: int | None = None) -> int:
        quads = (tris + 1) // 2
        cols = max(1, int(np.ceil(np.sqrt(quads))))
        rows = (quads + cols - 1) // cols
        xs, ys = np.meshgrid(np.arange(cols + 1, dtype=np.float64), np.arange(rows + 1, dtype=np.float64))
        n = max(cols, rows)
        pos = np.stack([xs.ravel() / n * size, ys.ravel() / n * size, np.zeros(xs.size)], 1).astype(np.float32)
        q = np.arange(quads)
        v0 = (q // cols) * (cols + 1) + q % cols
        v1, v2, v3 = v0 + 1, v0 + cols + 1, v0 + cols + 2
        tri = np.stack([np.stack([v0, v1, v2], 1), np.stack([v1, v3, v2], 1)], 1).reshape(-1, 3)[:tris]
        attrs = {"POSITION": self.acc(pos, "VEC3", 5126)}
        if uv:
            attrs["TEXCOORD_0"] = self.acc((pos[:, :2] / size).astype(np.float32), "VEC2", 5126)
        attrs.update(extra or {})
        big = pos.shape[0] > 65535
        idx = tri.astype(np.uint32 if big else np.uint16).ravel()
        prim: dict[str, Any] = {"attributes": attrs, "indices": self.acc(idx, "SCALAR", 5125 if big else 5123, False)}
        if material is not None:
            prim["material"] = material
        self.d["meshes"].append({"primitives": [prim]})
        return len(self.d["meshes"]) - 1

    def add_node(self, root: bool = True, **kw: Any) -> int:
        self.d["nodes"].append(kw)
        i = len(self.d["nodes"]) - 1
        if root:
            self.d["scenes"][0]["nodes"].append(i)
        return i

    def textured(self, png: bytes) -> int:
        vi = self.view(png)
        self.d["images"] = [{"bufferView": vi, "mimeType": "image/png"}]
        self.d["textures"] = [{"source": 0}]
        self.d["materials"] = [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}]
        return 0

    def skin(self, joints: int, influences: int = 4) -> None:
        root = self.add_node(name="Root", children=[])
        jl = [root]
        for k in range(joints - 1):
            n = self.add_node(root=False, name=f"Bone{k + 1}", translation=[0.0, 0.05, 0.0])
            self.d["nodes"][root]["children"].append(n)
            jl.append(n)
        ibm = np.tile(np.eye(4, dtype=np.float32).T.ravel(), (joints, 1))
        self.d["skins"] = [{"joints": jl, "inverseBindMatrices": self.acc(ibm, "MAT4", 5126, False)}]
        nv = 4
        extra = {}
        for s in range((max(influences, 1) + 3) // 4):
            js = np.tile((np.arange(s * 4, s * 4 + 4) % joints).astype(np.uint16), (nv, 1))
            ws = np.zeros((nv, 4), np.float32)
            k = min(4, influences - s * 4)
            ws[:, :max(k, 0)] = 1.0 / influences
            extra[f"JOINTS_{s}"] = self.acc(js, "VEC4", 5123, False)
            extra[f"WEIGHTS_{s}"] = self.acc(ws, "VEC4", 5126, False)
        mi = self.grid(1, extra=extra, uv=False)
        self.add_node(mesh=mi, skin=0, name="SkinnedMesh")

    def glb(self) -> bytes:
        while len(self.bin) % 4:
            self.bin += b"\x00"
        self.d["buffers"] = [{"byteLength": len(self.bin)}]
        j = json.dumps(self.d).encode()
        while len(j) % 4:
            j += b" "
        body = struct.pack("<II", len(j), 0x4E4F534A) + j + struct.pack("<II", len(self.bin), 0x004E4942) + bytes(self.bin)
        return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body


# ------------------------------------------------------------------ cases
def thresholds(rules_path: str) -> dict[str, Any]:
    with open(rules_path, "rb") as fh:
        doc = json.loads(fh.read().decode("utf-8"))
    return {r["id"]: r for r in doc["rules"]}


def build_cases(rules: dict[str, Any]) -> list[dict[str, Any]]:
    """Each case: file name, builder, the rule it probes, and what the tool should report."""
    tri = rules["RBX-TRI-PER-MESH"]["threshold"]
    tex = rules["RBX-TEX-MAX-DIM"]["threshold"]
    tex1024 = rules["RBX-TEX-1024-NOTE"]["threshold"]
    joints = rules["RBX-SKIN-JOINTS"]["threshold"]
    infl = rules["RBX-SKIN-INFLUENCES"]["threshold"]
    scale = rules["RBX-SCALE-RANGE"]["threshold"]

    def mesh(n: int):
        def f() -> bytes:
            d = Doc()
            d.add_node(mesh=d.grid(n), name=f"Grid{n}")
            return d.glb()
        return f

    def textured(w: int):
        def f() -> bytes:
            d = Doc()
            mat = d.textured(png_gray(w, w))
            d.add_node(mesh=d.grid(2, material=mat), name=f"Tex{w}")
            return d.glb()
        return f

    def skin(j: int, k: int = 4):
        def f() -> bytes:
            d = Doc()
            d.skin(j, k)
            return d.glb()
        return f

    def sized(size: float):
        def f() -> bytes:
            d = Doc()
            d.add_node(mesh=d.grid(2, size=size), name="Plane")
            return d.glb()
        return f

    def png(w: int):
        return lambda: png_gray(w, w)

    def case(name: str, file: str, build, rule: str, expect: str, observe: str) -> dict[str, Any]:
        return {"case": name, "file": file, "build": build, "rule": rule, "expected_tool_result": expect,
                "observe": observe}

    tri_obs = ("Does the import succeed? Any error/warning text in the Importer or Output window "
               "(copy it exactly)? Triangle count shown for the MeshPart, if any.")
    tex_obs = ("Does the texture import? Is it downscaled (check the image's resolution in the Asset "
               "Manager / Properties)? Any warning text?")
    return [
        case("tri-limit-minus1", f"tri-{tri - 1}.glb", mesh(tri - 1), "RBX-TRI-PER-MESH", "pass", tri_obs),
        case("tri-limit", f"tri-{tri}.glb", mesh(tri), "RBX-TRI-PER-MESH", "pass", tri_obs),
        case("tri-limit-plus1", f"tri-{tri + 1}.glb", mesh(tri + 1), "RBX-TRI-PER-MESH", "fail", tri_obs),
        case("tex-max", f"tex-{tex}.png", png(tex), "RBX-TEX-MAX-DIM", "pass", tex_obs),
        case("tex-over", f"tex-{tex + 1}.png", png(tex + 1), "RBX-TEX-MAX-DIM", "fail", tex_obs),
        case("tex-max-embedded", f"tex-{tex}-embedded.glb", textured(tex), "RBX-TEX-MAX-DIM", "pass", tex_obs),
        case("tex-over-embedded", f"tex-{tex + 1}-embedded.glb", textured(tex + 1), "RBX-TEX-MAX-DIM", "fail", tex_obs),
        case("tex-1024", f"tex-{tex1024}.png", png(tex1024), "RBX-TEX-1024-NOTE", "pass", tex_obs),
        case("tex-1025", f"tex-{tex1024 + 1}.png", png(tex1024 + 1), "RBX-TEX-1024-NOTE", "warn", tex_obs),
        case("skin-joints-limit", f"skin-joints-{joints}.glb", skin(joints), "RBX-SKIN-JOINTS", "pass",
             "Rig Type: Custom. Does the skinned mesh import with every bone? Count the Bone instances created."),
        case("skin-joints-plus1", f"skin-joints-{joints + 1}.glb", skin(joints + 1), "RBX-SKIN-JOINTS", "warn",
             "Rig Type: Custom. Does it import? Are bones dropped or is there an error?"),
        case("skin-influences-limit", f"skin-influences-{infl}.glb", skin(8, infl), "RBX-SKIN-INFLUENCES", "pass",
             "Does the skinned mesh import without an influence warning?"),
        case("skin-influences-plus1", f"skin-influences-{infl + 1}.glb", skin(8, infl + 1), "RBX-SKIN-INFLUENCES", "fail",
             "Is there an error, or are extra influences silently dropped (deformation differs)?"),
        case("scale-tiny", "scale-tiny.glb", sized(scale["min"] / 5), "RBX-SCALE-RANGE", "warn",
             "Size of the imported MeshPart in studs with Scale Unit = Studs, then = Meters."),
        case("scale-reference", "scale-1.glb", sized(1.0), "RBX-SCALE-RANGE", "pass",
             "Size of the imported MeshPart in studs with Scale Unit = Studs, then = Meters."),
        case("scale-huge", "scale-huge.glb", sized(scale["max"] * 5), "RBX-SCALE-RANGE", "warn",
             "Size of the imported MeshPart in studs; is it clamped (MeshPart size limits) or refused?"),
    ]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True, help="output folder (created if missing)")
    ap.add_argument("--rules", default=DEFAULT_RULES)
    ap.add_argument("--overwrite", action="store_true")
    ap.add_argument("--only", nargs="*", help="case names to generate (default: all)")
    a = ap.parse_args(argv)
    rules = thresholds(a.rules)
    cases = build_cases(rules)
    if a.only:
        unknown = set(a.only) - {c["case"] for c in cases}
        if unknown:
            print(f"unknown case(s): {sorted(unknown)}", file=sys.stderr)
            return 2
        cases = [c for c in cases if c["case"] in a.only]
    os.makedirs(a.out, exist_ok=True)
    mpath = os.path.join(a.out, "manifest.json")
    if not a.overwrite:
        clash = [n for n in [c["file"] for c in cases] + ["manifest.json"] if os.path.exists(os.path.join(a.out, n))]
        if clash:
            print(f"refusing to overwrite {clash} (use --overwrite)", file=sys.stderr)
            return 2
    manifest = []
    for c in cases:
        target = os.path.join(a.out, c["file"])
        data = c["build"]()
        with open(target, "wb") as fh:
            fh.write(data)
        manifest.append({k: v for k, v in c.items() if k != "build"} | {"bytes": len(data)})
        print(f"wrote {c['file']} ({len(data)} bytes)")
    with open(mpath, "w", encoding="utf-8") as fh:
        json.dump({"schema": "tig.asset-experiments/v0", "rules_file": os.path.basename(a.rules),
                   "cases": manifest}, fh, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
