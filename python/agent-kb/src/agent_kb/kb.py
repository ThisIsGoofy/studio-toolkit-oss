"""Loading a knowledge base folder: kb.json, safe directory walk, note parsing and link extraction."""
from __future__ import annotations

import json
import os
import posixpath
import re
import stat
import unicodedata
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote

from . import frontmatter, markdown
from ._contracts import EXIT_RESOURCE, KbError, add_warning, input_error

DEFAULT_ENTRY = "START_HERE.md"
DEFAULT_STALE_AFTER_DAYS = 90
DEFAULT_MAX_NOTE_BYTES = 4 * 1024 * 1024
DEFAULT_MAX_NOTES = 200_000
MAX_KB_JSON_BYTES = 64 * 1024

CONFIG_KEYS = {"name", "entry", "stale_after_days", "search_command"}


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def is_link_or_junction(path: str, st: os.stat_result | None = None) -> bool:
    if os.path.islink(path):
        return True
    isj = getattr(os.path, "isjunction", None)
    if isj is not None and isj(path):
        return True
    if st is None:
        try:
            st = os.lstat(path)
        except OSError:
            return False
    attrs = getattr(st, "st_file_attributes", 0)
    return bool(attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def safe_relpath(value: str) -> str | None:
    """Normalise a KB-relative POSIX path. None when it is absolute, escapes, or carries NUL/control chars."""
    if not isinstance(value, str) or not value or len(value) > 1024:
        return None
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        return None
    v = value.replace("\\", "/")
    if v.startswith("/") or re.match(r"^[A-Za-z]:", v):
        return None
    n = posixpath.normpath(v)
    if n == "." or n == ".." or n.startswith("../"):
        return None
    return nfc(n)


@dataclass
class KbConfig:
    name: str | None = None
    entry: str = DEFAULT_ENTRY
    entry_declared: bool = False
    stale_after_days: int = DEFAULT_STALE_AFTER_DAYS
    search_command: str | None = None
    present: bool = False
    # (field, message): a value that is unusable. install and doctor refuse these (exit 2); lint reports them.
    errors: list[tuple[str, str]] = field(default_factory=list)
    # Unknown keys: reported, otherwise ignored.
    notes: list[str] = field(default_factory=list)

    @property
    def problems(self) -> list[str]:
        return [m for _f, m in self.errors] + self.notes


def load_config(kb_dir: str) -> KbConfig:
    """Read kb.json. Values are never altered: a value that would need normalising is an error."""
    cfg = KbConfig()
    path = os.path.join(kb_dir, "kb.json")
    if not os.path.lexists(path):
        return cfg
    cfg.present = True
    if is_link_or_junction(path) or not os.path.isfile(path):
        cfg.errors.append(("kb.json", "kb.json is not a regular file"))
        return cfg
    if os.path.getsize(path) > MAX_KB_JSON_BYTES:
        cfg.errors.append(("kb.json", f"kb.json is larger than {MAX_KB_JSON_BYTES} bytes"))
        return cfg
    try:
        with open(path, "rb") as fh:
            raw = fh.read(MAX_KB_JSON_BYTES + 1)
        obj = json.loads(raw.decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as exc:
        cfg.errors.append(("kb.json", f"kb.json is not valid UTF-8 JSON: {type(exc).__name__}"))
        return cfg
    if not isinstance(obj, dict):
        cfg.errors.append(("kb.json", "kb.json must be a JSON object"))
        return cfg
    for k in sorted(set(obj) - CONFIG_KEYS):
        cfg.notes.append(f"kb.json: unknown key '{k}' ignored")
    name = obj.get("name")
    if name is not None:
        if isinstance(name, str) and 0 < len(name) <= 200:
            cfg.name = name
        else:
            cfg.errors.append(("name", "kb.json: 'name' must be a string of 1-200 characters"))
    if "entry" in obj and obj["entry"] is not None:
        val = obj["entry"]
        rel = safe_relpath(val) if isinstance(val, str) else None
        if rel is None:
            cfg.errors.append(("entry", "kb.json: 'entry' must be a relative path inside the knowledge base"))
        elif rel != val:
            cfg.errors.append(("entry", f"kb.json: 'entry' must be written in normal form ({rel!r}); "
                                        "it is not changed silently"))
        else:
            cfg.entry = rel
            cfg.entry_declared = True
    sad = obj.get("stale_after_days")
    if sad is not None:
        if isinstance(sad, int) and not isinstance(sad, bool) and 0 < sad <= 100_000:
            cfg.stale_after_days = sad
        else:
            cfg.errors.append(("stale_after_days", "kb.json: 'stale_after_days' must be a positive integer"))
    sc = obj.get("search_command")
    if sc is not None:
        if isinstance(sc, str) and 0 < len(sc) <= 1000:
            cfg.search_command = sc
        else:
            cfg.errors.append(("search_command", "kb.json: 'search_command' must be null or a string"))
    return cfg


@dataclass
class Note:
    rel: str  # NFC POSIX path relative to the KB root
    size: int
    text: str | None = None  # None when unreadable, too large, binary or not UTF-8
    problem: tuple[str, str] | None = None  # (code, message) when text is None
    fm: frontmatter.FrontMatter | None = None
    links: list[tuple[str, int]] = field(default_factory=list)  # (raw target, line number)


@dataclass
class Kb:
    root: str
    config: KbConfig
    notes: dict[str, Note]
    warnings: list[dict[str, Any]]
    case_collisions: list[list[str]]

    def resolve(self, rel: str) -> tuple[str | None, bool]:
        """(note key, exact) for a KB-relative path. A case-insensitive unique match gives exact=False."""
        if rel in self.notes:
            return rel, True
        hits = self._folded.get(rel.casefold(), [])
        if len(hits) == 1:
            return hits[0], False
        return None, False

    def __post_init__(self) -> None:
        folded: dict[str, list[str]] = {}
        for k in self.notes:
            folded.setdefault(k.casefold(), []).append(k)
        self._folded = folded
        self.case_collisions = sorted(sorted(v) for v in folded.values() if len(v) > 1)


def check_kb_dir(kb_dir: str) -> None:
    if not os.path.lexists(kb_dir):
        raise input_error("INPUT_NOT_FOUND", f"knowledge base folder not found: {kb_dir}")
    if not os.path.isdir(kb_dir):
        raise input_error("INPUT_NOT_A_FILE", f"not a folder: {kb_dir}")
    try:
        os.listdir(kb_dir)
    except OSError as exc:
        raise input_error("INPUT_UNREADABLE", f"cannot read folder: {kb_dir}: {exc.strerror or exc}")


def _walk(root: str, warnings: list[dict[str, Any]], max_notes: int) -> list[tuple[str, os.DirEntry]]:
    """Iterative walk that never follows symlinks or junctions and never revisits a directory."""
    out: list[tuple[str, os.DirEntry]] = []
    seen: set[tuple[int, int]] = set()
    try:
        st = os.stat(root)
        seen.add((st.st_dev, st.st_ino))
    except OSError:
        pass
    stack: list[tuple[str, str]] = [(root, "")]
    while stack:
        abs_dir, rel_dir = stack.pop()
        try:
            entries = sorted(os.scandir(abs_dir), key=lambda e: e.name)
        except OSError as exc:
            add_warning(warnings, "DIR_UNREADABLE", f"cannot read folder {rel_dir or '.'}: {exc.strerror or exc}")
            continue
        for e in entries:
            rel = f"{rel_dir}/{e.name}" if rel_dir else e.name
            try:
                if e.is_symlink() or is_link_or_junction(e.path):
                    add_warning(warnings, "LINK_SKIPPED", "symlinks and junctions inside the knowledge base are not followed")
                    continue
                if e.is_dir(follow_symlinks=False):
                    if e.name.startswith("."):
                        continue
                    dst = e.stat(follow_symlinks=False)
                    key = (dst.st_dev, dst.st_ino)
                    if dst.st_ino and key in seen:
                        add_warning(warnings, "DIR_LOOP", "a folder was reached twice and skipped")
                        continue
                    seen.add(key)
                    stack.append((e.path, rel))
                elif e.is_file(follow_symlinks=False) and e.name.lower().endswith(".md"):
                    out.append((rel, e))
                    if len(out) > max_notes:
                        raise KbError(EXIT_RESOURCE, "RESOURCE_LIMIT",
                                      f"more than {max_notes} notes (raise --max-notes)",
                                      {"limit": max_notes})
            except OSError as exc:
                add_warning(warnings, "ENTRY_UNREADABLE", f"cannot inspect {rel}: {exc.strerror or exc}")
    return out


SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")  # anchored, one quantifier: linear

extract_links = markdown.extract_links


def link_to_relpath(note_rel: str, raw: str) -> tuple[str, str | None]:
    """Classify a raw link target. Returns (kind, kb_relative_path) with kind in
    {'skip', 'md', 'outside'}: only relative links to .md files are checked."""
    t = raw.strip()
    if t.startswith("<") and t.endswith(">"):
        t = t[1:-1].strip()
    t = t.split("#", 1)[0].split("?", 1)[0]
    if not t or SCHEME_RE.match(t) or t.startswith("/") or t.startswith("\\"):
        return "skip", None
    t = unquote(t)
    if "\x00" in t or not t.lower().endswith(".md"):
        return "skip", None
    base = posixpath.dirname(note_rel)
    joined = posixpath.normpath(posixpath.join(base, t.replace("\\", "/")))
    if joined == ".." or joined.startswith("../"):
        return "outside", joined
    return "md", nfc(joined)


def body_start_line(text: str, body: str) -> int:
    return text.count("\n", 0, len(text) - len(body)) + 1


def load(kb_dir: str, *, max_note_bytes: int = DEFAULT_MAX_NOTE_BYTES,
         max_notes: int = DEFAULT_MAX_NOTES) -> Kb:
    check_kb_dir(kb_dir)
    warnings: list[dict[str, Any]] = []
    config = load_config(kb_dir)
    notes: dict[str, Note] = {}
    for rel, entry in _walk(kb_dir, warnings, max_notes):
        key = nfc(rel)
        try:
            size = entry.stat(follow_symlinks=False).st_size
        except OSError:
            size = -1
        note = Note(rel=key, size=size)
        if key in notes:
            add_warning(warnings, "DUPLICATE_PATH", "two files normalise to the same Unicode path; the second is ignored")
            continue
        notes[key] = note
        if size > max_note_bytes:
            note.problem = ("NOTE_TOO_LARGE", f"{size} bytes is over the {max_note_bytes}-byte limit; not parsed")
            continue
        try:
            with open(entry.path, "rb") as fh:
                # Ask for the known size + 1 (not the cap): a large read request makes Python allocate
                # the whole buffer up front, which made small notes slow to read.
                want = (min(size, max_note_bytes) if size >= 0 else max_note_bytes) + 1
                raw = fh.read(want)
                if len(raw) == want and len(raw) <= max_note_bytes:  # the file grew since stat
                    raw += fh.read(max_note_bytes + 1 - len(raw))
        except OSError as exc:
            note.problem = ("NOTE_UNREADABLE", f"cannot read: {exc.strerror or exc}")
            continue
        if len(raw) > max_note_bytes:
            note.problem = ("NOTE_TOO_LARGE", f"over the {max_note_bytes}-byte limit; not parsed")
            continue
        if b"\x00" in raw:
            note.problem = ("NOTE_BINARY", "contains NUL bytes; treated as binary and not parsed")
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            note.problem = ("NOTE_NOT_UTF8", f"not valid UTF-8 at byte {exc.start}; not parsed")
            continue
        note.text = text
        note.fm = frontmatter.parse(text)
        note.links = extract_links(note.fm.body, body_start_line(text.lstrip("﻿"), note.fm.body))
    return Kb(root=kb_dir, config=config, notes=notes, warnings=warnings, case_collisions=[])
