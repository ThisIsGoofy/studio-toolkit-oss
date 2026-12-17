"""A hand-written parser for the small front-matter subset in specs/knowledge-tools.md section 2.

Supported, between a first line `---` and the next line `---`:

- `key: value` scalars (optionally wrapped in matching single or double quotes);
- `key: [a, b]` flow lists of scalars;
- blank lines and `# comment` lines.

Nothing is ever evaluated: YAML tags, anchors, block scalars and nested maps are not YAML here,
they are either plain strings or reported as problems. The parser never raises on note content.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Union

Value = Union[str, list]

KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]{0,63}$")
MAX_FRONT_MATTER_LINES = 200
MAX_VALUE_CHARS = 4096


@dataclass
class FrontMatter:
    present: bool = False
    terminated: bool = False
    data: dict[str, Value] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    body: str = ""


def _unquote(v: str) -> str:
    if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
        return v[1:-1]
    return v


def _split_flow_list(inner: str) -> list[str] | None:
    """Split `a, "b, c", d` respecting quotes. None when quotes are unbalanced."""
    items: list[str] = []
    buf: list[str] = []
    quote = ""
    for ch in inner:
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = ""
        elif ch in ("'", '"'):
            quote = ch
            buf.append(ch)
        elif ch == ",":
            items.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    if quote:
        return None
    items.append("".join(buf))
    out = [_unquote(i.strip()) for i in items]
    if len(out) == 1 and out[0] == "":
        return []
    return out


def _strip_comment(raw: str) -> str:
    """Remove a trailing ` # comment` that is outside quotes."""
    quote = ""
    for i, ch in enumerate(raw):
        if quote:
            if ch == quote:
                quote = ""
        elif ch in ("'", '"'):
            quote = ch
        elif ch == "#" and (i == 0 or raw[i - 1] in " \t"):
            return raw[:i].rstrip()
    return raw


def parse(text: str) -> FrontMatter:
    """Parse front matter from a note's full text (a leading BOM is ignored)."""
    fm = FrontMatter()
    if text.startswith("﻿"):
        text = text[1:]
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\r\n").rstrip(" \t") != "---":
        fm.body = text
        return fm
    fm.present = True
    end = None
    for i in range(1, min(len(lines), MAX_FRONT_MATTER_LINES + 2)):
        if lines[i].rstrip("\r\n").rstrip(" \t") == "---":
            end = i
            break
    if end is None:
        fm.problems.append(
            "front matter has no closing '---' line"
            + (f" within {MAX_FRONT_MATTER_LINES} lines" if len(lines) > MAX_FRONT_MATTER_LINES + 1 else "")
        )
        fm.body = text
        return fm
    fm.terminated = True
    fm.body = "".join(lines[end + 1:])
    for lineno, raw_line in enumerate(lines[1:end], start=2):
        line = raw_line.rstrip("\r\n")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line[0] in " \t":
            fm.problems.append(f"line {lineno}: indented or nested values are not supported")
            continue
        if ":" not in line:
            fm.problems.append(f"line {lineno}: expected 'key: value'")
            continue
        key, _, raw = line.partition(":")
        key = key.strip()
        if not KEY_RE.match(key):
            fm.problems.append(f"line {lineno}: invalid key")
            continue
        raw = _strip_comment(raw.strip())
        if len(raw) > MAX_VALUE_CHARS:
            fm.problems.append(f"line {lineno}: value of '{key}' is longer than {MAX_VALUE_CHARS} characters")
            continue
        if key in fm.data:
            fm.problems.append(f"line {lineno}: duplicate key '{key}' (the first value is kept)")
            continue
        value: Value
        if raw.startswith("["):
            if not raw.endswith("]"):
                fm.problems.append(f"line {lineno}: unterminated list for '{key}'")
                continue
            items = _split_flow_list(raw[1:-1])
            if items is None or any(i.startswith(("[", "{")) for i in items):
                fm.problems.append(f"line {lineno}: malformed list for '{key}'")
                continue
            value = items
        elif raw.startswith(("{", "|", ">", "&", "*", "!")):
            fm.problems.append(f"line {lineno}: unsupported YAML construct for '{key}'")
            continue
        else:
            value = _unquote(raw)
        fm.data[key] = value
    return fm
