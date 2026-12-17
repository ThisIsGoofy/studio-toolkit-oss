"""Format detection and dispatch. Returns facts about one file, or raises AssetError (exit 2)."""
from __future__ import annotations

import hashlib
import mmap
import os
import stat
from typing import Any

from . import errors as E
from .errors import AssetError
from .fbx import fbx_kind, inspect_fbx
from .gltf import inspect_gltf
from .images import parse_jpeg, parse_png, sniff
from .obj import inspect_obj

EXT_FORMAT = {".glb": "glb", ".gltf": "gltf", ".obj": "obj", ".fbx": "fbx", ".png": "png",
              ".jpg": "jpeg", ".jpeg": "jpeg"}


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            b = fh.read(1 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def sniff_content(head: bytes) -> str | None:
    """Anchored content signatures only (offset 0 or the first non-blank line)."""
    if head.startswith(b"glTF"):
        return "glb"
    img = sniff(head)
    if img:
        return img
    if fbx_kind(head):
        return "fbx"
    if head.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"{"):
        return "gltf"
    return None


def detect(path: str, head: bytes) -> tuple[str, str | None, str | None]:
    """Return (parser to use, extension format, content signature).

    Review fix 1: the extension decides the parser whenever it names a supported format; the
    content signature is only used when the extension is unknown. A disagreement is reported, and
    if the extension's parser fails the file is exit 2 (never re-parsed as something else).
    """
    ext = os.path.splitext(path)[1].lower()
    by_ext = EXT_FORMAT.get(ext)
    content = sniff_content(head)
    if by_ext is not None:
        return by_ext, by_ext, content
    if content is None:
        raise AssetError("FORMAT_UNSUPPORTED", f"unsupported file type {ext or '(no extension)'!r}; "
                         "supported: .glb .gltf .obj .fbx .png .jpg .jpeg", code=E.INPUT_UNSUPPORTED)
    return content, None, content


def inspect_file(path: str, hash_input: bool = True) -> dict[str, Any]:
    """Inspect one file. Raises AssetError for missing, unsupported or corrupt input."""
    try:
        st = os.stat(path)
    except FileNotFoundError as exc:
        raise AssetError("NOT_FOUND", f"no such file: {path}", code=E.INPUT_NOT_FOUND) from exc
    except OSError as exc:
        raise AssetError("STAT_FAILED", f"cannot open {path}: {exc.strerror}", code=E.INPUT_UNREADABLE) from exc
    if not stat.S_ISREG(st.st_mode):
        raise AssetError("NOT_A_FILE", f"not a regular file: {path}", code=E.INPUT_NOT_A_FILE)
    size = st.st_size
    try:
        with open(path, "rb") as fh:
            head = fh.read(4096)
    except OSError as exc:
        raise AssetError("READ_FAILED", f"cannot read {path}: {exc.strerror}", code=E.INPUT_UNREADABLE) from exc
    if size == 0:
        raise AssetError("EMPTY_FILE", f"file is empty: {path}")
    fmt, by_ext, content = detect(path, head)
    warnings: list[dict[str, Any]] = []
    mismatch = by_ext is not None and content is not None and content != by_ext
    if mismatch:
        warnings.append({"code": "EXTENSION_MISMATCH",
                         "message": f"extension says {by_ext}, content signature looks like {content}; "
                                    f"parsed as {by_ext}"})
    try:
        if fmt in ("glb", "gltf"):
            facts, w = inspect_gltf(path, size, fmt == "glb")
        elif fmt == "obj":
            facts, w = inspect_obj(path, size)
        elif fmt == "fbx":
            facts, w = inspect_fbx(path, size)
        else:
            with open(path, "rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as mm:
                img = (parse_png if fmt == "png" else parse_jpeg)(mm, os.path.basename(path))
            facts = {"format": fmt, "image": img, "images": [dict(img, index=0, origin="file")]}
            w = []
    except AssetError as exc:
        if mismatch:
            exc.details = dict(exc.details or {}, extension_format=by_ext, content_signature=content)
            exc.message += f" (the extension says {by_ext}; the content looks like {content})"
        raise
    except (RecursionError, MemoryError) as exc:
        raise AssetError("RESOURCE", f"input too complex to inspect: {type(exc).__name__}") from exc
    except OSError as exc:
        raise AssetError("READ_FAILED", f"cannot read {path}: {exc.strerror or exc}") from exc
    warnings.extend(w)
    facts["file_bytes"] = size
    facts["extension"] = os.path.splitext(path)[1].lower()
    return {"input": {"path": path, "size": size, "sha256": sha256_file(path) if hash_input else None},
            "format": fmt, "facts": facts, "warnings": warnings}
