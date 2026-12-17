"""Test helpers: run the CLI as a subprocess, and an independent PNG reader (zlib + numpy, RFC 2083)."""
from __future__ import annotations

import json
import struct
import subprocess
import zlib

import numpy as np

from common.measure import cli, cli_env


def run_cli(*args: str, env: dict | None = None, env_extra: dict | None = None, timeout: float = 600):
    """Run `python -m media_core ...`. Returns (returncode, parsed JSON or None, stderr, stdout)."""
    e = env if env is not None else cli_env(env_extra)
    p = subprocess.run(cli(*args), capture_output=True, env=e, timeout=timeout)
    out = p.stdout.decode("utf-8")
    err = p.stderr.decode("utf-8", "replace")
    js = None
    if "--json" in args:
        lines = [ln for ln in out.splitlines() if ln.strip()]
        assert len(lines) == 1, f"--json must print exactly one object, got {len(lines)} lines: {out[:500]!r}"
        js = json.loads(lines[0])
    return p.returncode, js, err, out


def read_png(path: str) -> np.ndarray:
    """Independent PNG decoder for 8-bit gray/RGB/RGBA non-interlaced images (all filter types)."""
    with open(path, "rb") as f:
        data = f.read()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "bad PNG signature"
    pos, idat, ihdr, seen_end = 8, b"", None, False
    while pos < len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        crc = struct.unpack(">I", data[pos + 8 + length:pos + 12 + length])[0]
        assert zlib.crc32(kind + body) & 0xFFFFFFFF == crc, f"CRC mismatch in {kind}"
        if kind == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat += body
        elif kind == b"IEND":
            seen_end = True
            break
        pos += 12 + length
    assert ihdr and seen_end
    w, h, depth, ctype, _, _, interlace = ihdr
    ch = {0: 1, 2: 3, 6: 4}[ctype]
    assert depth == 8 and interlace == 0
    raw = zlib.decompress(idat)
    stride = w * ch
    assert len(raw) == h * (stride + 1)
    img = np.zeros((h, stride), dtype=np.int64)
    prev = np.zeros(stride, dtype=np.int64)
    for y in range(h):
        ftype = raw[y * (stride + 1)]
        line = np.frombuffer(raw, np.uint8, stride, y * (stride + 1) + 1).astype(np.int64)
        if ftype == 0:
            cur = line
        elif ftype == 2:
            cur = (line + prev) % 256
        else:
            cur = line.copy()
            for x in range(stride):
                a = cur[x - ch] if x >= ch else 0
                b = prev[x]
                c = prev[x - ch] if x >= ch else 0
                if ftype == 1:
                    pred = a
                elif ftype == 3:
                    pred = (a + b) // 2
                else:
                    p = a + b - c
                    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                    pred = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                cur[x] = (cur[x] + pred) % 256
        img[y] = cur
        prev = cur
    img = img.astype(np.uint8)
    return img.reshape(h, w) if ch == 1 else img.reshape(h, w, ch)
