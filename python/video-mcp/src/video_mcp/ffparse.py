"""Tolerant, linear-time parsing of ffmpeg filter log lines.

Lines look like `[Parsed_blackdetect_1 @ 000001] black_start:1 black_end:2 black_duration:1`, possibly
with **any number** of `[ctx @ addr]` (or `[ctx]`) prefixes. No regular expressions are used: the
parser is plain string scanning, so hostile log text cannot cause super-linear backtracking.

Times are taken from the integer `pts` of showinfo / metadata lines multiplied by the time base that
showinfo reports (`config in time_base: N/D`); the filters' own printed times (6 significant
digits) are snapped to those frames.

Trust (security review sec-a): ffmpeg's stderr also carries text from the INPUT (the container's metadata
dump; keys may hold newlines, so a forged line can start at column 0 with any `[ctx @ addr]`). A FilterLog
built with `instances` (what `filters.run_pass` always does) therefore accepts a measurement line only when
it starts at column 0 with exactly one context `[<instance> @ <hex address>]` naming a filter instance this
tool put in the graph (instance names carry a random per-run tag, so input text cannot predict them). A line that looks like detector output but lacks that exact
context is counted as unparsed (so the result is `partial`), never used. `FilterLog()` without `instances`
keeps the old tolerant matching and is for parsing unit tests only.
"""
from __future__ import annotations

import math
from array import array
from typing import Mapping
from fractions import Fraction

MAX_PREFIXES = 16
MAX_UNPARSED_KEPT = 20

FILTER_NAMES = ("showinfo", "blackdetect", "freezedetect", "silencedetect", "metadata")
ERROR_MARKERS = ("error", "invalid data", "corrupt", "concealing", "missing picture", "truncat")
# Text that only detector / showinfo / metadata-printer output should contain. A line holding any of these
# without the exact context of one of our filter instances is counted as unparsed (strict mode).
RELEVANT_MARKERS = ("black_start", "black_end", "black_duration", "freeze_", "silence_", "lavfi.", "pts_time",
                    "time_base", "scene_score")
_HEX = frozenset("0123456789abcdefABCDEF")


def _is_address(a: str) -> bool:
    a = a[2:] if a[:2] in ("0x", "0X") else a
    return 0 < len(a) <= 32 and all(c in _HEX for c in a)


def strip_prefixes(line: str) -> tuple[list[str], str]:
    """Split `[a @ x] [b @ y] payload` into (['a @ x', 'b @ y'], 'payload'). Linear time."""
    ctx: list[str] = []
    s = line.lstrip(" ")
    while s.startswith("[") and len(ctx) < MAX_PREFIXES:
        j = s.find("]")
        if j < 0:
            break
        inner = s[1:j]
        if "[" in inner:  # not a context prefix
            break
        ctx.append(inner)
        s = s[j + 1:].lstrip(" ")
    return ctx, s


def ctx_names(ctx: list[str]) -> list[str]:
    """Filter instance names from contexts: 'Parsed_showinfo_1 @ 0x..' -> 'parsed_showinfo_1'."""
    return [c.split(" @ ", 1)[0].strip().lower() for c in ctx]


def kv_pairs(payload: str) -> dict[str, str]:
    """Parse `a:1 b: 2 | c:3` into {'a': '1', 'b': '2', 'c': '3'}. Keys keep only the part after the last '.'."""
    toks = payload.replace("|", " ").split()
    out: dict[str, str] = {}
    i = 0
    n = len(toks)
    while i < n:
        tok = toks[i]
        if tok.endswith(":") and len(tok) > 1:
            if i + 1 < n and not toks[i + 1].endswith(":"):
                out[tok[:-1].rsplit(".", 1)[-1]] = toks[i + 1].rstrip(",")
                i += 2
                continue
            i += 1
            continue
        k, sep, v = tok.partition(":")
        if sep and k and v:
            out[k.rsplit(".", 1)[-1]] = v.rstrip(",")
        i += 1
    return out


def to_float(s: str | None) -> float | None:
    if s is None:
        return None
    try:
        v = float(s)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def to_int(s: str | None) -> int | None:
    if s is None:
        return None
    try:
        return int(s)
    except ValueError:
        return None


class FilterLog:
    """Accumulates everything of interest from one ffmpeg run's stderr."""

    def __init__(self, instances: Mapping[str, str] | None = None) -> None:
        # instances: filter kind ('showinfo', 'blackdetect', ...) -> the instance name given in the graph.
        self.instances = dict(instances) if instances is not None else None
        self._kind_of = {v: k for k, v in self.instances.items()} if self.instances is not None else {}
        self.time_base: Fraction | None = None
        self.pts = array("q")           # kept (monotonic) frame PTS in time_base units
        self.durations = array("q")     # per kept frame, -1 when unknown
        self.discontinuities: list[dict] = []
        self.nopts_frames = 0
        self.black_raw: list[dict] = []
        self.freeze_raw: list[dict] = []
        self._freeze_open: dict | None = None
        self.silence_raw: list[dict] = []
        self._silence_open: dict | None = None
        self.scene_raw: list[dict] = []
        self.black_end_pts: list[int] = []   # frames the metadata printer marked with lavfi.black_end
        self.sizes: list[str] = []           # distinct decoded frame sizes, in order (capped)
        self._scene_pending: dict | None = None
        self.parsed_lines = 0
        self.unparsed: list[str] = []
        self.unparsed_count = 0
        self.error_lines = 0
        self.error_examples: list[str] = []
        self.no_stream = False

    # ------------------------------------------------------------------ helpers
    def _miss(self, line: str) -> None:
        self.unparsed_count += 1
        if len(self.unparsed) < MAX_UNPARSED_KEPT:
            self.unparsed.append(line[:500])

    def t_of(self, pts: int) -> float:
        tb = self.time_base
        if tb is None:
            raise ValueError("time base unknown")
        return float(Fraction(pts) * tb)

    # ------------------------------------------------------------------ feed
    def _strict_kind(self, line: str) -> tuple[str | None, str]:
        """(filter kind, payload) when the line carries the exact context of one of our instances, else
        (None, payload)."""
        if not line.startswith("["):
            return None, line
        ctx, payload = strip_prefixes(line)
        if len(ctx) != 1:
            return None, payload
        inst, sep, addr = ctx[0].partition(" @ ")
        kind = self._kind_of.get(inst)
        if kind is None or not sep or not _is_address(addr):
            return None, payload
        # The address is not pinned: ffmpeg re-creates the graph (new addresses) when the frame size changes.
        return kind, payload

    def _feed_strict(self, line: str) -> None:
        kind, payload = self._strict_kind(line)
        low = line.lower()
        if kind is None:
            if "matches no streams" in low or "does not contain any stream" in low:
                self.no_stream = True
                return
            if any(m in low for m in RELEVANT_MARKERS) or payload.startswith(("n:", "frame:")):
                self._miss(line)  # looks like measurement output, but not from a filter we built
                return
            ctx, _ = strip_prefixes(line) if line.startswith("[") else ([], line)
            if ctx and any(m in low for m in ERROR_MARKERS):
                self.error_lines += 1
                if len(self.error_examples) < 5:
                    self.error_examples.append(line[:300])
            return
        if kind == "showinfo":
            if payload.startswith("config in time_base:"):
                self._time_base(payload, line)
            elif payload.startswith("n:"):
                self._frame(payload, line)
            return  # config out, colour and side-data lines: not timing relevant
        if kind == "metadata":
            self._metadata(payload, line)
            return
        if kind == "blackdetect":
            if "black_start" in payload:
                self._black(payload, line)
            return
        if kind == "freezedetect":
            if "freeze_" in payload:
                self._freeze(payload, line)
            return
        if kind == "silencedetect":
            if "silence_" in payload:
                self._silence(payload, line)
            return

    def feed(self, line: str) -> None:
        if not line.strip():
            return
        if self.instances is not None:
            self._feed_strict(line)
            return
        ctx, payload = strip_prefixes(line)
        names = ctx_names(ctx)
        joined = " ".join(names)
        low = payload.lower()

        if "matches no streams" in low or "does not contain any stream" in low:
            self.no_stream = True
            return

        is_showinfo = "showinfo" in joined
        is_metadata = "metadata" in joined
        # ---- showinfo
        if payload.startswith("config in time_base:") and (is_showinfo or not names):
            self._time_base(payload, line)
            return
        if payload.startswith("config out"):
            return
        if payload.startswith("n:") and (is_showinfo or "pts_time:" in payload):
            self._frame(payload, line)
            return
        if is_showinfo:
            return  # colour/side-data lines: not timing relevant
        # ---- metadata (scene score)
        if payload.startswith("frame:") and (is_metadata or "pts_time:" in payload):
            self._metadata(payload, line)
            return
        if payload.startswith(("lavfi.scene_score=", "lavfi.black_end=")):
            self._metadata(payload, line)
            return
        if is_metadata:
            return
        # ---- blackdetect
        if "black_start" in payload or "blackdetect" in joined:
            self._black(payload, line)
            return
        # ---- freezedetect
        if "freeze_" in payload or "freezedetect" in joined:
            self._freeze(payload, line)
            return
        # ---- silencedetect
        if "silence_" in payload or "silencedetect" in joined:
            self._silence(payload, line)
            return
        # ---- decoder / demuxer errors (counted, never fatal on their own)
        if names and any(m in low for m in ERROR_MARKERS):
            self.error_lines += 1
            if len(self.error_examples) < 5:
                self.error_examples.append(line[:300])

    # ------------------------------------------------------------------ per-filter handlers
    def _time_base(self, payload: str, line: str) -> None:
        tb = payload[len("config in time_base:"):].strip().split(",", 1)[0].strip()
        num, sep, den = tb.partition("/")
        if sep and to_int(num) and to_int(den) and int(den) != 0:
            self.time_base = Fraction(int(num), int(den))
            self.parsed_lines += 1
        else:
            self._miss(line)

    def _frame(self, payload: str, line: str) -> None:
        kv = kv_pairs(payload)
        pts_s = kv.get("pts")
        if pts_s == "NOPTS":
            self.nopts_frames += 1
            self.parsed_lines += 1
            return
        pts = to_int(pts_s)
        n = to_int(kv.get("n"))
        if pts is None or n is None:
            self._miss(line)
            return
        dur = to_int(kv.get("duration"))
        size = kv.get("s")
        if size and (not self.sizes or self.sizes[-1] != size) and len(self.sizes) < 16:
            self.sizes.append(size)
        self.parsed_lines += 1
        if len(self.pts) and pts <= self.pts[-1]:
            self.discontinuities.append({"n": n, "pts": pts, "prev_pts": self.pts[-1]})
            return
        self.pts.append(pts)
        self.durations.append(dur if dur is not None and dur >= 0 else -1)

    def _metadata(self, payload: str, line: str) -> None:
        if payload.startswith("frame:"):
            kv = kv_pairs(payload)
            pts = to_int(kv.get("pts"))
            if pts is None:
                self._miss(line)
                self._scene_pending = None
                return
            self.parsed_lines += 1
            self._scene_pending = {"pts": pts, "pts_time": to_float(kv.get("pts_time"))}
            return
        if payload.startswith("lavfi.scene_score="):
            score = to_float(payload.split("=", 1)[1].strip())
            if score is None or self._scene_pending is None:
                self._miss(line)
                return
            self.parsed_lines += 1
            self.scene_raw.append({**self._scene_pending, "score": score})
            self._scene_pending = None
            return
        if payload.startswith("lavfi.black_end="):
            if self._scene_pending is None:
                self._miss(line)
                return
            self.parsed_lines += 1
            self.black_end_pts.append(self._scene_pending["pts"])
            self._scene_pending = None

    def _black(self, payload: str, line: str) -> None:
        kv = kv_pairs(payload)
        s, e, d = to_float(kv.get("black_start")), to_float(kv.get("black_end")), to_float(kv.get("black_duration"))
        if s is None or e is None:
            self._miss(line)
            return
        self.parsed_lines += 1
        self.black_raw.append({"start": s, "end": e, "duration": d})

    def _freeze(self, payload: str, line: str) -> None:
        kv = kv_pairs(payload)
        matched = False
        if "freeze_start" in kv:
            v = to_float(kv["freeze_start"])
            if v is not None:
                matched = True
                if self._freeze_open is not None:  # a start without an end: keep it open-ended
                    self.freeze_raw.append(self._freeze_open)
                self._freeze_open = {"start": v, "end": None, "duration": None}
        if "freeze_duration" in kv:
            v = to_float(kv["freeze_duration"])
            if v is not None and self._freeze_open is not None:
                matched = True
                self._freeze_open["duration"] = v
        if "freeze_end" in kv:
            v = to_float(kv["freeze_end"])
            if v is not None and self._freeze_open is not None:
                matched = True
                self._freeze_open["end"] = v
                self.freeze_raw.append(self._freeze_open)
                self._freeze_open = None
        if matched:
            self.parsed_lines += 1
        else:
            self._miss(line)

    def _silence(self, payload: str, line: str) -> None:
        kv = kv_pairs(payload)
        matched = False
        if "silence_start" in kv:
            v = to_float(kv["silence_start"])
            if v is not None:
                matched = True
                if self._silence_open is not None:
                    self.silence_raw.append(self._silence_open)
                self._silence_open = {"start": v, "end": None, "duration": None}
        if "silence_end" in kv:
            v = to_float(kv["silence_end"])
            d = to_float(kv.get("silence_duration"))
            if v is not None:
                matched = True
                if self._silence_open is None:  # an end with no start: starts at the beginning
                    self._silence_open = {"start": None, "end": None, "duration": None}
                self._silence_open["end"] = v
                self._silence_open["duration"] = d
                self.silence_raw.append(self._silence_open)
                self._silence_open = None
        if matched:
            self.parsed_lines += 1
        else:
            self._miss(line)

    def finish(self) -> None:
        if self._freeze_open is not None:
            self.freeze_raw.append(self._freeze_open)
            self._freeze_open = None
        if self._silence_open is not None:
            self.silence_raw.append(self._silence_open)
            self._silence_open = None
