"""FBX header check only (v0). FBX content is NOT parsed: geometry, textures, skins and
animations are reported as not inspected.

Detection is anchored (review fix 1): binary FBX only by its exact 23-byte magic at offset 0;
ASCII FBX only when the first non-blank line is a ';' comment of the form '; FBX <x>.<y>.<z>'.
Nothing inside JSON strings or OBJ comments can match.
"""
from __future__ import annotations

import re
import struct
from typing import Any

from .errors import AssetError

BIN_MAGIC = b"Kaydara FBX Binary  \x00\x1a\x00"
_ASCII_FIRST = re.compile(rb"^;[ \t]*FBX[ \t]+(\d+)\.(\d+)\.(\d+)")
_ASCII_VER = re.compile(rb"^[ \t]*FBXVersion[ \t]*:[ \t]*(\d+)[ \t]*\r?$", re.MULTILINE)


def first_nonblank_line(head: bytes) -> bytes:
    h = head[3:] if head.startswith(b"\xef\xbb\xbf") else head
    for line in h.split(b"\n"):
        s = line.strip(b" \t\r")
        if s:
            return s
    return b""


def fbx_kind(head: bytes) -> str | None:
    """'binary', 'ascii' or None, by anchored checks only."""
    if head.startswith(BIN_MAGIC):
        return "binary"
    if _ASCII_FIRST.match(first_nonblank_line(head)):
        return "ascii"
    return None


def inspect_fbx(path: str, size: int) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    with open(path, "rb") as fh:
        head = fh.read(65536)
    kind = fbx_kind(head)
    if kind == "binary":
        if len(head) < 27:
            raise AssetError("FBX_TRUNCATED", "binary FBX header truncated (needs 27 bytes)")
        version = struct.unpack("<I", head[23:27])[0]
    elif kind == "ascii":
        m = _ASCII_VER.search(head)
        if m:
            version = int(m.group(1))
        else:
            h = _ASCII_FIRST.match(first_nonblank_line(head))
            assert h is not None
            version = int(h.group(1)) * 1000 + int(h.group(2)) * 100 + int(h.group(3))
    else:
        raise AssetError("FBX_HEADER", "not a recognisable FBX file (no binary magic at offset 0, and the "
                         "first non-blank line is not a '; FBX x.y.z' comment)")
    facts = {"format": "fbx", "fbx": {"encoding": kind, "version": version,
                                      "version_text": f"{version // 1000}.{(version % 1000) // 100}"},
             "inspected": False,
             "not_inspected": "FBX content (meshes, triangles, materials, textures, skins, animations, scale) "
                              "is not parsed in v0; only the header was read"}
    warnings = [{"code": "FBX_NOT_INSPECTED", "message": facts["not_inspected"]}]
    return facts, warnings
