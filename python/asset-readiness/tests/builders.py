"""Synthetic fixture builders for the tests (independent of the package's own code).

Every builder returns bytes plus the ground truth it was built with.
"""
from __future__ import annotations

import json
import struct
import zlib
from typing import Any

import numpy as np


# ------------------------------------------------------------------ PNG / JPEG
def png_bytes(w: int, h: int, color_type: int = 2, bit_depth: int = 8, interlace: int = 0,
              trns: bool = False, raw_rows: bool = True) -> bytes:
    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", w, h, bit_depth, color_type, 0, 0, interlace)
    out = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
    if color_type == 3:
        out += chunk(b"PLTE", b"\x00\x00\x00\xff\xff\xff")
    if trns:
        out += chunk(b"tRNS", b"\x00\x00" if color_type == 0 else b"\x00")
    ch = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color_type]
    if raw_rows and not interlace:
        row = 1 + (w * ch * bit_depth + 7) // 8
        comp = zlib.compressobj(9)
        data = b"".join(comp.compress(b"\x00" * row) for _ in range(h)) + comp.flush()
    else:
        data = zlib.compress(b"\x00" * 16)  # headers are all that is read; pixel data need not decode
    out += chunk(b"IDAT", data) + chunk(b"IEND", b"")
    return out


def jpeg_bytes(w: int, h: int, components: int = 3, progressive: bool = False, adobe: int | None = None,
               exif: bool = False, exif_thumb_size: tuple[int, int] | None = None, sof: bool = True,
               precision: int = 8) -> bytes:
    def seg(marker: int, body: bytes) -> bytes:
        return bytes([0xFF, marker]) + struct.pack(">H", len(body) + 2) + body
    out = b"\xff\xd8" + seg(0xE0, b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00")
    if exif:
        inner = b""
        if exif_thumb_size:  # an embedded thumbnail JPEG with its own SOF: must be ignored
            tw, th = exif_thumb_size
            inner = jpeg_bytes(tw, th)
        out += seg(0xE1, b"Exif\x00\x00" + b"MM\x00\x2a" + inner)
    if adobe is not None:
        out += seg(0xEE, b"Adobe" + b"\x00\x64" + b"\x00\x00\x00\x00" + bytes([adobe]))
    out += seg(0xDB, bytes([0]) + bytes(64))
    if sof:
        comps = b"".join(bytes([i + 1, 0x11, 0]) for i in range(components))
        out += seg(0xC2 if progressive else 0xC0, bytes([precision]) + struct.pack(">HH", h, w) + bytes([components]) + comps)
        sos = bytes([components]) + b"".join(bytes([i + 1, 0]) for i in range(components)) + b"\x00\x3f\x00"
        out += seg(0xDA, sos) + b"\x00\x00\x00" + b"\xff\xd9"
    else:
        out += b"\xff\xd9"
    return out


# ------------------------------------------------------------------ glTF / GLB
class Gltf:
    """Minimal glTF document builder with one binary buffer."""

    def __init__(self) -> None:
        self.doc: dict[str, Any] = {"asset": {"version": "2.0", "generator": "tests"}}
        self.bin = bytearray()

    def _list(self, key: str) -> list:
        return self.doc.setdefault(key, [])

    def view(self, data: bytes, stride: int | None = None) -> int:
        while len(self.bin) % 4:
            self.bin += b"\x00"
        v = {"buffer": 0, "byteOffset": len(self.bin), "byteLength": len(data)}
        if stride:
            v["byteStride"] = stride
        self.bin += data
        self._list("bufferViews").append(v)
        return len(self.doc["bufferViews"]) - 1

    def accessor(self, arr: np.ndarray, typ: str, ctype: int, minmax: bool = True, **extra: Any) -> int:
        vi = self.view(arr.tobytes())
        a = {"bufferView": vi, "componentType": ctype, "count": int(arr.shape[0]), "type": typ, **extra}
        if minmax:
            a2 = arr.reshape(arr.shape[0], -1)
            a["min"] = a2.min(axis=0).tolist()
            a["max"] = a2.max(axis=0).tolist()
        self._list("accessors").append(a)
        return len(self.doc["accessors"]) - 1

    def grid_mesh(self, tris_target: int, scale: float = 1.0, uv: bool = True, uv_sets: int = 1,
                  material: int | None = None, name: str | None = None, extra_attrs: dict | None = None,
                  minmax: bool = True) -> tuple[int, int, int]:
        """A triangle-list mesh with exactly ``tris_target`` triangles. Returns (mesh, tris, verts)."""
        quads = (tris_target + 1) // 2
        cols = max(1, int(np.ceil(np.sqrt(quads))))
        rows = (quads + cols - 1) // cols
        xs, ys = np.meshgrid(np.arange(cols + 1, dtype=np.float32), np.arange(rows + 1, dtype=np.float32))
        pos = np.stack([xs.ravel(), ys.ravel(), np.zeros(xs.size, np.float32)], axis=1)
        pos = pos / max(cols, rows) * scale
        q = np.arange(quads)
        r, c = q // cols, q % cols
        v0 = r * (cols + 1) + c
        v1, v2, v3 = v0 + 1, v0 + cols + 1, v0 + cols + 2
        tri = np.stack([np.stack([v0, v1, v2], 1), np.stack([v1, v3, v2], 1)], 1).reshape(-1, 3)[:tris_target]
        ctype = 5125 if pos.shape[0] > 65535 else 5123
        idx = tri.astype(np.uint32 if ctype == 5125 else np.uint16).ravel()
        attrs: dict[str, int] = {"POSITION": self.accessor(pos.astype(np.float32), "VEC3", 5126, minmax=minmax)}
        if uv:
            for k in range(uv_sets):
                attrs[f"TEXCOORD_{k}"] = self.accessor((pos[:, :2] / max(scale, 1e-9)).astype(np.float32), "VEC2", 5126)
        if extra_attrs:
            attrs.update(extra_attrs)
        ia = self.accessor(idx, "SCALAR", ctype, minmax=False)
        prim: dict[str, Any] = {"attributes": attrs, "indices": ia, "mode": 4}
        if material is not None:
            prim["material"] = material
        m: dict[str, Any] = {"primitives": [prim]}
        if name:
            m["name"] = name
        self._list("meshes").append(m)
        return len(self.doc["meshes"]) - 1, int(tri.shape[0]), int(pos.shape[0])

    def node(self, **kw: Any) -> int:
        self._list("nodes").append(kw)
        return len(self.doc["nodes"]) - 1

    def scene(self, roots: list[int]) -> None:
        self.doc["scenes"] = [{"nodes": roots}]
        self.doc["scene"] = 0

    def image_embedded(self, data: bytes, mime: str) -> int:
        vi = self.view(data)
        self._list("images").append({"bufferView": vi, "mimeType": mime})
        return len(self.doc["images"]) - 1

    def texture_material(self, image: int) -> int:
        self._list("textures").append({"source": image})
        t = len(self.doc["textures"]) - 1
        self._list("materials").append({"pbrMetallicRoughness": {"baseColorTexture": {"index": t}}})
        return len(self.doc["materials"]) - 1

    def finish_buffers(self, uri: str | None = None) -> None:
        while len(self.bin) % 4:
            self.bin += b"\x00"
        b: dict[str, Any] = {"byteLength": len(self.bin)}
        if uri is not None:
            b["uri"] = uri
        self.doc["buffers"] = [b]

    def glb(self) -> bytes:
        self.finish_buffers()
        return make_glb(self.doc, bytes(self.bin))


def make_glb(doc: dict, binchunk: bytes | None, json_pad: bytes = b" ") -> bytes:
    j = json.dumps(doc).encode("utf-8")
    while len(j) % 4:
        j += json_pad
    out = struct.pack("<II", len(j), 0x4E4F534A) + j
    if binchunk is not None:
        b = binchunk
        while len(b) % 4:
            b += b"\x00"
        out += struct.pack("<II", len(b), 0x004E4942) + b
    return struct.pack("<4sII", b"glTF", 2, 12 + len(out)) + out


def skinned(g: Gltf, joints: int, influences: int = 4) -> int:
    """Add a skin with ``joints`` joint nodes and a small skinned mesh; returns the mesh node."""
    root = g.node(name="root", children=[])
    jn = [root]
    for k in range(joints - 1):
        n = g.node(name=f"j{k}", translation=[0.0, 0.1, 0.0])
        g.doc["nodes"][root]["children"].append(n)
        jn.append(n)
    ibm = np.tile(np.eye(4, dtype=np.float32).T.ravel(), (joints, 1))
    ibm_a = g.accessor(ibm, "MAT4", 5126, minmax=False)
    g._list("skins").append({"joints": jn, "inverseBindMatrices": ibm_a})
    nverts = 4  # grid_mesh(1) has 4 vertices
    extra: dict[str, int] = {}
    n_sets = (influences + 3) // 4 if influences else 1
    for s in range(n_sets):
        js = np.tile(np.arange(s * 4, s * 4 + 4, dtype=np.uint16) % joints, (nverts, 1))
        ws = np.zeros((nverts, 4), np.float32)
        k = min(4, influences - s * 4)
        if k > 0:
            ws[:, :k] = 1.0 / max(influences, 1)
        extra[f"JOINTS_{s}"] = g.accessor(js, "VEC4", 5123, minmax=False)
        extra[f"WEIGHTS_{s}"] = g.accessor(ws, "VEC4", 5126, minmax=False)
    mi, _, _ = g.grid_mesh(1, extra_attrs=extra, uv=False)
    mn = g.node(mesh=mi, skin=len(g.doc["skins"]) - 1)
    return mn
