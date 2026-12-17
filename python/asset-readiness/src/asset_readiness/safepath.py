"""Resolution of file references found inside an asset (glTF uris, OBJ mtllib, MTL maps).

A reference is accepted only when it names a regular file inside the asset's own folder
(sub-folders allowed). Rejected, before touching the file system:
absolute paths, drive letters, UNC paths, any URI scheme, NUL/control characters and any ``..``
segment, checked after percent-decoding (so ``%2e%2e`` is ``..``). After that the resolved real
path (symlinks and junctions followed) must still lie inside the real folder.
"""
from __future__ import annotations

import base64
import os
import re
import stat
from urllib.parse import unquote_to_bytes

from .errors import AssetError

_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:")
_DRIVE = re.compile(r"^[A-Za-z]:")
_WIN_DEVICE = re.compile(r"^(CON|PRN|AUX|NUL|COM[0-9\u00b9\u00b2\u00b3]|LPT[0-9\u00b9\u00b2\u00b3]|CONIN\$|CONOUT\$)(\..*)?$",
                         re.IGNORECASE)


class UnsafeReference(AssetError):
    def __init__(self, ref: str, why: str) -> None:
        super().__init__("REFERENCE_UNSAFE", f"refused file reference {ref!r}: {why}",
                         details={"reference": ref, "why": why})


class MissingReference(AssetError):
    def __init__(self, ref: str, why: str) -> None:
        super().__init__("REFERENCE_MISSING", f"referenced file {ref!r} not found: {why}",
                         details={"reference": ref, "why": why})


def decode_uri_path(ref: str, percent: bool = True) -> str:
    """Percent-decode a relative URI reference into a path string (UTF-8)."""
    if not percent:
        return ref
    raw = unquote_to_bytes(ref)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise UnsafeReference(ref, "percent-decoded bytes are not UTF-8") from exc


def check_relative(ref: str, decoded: str) -> list[str]:
    """Return the path segments of a safe relative reference, or raise UnsafeReference."""
    if decoded == "":
        raise UnsafeReference(ref, "empty reference")
    if any(ord(c) < 32 or ord(c) == 127 for c in decoded):
        raise UnsafeReference(ref, "control or NUL character")
    if decoded.startswith(("/", "\\")):
        raise UnsafeReference(ref, "absolute or UNC path")
    if _DRIVE.match(decoded):
        raise UnsafeReference(ref, "drive letter")
    if _SCHEME.match(ref) or _SCHEME.match(decoded):
        raise UnsafeReference(ref, "URI scheme (only relative references are read)")
    segs = re.split(r"[\\/]", decoded)
    for s in segs:
        if s == "..":
            raise UnsafeReference(ref, "'..' segment")
        if s.strip() == "" and s != "":
            raise UnsafeReference(ref, "blank segment")
        if ":" in s:
            raise UnsafeReference(ref, "':' in a segment (drive or alternate stream)")
        if s and s not in (".",) and (s.endswith(".") or s.endswith(" ")):
            raise UnsafeReference(ref, "segment ends in '.' or space (Windows strips them: '...' or '.. ' would act as '..')")
        if _WIN_DEVICE.match(s.strip()):
            raise UnsafeReference(ref, "Windows device name")
    segs = [s for s in segs if s not in ("", ".")]
    if not segs:
        raise UnsafeReference(ref, "names no file")
    return segs


def resolve_inside(base_dir: str, ref: str, percent: bool = True) -> str:
    """Resolve ``ref`` against ``base_dir``; the result must be a regular file inside it."""
    decoded = decode_uri_path(ref, percent)
    segs = check_relative(ref, decoded)
    from ._netpath import link_problem, network_path
    if network_path(base_dir):
        raise UnsafeReference(ref, "the asset's folder is a network location (offline tool)")
    why = link_problem(base_dir)
    root = os.path.realpath(base_dir) if why is None else ""
    cand = os.path.join(root, *segs)
    why = why or link_problem(cand)  # before realpath, which would follow a link to \\host\share
    if why:
        raise UnsafeReference(ref, why)
    real = os.path.realpath(cand)
    try:
        inside = os.path.commonpath([os.path.normcase(root), os.path.normcase(real)]) == os.path.normcase(root)
    except ValueError:
        inside = False
    if not inside or os.path.normcase(real) == os.path.normcase(root):
        raise UnsafeReference(ref, "resolves outside the asset's folder")
    try:
        st = os.stat(real)
    except OSError as exc:
        raise MissingReference(ref, exc.strerror or str(exc)) from exc
    if not stat.S_ISREG(st.st_mode):
        raise UnsafeReference(ref, "not a regular file")
    return real


def parse_data_uri(uri: str, max_bytes: int) -> tuple[str, bytes]:
    """Decode a ``data:`` URI. Size is checked from the encoded length before decoding."""
    head, sep, payload = uri.partition(",")
    if not sep:
        raise AssetError("DATA_URI_INVALID", "data: URI without a comma")
    meta = head[5:]
    parts = meta.split(";")
    mime = parts[0] or "text/plain"
    is_b64 = len(parts) > 1 and parts[-1].lower() == "base64"
    if is_b64:
        est = (len(payload) * 3) // 4
        if est > max_bytes + 3:
            raise AssetError("DATA_URI_TOO_LARGE", f"data: URI decodes to about {est} bytes, over {max_bytes}")
        try:
            data = base64.b64decode(payload.strip(), validate=True)
        except (ValueError, base64.binascii.Error) as exc:  # type: ignore[attr-defined]
            raise AssetError("DATA_URI_INVALID", f"data: URI base64 is invalid: {exc}") from exc
    else:
        if len(payload) > max_bytes * 3 + 3:
            raise AssetError("DATA_URI_TOO_LARGE", "data: URI too large")
        data = unquote_to_bytes(payload)
    return mime, data
