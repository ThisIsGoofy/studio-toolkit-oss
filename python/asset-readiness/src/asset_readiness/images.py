"""PNG and JPEG header inspection (PNG spec / ISO 15948; JPEG ITU-T T.81 + JFIF/Adobe APP14).

Works on any sliceable buffer (bytes, memoryview, mmap). Only headers are read, chunk by chunk or
segment by segment; pixel data is never decoded, so memory does not depend on image size.
"""
from __future__ import annotations

import struct
import zlib
from typing import Any

from .errors import AssetError

PNG_SIG = b"\x89PNG\r\n\x1a\n"
_PNG_COLOR = {0: ("grayscale", 1, (1, 2, 4, 8, 16)), 2: ("rgb", 3, (8, 16)),
              3: ("palette", 1, (1, 2, 4, 8)), 4: ("grayscale_alpha", 2, (8, 16)),
              6: ("rgba", 4, (8, 16))}
_SOF_PROGRESSIVE = {0xC2, 0xC6, 0xCA, 0xCE}
_SOF = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
_MAX_DIM = 2**31 - 1


def sniff(head: bytes) -> str | None:
    if head.startswith(PNG_SIG):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    return None


def parse_image(buf: Any, where: str = "image") -> dict[str, Any]:
    head = bytes(buf[:8])
    kind = sniff(head)
    if kind == "png":
        return parse_png(buf, where)
    if kind == "jpeg":
        return parse_jpeg(buf, where)
    raise AssetError("IMAGE_FORMAT_UNKNOWN", f"{where}: not a PNG or JPEG", code="INPUT_UNSUPPORTED")


def parse_png(buf: Any, where: str = "png") -> dict[str, Any]:
    n = len(buf)
    if n < 8 or bytes(buf[:8]) != PNG_SIG:
        raise AssetError("PNG_SIGNATURE", f"{where}: bad PNG signature")
    pos = 8
    ihdr: dict[str, Any] | None = None
    has_trns = False
    chunks = 0
    idat = 0
    seen_iend = False
    while pos < n:
        if pos + 8 > n:
            raise AssetError("PNG_TRUNCATED", f"{where}: chunk header truncated at byte {pos}")
        length, ctype = struct.unpack(">I4s", bytes(buf[pos:pos + 8]))
        if length > 2**31 - 1:
            raise AssetError("PNG_CHUNK_LENGTH", f"{where}: chunk length {length} over 2^31-1")
        end = pos + 12 + length
        if end > n:
            raise AssetError("PNG_TRUNCATED", f"{where}: chunk {ctype!r} at byte {pos} declares {length} bytes, "
                             f"past the end ({n} bytes)")
        chunks += 1
        if chunks == 1 and ctype != b"IHDR":
            raise AssetError("PNG_NO_IHDR", f"{where}: first chunk is {ctype!r}, not IHDR")
        if ctype == b"IHDR":
            if chunks != 1 or length != 13:
                raise AssetError("PNG_IHDR", f"{where}: IHDR misplaced or wrong length {length}")
            data = bytes(buf[pos + 8:pos + 21])
            crc = struct.unpack(">I", bytes(buf[pos + 21:pos + 25]))[0]
            if zlib.crc32(b"IHDR" + data) & 0xFFFFFFFF != crc:
                raise AssetError("PNG_CRC", f"{where}: IHDR CRC mismatch")
            w, h, depth, ctype_v, comp, filt, inter = struct.unpack(">IIBBBBB", data)
            if not (0 < w <= _MAX_DIM and 0 < h <= _MAX_DIM):
                raise AssetError("PNG_DIMENSIONS", f"{where}: invalid dimensions {w}x{h}")
            if ctype_v not in _PNG_COLOR or depth not in _PNG_COLOR[ctype_v][2]:
                raise AssetError("PNG_COLOR", f"{where}: invalid colour type {ctype_v} / bit depth {depth}")
            if comp != 0 or filt != 0 or inter not in (0, 1):
                raise AssetError("PNG_METHOD", f"{where}: invalid compression/filter/interlace method")
            ihdr = {"width": w, "height": h, "bit_depth": depth, "color_type": ctype_v,
                    "color": _PNG_COLOR[ctype_v][0], "channels": _PNG_COLOR[ctype_v][1],
                    "interlaced": inter == 1}
        elif ctype == b"tRNS":
            has_trns = True
        elif ctype == b"IDAT":
            idat += 1
        elif ctype == b"IEND":
            seen_iend = True
            break
        pos = end
    if ihdr is None:
        raise AssetError("PNG_NO_IHDR", f"{where}: no IHDR chunk")
    if idat == 0:
        raise AssetError("PNG_NO_IDAT", f"{where}: no IDAT chunk")
    if not seen_iend:
        raise AssetError("PNG_TRUNCATED", f"{where}: no IEND chunk (file truncated)")
    has_alpha = ihdr["color_type"] in (4, 6) or has_trns
    return {"format": "png", **ihdr, "has_alpha": has_alpha, "alpha_source":
            ("channel" if ihdr["color_type"] in (4, 6) else "tRNS" if has_trns else None),
            "bytes": n, "progressive": None, "cmyk": False}


def parse_jpeg(buf: Any, where: str = "jpeg") -> dict[str, Any]:
    n = len(buf)
    if bytes(buf[:2]) != b"\xff\xd8":
        raise AssetError("JPEG_SOI", f"{where}: no SOI marker")
    if n < 4:
        raise AssetError("JPEG_TRUNCATED", f"{where}: file ends after the SOI marker")
    pos = 2
    sof: dict[str, Any] | None = None
    adobe_transform: int | None = None
    has_exif = False
    has_jfif = False
    saw_sos = False
    while True:
        # skip fill bytes
        if pos >= n:
            break
        if buf[pos] != 0xFF:
            raise AssetError("JPEG_MARKER", f"{where}: expected a marker at byte {pos}")
        while pos < n and buf[pos] == 0xFF:
            pos += 1
        if pos >= n:
            break
        marker = buf[pos]
        pos += 1
        if marker == 0xD9:  # EOI
            break
        if marker == 0x01 or 0xD0 <= marker <= 0xD7:
            continue  # standalone markers
        if pos + 2 > n:
            raise AssetError("JPEG_TRUNCATED", f"{where}: segment length truncated at byte {pos}")
        seglen = (buf[pos] << 8) | buf[pos + 1]
        if seglen < 2 or pos + seglen > n:
            raise AssetError("JPEG_TRUNCATED", f"{where}: segment 0x{marker:02X} at byte {pos} declares "
                             f"{seglen} bytes, past the end ({n} bytes)")
        body = pos + 2
        if marker in _SOF:
            if seglen < 8:
                raise AssetError("JPEG_SOF", f"{where}: SOF segment too short")
            prec = buf[body]
            h = (buf[body + 1] << 8) | buf[body + 2]
            w = (buf[body + 3] << 8) | buf[body + 4]
            nc = buf[body + 5]
            if seglen != 8 + 3 * nc:
                raise AssetError("JPEG_SOF", f"{where}: SOF length {seglen} does not match {nc} components")
            if w == 0 or nc == 0:
                raise AssetError("JPEG_SOF", f"{where}: invalid SOF (width {w}, components {nc})")
            if sof is None:
                sof = {"marker": marker, "precision": prec, "height": h, "width": w, "components": nc}
        elif marker == 0xE0 and bytes(buf[body:body + 5]) == b"JFIF\x00":
            has_jfif = True
        elif marker == 0xE1 and bytes(buf[body:body + 6]) == b"Exif\x00\x00":
            has_exif = True  # the EXIF thumbnail inside is skipped with the segment
        elif marker == 0xEE and seglen >= 14 and bytes(buf[body:body + 5]) == b"Adobe":
            adobe_transform = buf[body + 11]
        if marker == 0xDA:  # SOS: entropy-coded data follows; headers are done
            saw_sos = True
            break
        pos += seglen
    if sof is None:
        raise AssetError("JPEG_NO_SOF", f"{where}: no frame header (SOF) before the scan or end of file"
                         + (" (only EXIF metadata found)" if has_exif else ""))
    if not saw_sos:
        raise AssetError("JPEG_TRUNCATED", f"{where}: no scan (SOS) segment: file truncated or empty")
    nc = sof["components"]
    color = {1: "grayscale", 3: "ycbcr" if adobe_transform != 0 else "rgb",
             4: "ycck" if adobe_transform == 2 else "cmyk"}.get(nc, f"{nc}-component")
    return {"format": "jpeg", "width": sof["width"], "height": sof["height"] or None,
            "height_in_dnl": sof["height"] == 0, "bit_depth": sof["precision"], "color_type": None,
            "color": color, "channels": nc, "interlaced": None, "has_alpha": False, "alpha_source": None,
            "bytes": n, "progressive": sof["marker"] in _SOF_PROGRESSIVE,
            "arithmetic": sof["marker"] >= 0xC9, "cmyk": nc == 4, "exif": has_exif, "jfif": has_jfif}
