"""Strict JSON reading for spec files and dumps.

- Duplicate keys in one object are recorded (with their JSON Pointer path),
  never silently merged: Python's json module would keep the last one.
- ``NaN``, ``Infinity`` and ``-Infinity`` (which Python's json accepts) are
  refused; numbers that overflow to infinity are refused by the validators.
- Nesting deep enough to exhaust the parser is reported, not crashed on.
- Inputs are size-capped (RESOURCE_LIMIT) and must be regular files.
"""
from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path
from typing import Any

from .errors import EXIT_INPUT, EXIT_RESOURCE, MotionError

DEFAULT_MAX_SPEC_BYTES = 64 * 1024 * 1024
DEFAULT_MAX_DUMP_BYTES = 512 * 1024 * 1024


class JObject(dict):
    """A dict that remembers keys that appeared more than once."""

    __slots__ = ("duplicates",)

    def __init__(self, pairs: list[tuple[str, Any]]):
        super().__init__()
        self.duplicates: list[str] = []
        for k, v in pairs:
            if k in self and k not in self.duplicates:
                self.duplicates.append(k)
            self[k] = v


class JsonSyntaxError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def pointer(parts: list[Any] | tuple[Any, ...]) -> str:
    """RFC 6901 JSON Pointer for a path of keys and indexes."""
    out = []
    for p in parts:
        s = str(p).replace("~", "~0").replace("/", "~1")
        out.append(s)
    return "/" + "/".join(out) if out else ""


def _refuse_constant(name: str) -> Any:
    raise JsonSyntaxError("NON_FINITE_NUMBER", f"JSON constant {name} is not allowed (numbers must be finite)")


def loads_strict(text: str) -> Any:
    """Parses JSON text. Raises :class:`JsonSyntaxError` on any syntax problem."""
    try:
        return json.loads(text, object_pairs_hook=JObject, parse_constant=_refuse_constant)
    except JsonSyntaxError:
        raise
    except RecursionError as exc:
        raise JsonSyntaxError("JSON_TOO_DEEP", "JSON nesting is too deep to parse") from exc
    except json.JSONDecodeError as exc:
        raise JsonSyntaxError("JSON_SYNTAX", f"invalid JSON: {exc.msg} at line {exc.lineno} column {exc.colno}") from exc


def duplicate_key_paths(root: Any) -> list[str]:
    """JSON Pointers of every duplicated key (iterative: any depth)."""
    found: list[str] = []
    stack: list[tuple[Any, tuple]] = [(root, ())]
    while stack:
        node, path = stack.pop()
        if isinstance(node, JObject):
            for k in node.duplicates:
                found.append(pointer(path + (k,)))
            for k, v in node.items():
                if isinstance(v, (dict, list)):
                    stack.append((v, path + (k,)))
        elif isinstance(node, list):
            for i, v in enumerate(node):
                if isinstance(v, (dict, list)):
                    stack.append((v, path + (i,)))
    found.sort()
    return found


def check_input_file(path: str | Path, max_bytes: int, what: str) -> Path:
    p = Path(path)
    try:
        st = os.stat(p)
    except FileNotFoundError as exc:
        raise MotionError("INPUT_NOT_FOUND", EXIT_INPUT, f"{what} not found: {path}") from exc
    except OSError as exc:
        raise MotionError("INPUT_UNREADABLE", EXIT_INPUT, f"cannot open {what}: {path}: {exc}") from exc
    if not stat.S_ISREG(st.st_mode):
        raise MotionError("INPUT_NOT_A_FILE", EXIT_INPUT, f"{what} is not a regular file: {path}")
    if st.st_size > max_bytes:
        raise MotionError(
            "RESOURCE_LIMIT", EXIT_RESOURCE, f"{what} is {st.st_size} bytes, over the {max_bytes}-byte limit: {path}",
            {"size": st.st_size, "limit": max_bytes},
        )
    return p


def read_bytes(path: Path, what: str) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise MotionError("INPUT_UNREADABLE", EXIT_INPUT, f"cannot read {what}: {path}: {exc}") from exc


def decode_text(data: bytes, path: Path, what: str) -> str:
    try:
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            return data.decode("utf-16")
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise MotionError("INPUT_UNSUPPORTED", EXIT_INPUT, f"{what} is not UTF-8 text: {path}: {exc}") from exc


def input_record(path: str | Path, data: bytes) -> dict:
    return {"path": str(path), "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
