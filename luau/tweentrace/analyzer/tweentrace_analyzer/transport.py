"""Reassembles TTRACE chunk lines from a saved Output text or a Studio log file.

Line format (written by TweenTrace.encode, see luau/tweentrace/README.md):

    data:    TTRACE|<run>|<seq>/<total>|<payload>|        seq = 1 .. total-1
    trailer: TTRACE|<run>|<total>/<total>|END:crc32=<hex>:bytes=<n>:chunks=<total-1>|

Anything before ``TTRACE|`` and after the closing ``|`` (timestamps, Studio
context suffixes) is ignored. Missing, duplicate, inconsistent or corrupted
chunks raise :class:`TransportError`; there is never a partial silent parse.

Limits (security fix F4): a chunk's <seq> and <total> are at most MAX_NUMBER_DIGITS
digits and <total> is at most MAX_TOTAL_CHUNKS (1,000,000 chunks; the kit's chunks
are about 900 bytes, so ~900 MB of log for one run, far above any real run).
Larger values are refused as TOTAL_TOO_LARGE before anything is allocated, and
missing chunks are counted, never listed in full.
"""
from __future__ import annotations

import json
import re
import zlib
from pathlib import Path
from typing import Iterable

# Explicit ASCII classes, matching Luau's patterns (%d, %s are ASCII there):
# Python's \d and \s would also accept Unicode digits and spaces.
CHUNK_RE = re.compile(r"TTRACE\|([A-Za-z0-9_-]{1,64})\|([0-9]+)/([0-9]+)\|([^|\t\n\v\f\r ]*)\|")
MAX_TOTAL_CHUNKS = 1_000_000
MAX_NUMBER_DIGITS = 9
TRAILER_RE = re.compile(r"^END:crc32=([0-9a-fA-F]{1,8}):bytes=([0-9]+):chunks=([0-9]+)$")


def split_lines(text: str) -> list[str]:
    """Splits only on \\n (and \\r\\n), never on Unicode line separators
    (str.splitlines would split on U+0085, U+2028, U+2029 and others)."""
    return [line[:-1] if line.endswith("\r") else line for line in text.split("\n")]


class TransportError(Exception):
    """A dump could not be reassembled. ``reason`` is a stable short code."""

    def __init__(self, reason: str, message: str, run: str | None = None):
        super().__init__(message)
        self.reason = reason
        self.run = run


def read_text(path: Path) -> str:
    """Reads a log/Output file. UTF-8 (with or without BOM) and UTF-16 with BOM."""
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    return data.decode("utf-8-sig")


def decode_lines(lines: Iterable[str]) -> dict[str, str]:
    """Returns {run_id: json_text} for every complete, verified run."""
    runs: dict[str, dict] = {}
    for lineno, line in enumerate(lines, 1):
        for m in CHUNK_RE.finditer(line):
            run, payload = m.group(1), m.group(4)
            if len(m.group(2)) > MAX_NUMBER_DIGITS or len(m.group(3)) > MAX_NUMBER_DIGITS:
                raise TransportError("TOTAL_TOO_LARGE", f"run {run}: chunk number with more than {MAX_NUMBER_DIGITS} digits on line {lineno}", run)
            seq, total = int(m.group(2)), int(m.group(3))
            if total > MAX_TOTAL_CHUNKS:
                raise TransportError("TOTAL_TOO_LARGE", f"run {run}: chunk total {total} on line {lineno} is above the limit {MAX_TOTAL_CHUNKS}", run)
            r = runs.setdefault(run, {"total": total, "parts": {}})
            if r["total"] != total:
                raise TransportError("INCONSISTENT_TOTAL", f"run {run}: chunk total {total} on line {lineno} disagrees with {r['total']}", run)
            if not 1 <= seq <= total:
                raise TransportError("SEQ_OUT_OF_RANGE", f"run {run}: sequence {seq} out of range 1..{total} (line {lineno})", run)
            if seq in r["parts"]:
                raise TransportError("DUPLICATE_CHUNK", f"run {run}: duplicate chunk {seq} (line {lineno})", run)
            r["parts"][seq] = payload
    out: dict[str, str] = {}
    for run, r in runs.items():
        total = r["total"]
        n_missing = total - len(r["parts"])  # every stored seq is in 1..total and unique
        if n_missing:
            first = []
            for i in range(1, total + 1):
                if i not in r["parts"]:
                    first.append(i)
                    if len(first) == 10:
                        break
            raise TransportError("MISSING_CHUNKS", f"run {run}: {n_missing} missing chunk(s) of {total}, first {first}", run)
        if total < 2:
            raise TransportError("BAD_TRAILER", f"run {run}: no data chunks", run)
        tm = TRAILER_RE.match(r["parts"][total])
        if not tm:
            raise TransportError("BAD_TRAILER", f"run {run}: last chunk is not a valid END trailer", run)
        text = "".join(r["parts"][i] for i in range(1, total))
        raw = text.encode("utf-8")
        if int(tm.group(3)) != total - 1 or int(tm.group(2)) != len(raw):
            raise TransportError("SIZE_MISMATCH", f"run {run}: size or chunk count does not match the trailer", run)
        if (zlib.crc32(raw) & 0xFFFFFFFF) != int(tm.group(1), 16):
            raise TransportError("CHECKSUM_MISMATCH", f"run {run}: CRC32 mismatch (corrupted chunk)", run)
        out[run] = text
    return out


def parse_dump(run: str, text: str) -> dict:
    try:
        dump = json.loads(text)
    except json.JSONDecodeError as exc:
        raise TransportError("BAD_JSON", f"run {run}: JSON does not parse: {exc}", run) from exc
    if not isinstance(dump, dict) or dump.get("schema") != "tig.tweentrace-dump/v0":
        raise TransportError("BAD_SCHEMA", f"run {run}: not a tig.tweentrace-dump/v0 object", run)
    return dump


def read_runs(path: str | Path) -> dict[str, dict]:
    """Reads a file and returns {run_id: dump} (verified and parsed)."""
    text = read_text(Path(path))
    return {run: parse_dump(run, t) for run, t in decode_lines(split_lines(text)).items()}
