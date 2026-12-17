"""Write small generated assets with known ground truth for the asset-import-preflight dry run.

  ok_crate.glb        1 mesh, 12 triangles (a box), positions in [-1, 1]: no error rule breached
  heavy_rock.glb      1 mesh, 20,001 triangles (indices repeat one triangle): over the 20,000 limit
  wide_banner.png     4097 x 1 greyscale: one side over 4096
  sign_256.png        256 x 256 RGB: within every image rule
  barrel.fbx          a binary FBX header only: content rules cannot be inspected

Usage: python make_assets.py <out-dir>
"""
from __future__ import annotations

import json
import struct
import sys
import zlib
from pathlib import Path

BOX_POS = [(-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1), (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)]
BOX_IDX = [0, 1, 2, 0, 2, 3, 4, 6, 5, 4, 7, 6, 0, 4, 5, 0, 5, 1, 1, 5, 6, 1, 6, 2,
           2, 6, 7, 2, 7, 3, 3, 7, 4, 3, 4, 0]


def glb(positions: list[tuple[float, float, float]], indices: list[int]) -> bytes:
    pos = b"".join(struct.pack("<3f", *p) for p in positions)
    idx = struct.pack(f"<{len(indices)}I", *indices)
    pad = (-len(pos)) % 4
    binary = pos + b"\0" * pad + idx
    binary += b"\0" * ((-len(binary)) % 4)
    mins = [min(p[i] for p in positions) for i in range(3)]
    maxs = [max(p[i] for p in positions) for i in range(3)]
    doc = {
        "asset": {"version": "2.0", "generator": "skills dry run"},
        "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0, "name": "Mesh"}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "mode": 4}]}],
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": len(pos), "target": 34962},
                        {"buffer": 0, "byteOffset": len(pos) + pad, "byteLength": len(idx), "target": 34963}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": len(positions), "type": "VEC3",
                       "min": mins, "max": maxs},
                      {"bufferView": 1, "componentType": 5125, "count": len(indices), "type": "SCALAR"}],
    }
    js = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    js += b" " * ((-len(js)) % 4)
    body = struct.pack("<I4s", len(js), b"JSON") + js + struct.pack("<I4s", len(binary), b"BIN\0") + binary
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body


def png(width: int, height: int, colour_type: int) -> bytes:
    channels = {0: 1, 2: 3}[colour_type]
    raw = b"".join(b"\0" + bytes([128]) * (width * channels) for _ in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, colour_type, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def main() -> int:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    (out / "ok_crate.glb").write_bytes(glb(BOX_POS, BOX_IDX))
    (out / "heavy_rock.glb").write_bytes(glb(BOX_POS[:3], [0, 1, 2] * 20001))
    (out / "wide_banner.png").write_bytes(png(4097, 1, 0))
    (out / "sign_256.png").write_bytes(png(256, 256, 2))
    (out / "barrel.fbx").write_bytes(b"Kaydara FBX Binary  \x00\x1a\x00" + struct.pack("<I", 7400) + b"\0" * 64)
    print("wrote 5 assets")
    return 0


if __name__ == "__main__":
    sys.exit(main())
