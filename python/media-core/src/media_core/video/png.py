"""Minimal PNG writer (RFC 2083) using only zlib and numpy.

Writer: 8-bit greyscale (colour type 0) or RGB (colour type 2), non-interlaced, filter type 0 on every row.
(The tests decode the output with their own independent reader.)
"""
from __future__ import annotations

import struct
import zlib

import numpy as np

_SIG = b"\x89PNG\r\n\x1a\n"


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def encode_png(img: np.ndarray, level: int = 6) -> bytes:
    a = np.ascontiguousarray(img, dtype=np.uint8)
    if a.ndim == 2:
        ctype, ch = 0, 1
    elif a.ndim == 3 and a.shape[2] == 3:
        ctype, ch = 2, 3
    else:
        raise ValueError(f"unsupported image shape {a.shape}")
    h, w = a.shape[:2]
    if h < 1 or w < 1:
        raise ValueError("empty image")
    raw = np.zeros((h, 1 + w * ch), dtype=np.uint8)  # filter byte 0 (None) per row
    raw[:, 1:] = a.reshape(h, w * ch)
    ihdr = struct.pack(">IIBBBBB", w, h, 8, ctype, 0, 0, 0)
    return _SIG + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw.tobytes(), level)) + _chunk(b"IEND", b"")


def write_png(path: str, img: np.ndarray, overwrite: bool = False) -> None:
    data = encode_png(img)
    with open(path, "wb" if overwrite else "xb") as f:
        f.write(data)
