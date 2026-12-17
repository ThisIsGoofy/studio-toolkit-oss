"""Strict, bounded JSON loading for records and artifacts read by verifiers.

Refuses: documents over a byte cap, nesting deeper than 64, duplicate object keys, NaN/Infinity,
numbers that overflow to infinity, integers outside the signed 64-bit range, invalid UTF-8.
"""
from __future__ import annotations

import json
import os
import re
import stat
from typing import Any

from . import errors as E

MAX_DEPTH = 64
DEFAULT_MAX_BYTES = 16 * 1024 * 1024
INT_MIN = -(2 ** 63)
INT_MAX = 2 ** 63 - 1

# Only these characters matter for nesting: quotes, backslashes and brackets.
_SPECIAL = re.compile(r'["\\\[\]{}]')


class JSONLoadError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _check_depth(text: str, max_depth: int) -> None:
    """Single left-to-right pass over the special characters: O(n), no backtracking.

    Inside a string a backslash escapes the next character, so an escaped quote never ends the
    string. Brackets inside strings are not counted. A string that never ends simply stops the
    counting; the parser then rejects the document.
    """
    depth = 0
    in_string = False
    skip_to = -1
    for m in _SPECIAL.finditer(text):
        pos = m.start()
        if pos < skip_to:
            continue
        ch = m.group()
        if in_string:
            if ch == "\\":
                skip_to = pos + 2
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch in "[{":
            depth += 1
            if depth > max_depth:
                raise JSONLoadError("JSON_TOO_DEEP", f"JSON nesting deeper than {max_depth}")
        elif ch in "]}":
            depth -= 1


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise JSONLoadError("DUPLICATE_KEY", f"duplicate object key: {k!r}")
        out[k] = v
    return out


def _parse_int(s: str) -> int:
    digits = s.lstrip("-")
    if len(digits) > 19:
        raise JSONLoadError("NUMBER_OUT_OF_RANGE", "integer outside the signed 64-bit range")
    v = int(s)
    if v < INT_MIN or v > INT_MAX:
        raise JSONLoadError("NUMBER_OUT_OF_RANGE", "integer outside the signed 64-bit range")
    return v


def _parse_float(s: str) -> float:
    if len(s) > 400:
        raise JSONLoadError("NUMBER_OUT_OF_RANGE", "number literal too long")
    v = float(s)
    if v != v or v in (float("inf"), float("-inf")):
        raise JSONLoadError("NUMBER_OUT_OF_RANGE", f"number overflows a 64-bit float: {s[:40]}")
    return v


def _parse_constant(s: str) -> Any:
    raise JSONLoadError("NUMBER_OUT_OF_RANGE", f"{s} is not valid JSON")


def loads_strict(text: str, max_depth: int = MAX_DEPTH) -> Any:
    _check_depth(text, max_depth)
    try:
        return json.loads(text, object_pairs_hook=_pairs, parse_int=_parse_int,
                          parse_float=_parse_float, parse_constant=_parse_constant)
    except JSONLoadError:
        raise
    except json.JSONDecodeError as exc:
        raise JSONLoadError("JSON_SYNTAX", f"invalid JSON: {exc.msg} (line {exc.lineno}, column {exc.colno})") from None
    except RecursionError:
        raise JSONLoadError("JSON_TOO_DEEP", "JSON nesting too deep") from None
    except ValueError as exc:
        raise JSONLoadError("JSON_SYNTAX", f"invalid JSON: {exc}") from None


def decode_strict(data: bytes, max_depth: int = MAX_DEPTH) -> Any:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise JSONLoadError("NOT_UTF8", f"not valid UTF-8 at byte {exc.start}") from None
    return loads_strict(text, max_depth)


def read_input_file(path: str, max_bytes: int = DEFAULT_MAX_BYTES) -> bytes:
    """Read a whole input file with the contract's input checks (regular file, size cap).

    Raises EvidenceError: INPUT_NOT_FOUND, INPUT_NOT_A_FILE, INPUT_UNREADABLE (exit 2) or
    RESOURCE_LIMIT (exit 6).
    """
    try:
        st = os.stat(path)
    except FileNotFoundError:
        raise E.EvidenceError(E.INPUT_NOT_FOUND, f"input not found: {path}") from None
    except (OSError, ValueError) as exc:
        raise E.EvidenceError(E.INPUT_UNREADABLE, f"cannot stat input: {path}: {exc}") from None
    if not stat.S_ISREG(st.st_mode):
        raise E.EvidenceError(E.INPUT_NOT_A_FILE, f"input is not a regular file: {path}")
    if st.st_size > max_bytes:
        raise E.EvidenceError(E.RESOURCE_LIMIT,
                              f"input is {st.st_size} bytes, over the cap of {max_bytes} bytes",
                              {"size": st.st_size, "max_bytes": max_bytes})
    try:
        with open(path, "rb") as fh:
            data = fh.read(max_bytes + 1)
    except OSError as exc:
        raise E.EvidenceError(E.INPUT_UNREADABLE, f"cannot read input: {path}: {exc}") from None
    if len(data) > max_bytes:
        raise E.EvidenceError(E.RESOURCE_LIMIT, f"input grew past the cap of {max_bytes} bytes",
                              {"max_bytes": max_bytes})
    return data
