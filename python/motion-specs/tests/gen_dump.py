"""Independent synthetic TweenTrace dump generator for the conform tests.

It shares no code with ``motion_specs`` or the TweenTrace analyzer: it reads
the ``.motion.json`` itself (its own small token resolver), has its own easing
formulas (algebraic forms that differ from the implementation's), simulates
rendered frames with optional jitter, plays the motion at a chosen time and
writes change-only rows exactly as the recorder's README describes
(``F``/``C``/``M``/``G`` rows, ``tig.tweentrace-dump/v0``).

Faults it can inject, with known ground truth:
- ``late``: seconds added to every step's start (a late start);
- ``ease_override``: (style, direction) used instead of the spec's;
- ``freeze_after``: the value stops updating after this many seconds;
- ``never``: the motion is marked but nothing moves;
- ``round_offsets``: UDim offsets rounded to whole pixels (as the engine is
  INFERRED to do);
- ``max_rows``: the recorder's row cap (overflow).
"""
from __future__ import annotations

import json
import math
import random
import zlib
from dataclasses import dataclass, field

# --------------------------------------------------------------- easing

def _bounce_out(t: float) -> float:
    if t < 1 / 2.75:
        return 7.5625 * t * t
    if t < 2 / 2.75:
        t -= 1.5 / 2.75
        return 7.5625 * t * t + 0.75
    if t < 2.5 / 2.75:
        t -= 2.25 / 2.75
        return 7.5625 * t * t + 0.9375
    t -= 2.625 / 2.75
    return 7.5625 * t * t + 0.984375


def _ease_in(style: str, t: float) -> float:
    if style == "Linear":
        return t
    if style == "Quad":
        return t * t
    if style == "Cubic":
        return t * t * t
    if style == "Quart":
        return (t * t) * (t * t)
    if style == "Quint":
        return (t * t) * (t * t) * t
    if style == "Sine":
        return 1 - math.sin((1 - t) * math.pi / 2)  # = 1 - cos(t*pi/2)
    if style == "Exponential":
        return 0.0 if t == 0 else math.pow(2, 10 * (t - 1))
    if style == "Circular":
        return 1 - math.sqrt(1 - t * t)
    if style == "Back":
        s = 1.70158
        return t * t * ((s + 1) * t - s)
    if style == "Bounce":
        return 1 - _bounce_out(1 - t)
    if style == "Elastic":
        if t in (0.0, 1.0):
            return t
        return -math.pow(2, 10 * (t - 1)) * math.sin((t - 1 - 0.075) * 2 * math.pi / 0.3)
    raise ValueError(style)


def gen_ease(alpha: float, style: str, direction: str) -> float:
    t = min(max(alpha, 0.0), 1.0)
    if t == 1.0:
        return 1.0
    if direction == "In":
        return _ease_in(style, t)
    if direction == "Out":
        return 1 - _ease_in(style, 1 - t)
    if style == "Back":  # the published InOut Back uses a larger overshoot
        s = 1.70158 * 1.525
        if t < 0.5:
            u = 2 * t
            return u * u * ((s + 1) * u - s) / 2
        u = 2 * t - 2
        return (u * u * ((s + 1) * u + s) + 2) / 2
    return _ease_in(style, 2 * t) / 2 if t < 0.5 else 1 - _ease_in(style, 2 - 2 * t) / 2


# --------------------------------------------------------------- spec reading

KINDS = {
    "Size": "udim2", "Position": "udim2", "BackgroundTransparency": "number", "TextTransparency": "number",
    "ImageTransparency": "number", "Rotation": "number", "BackgroundColor3": "color3", "AnchorPoint": "vector2",
    "CornerRadius": "udim", "Scale": "number",
}


def _deref(tokens: dict, v):
    seen = 0
    while isinstance(v, str):
        v = tokens[v]
        seen += 1
        assert seen < 10_000_000
    return v


def _val(tokens: dict, v) -> tuple[list[float], bool]:
    v = _deref(tokens, v)
    by = False
    if isinstance(v, dict) and "by" in v:
        by = True
        v = _deref(tokens, v["by"])
    if isinstance(v, dict):
        (comps,) = v.values()
        return [float(c) for c in comps], by
    return [float(v)], by


@dataclass
class GenStep:
    prop: str
    frm: list[float] | None
    to: list[float]
    by: bool
    dur: float
    delay: float
    style: str
    direction: str


def read_motion(doc: dict, name: str, children: bool = False) -> tuple[list[GenStep], float]:
    tokens = doc.get("tokens", {})
    m = doc["motions"][name]
    out = []
    for s in m["steps"]:
        if (s.get("target", "self") == "children") != children:
            continue
        frm = _val(tokens, s["from"])[0] if "from" in s else None
        to, by = _val(tokens, s["to"])
        e = _deref(tokens, s["ease"])
        out.append(GenStep(s["property"], frm, to, by, float(_deref(tokens, s["duration"])),
                           float(_deref(tokens, s.get("delay", 0))), e["style"], e["direction"]))
    stagger = float(_deref(tokens, m.get("stagger", {}).get("children", 0)))
    return out, stagger


# --------------------------------------------------------------- simulation

@dataclass
class Faults:
    late: float = 0.0
    ease_override: tuple[str, str] | None = None
    freeze_after: float | None = None
    never: bool = False
    round_offsets: bool = False
    declare_rounding: bool = True   # with round_offsets: write meta.offset_probe = {"mode": "round"}


@dataclass
class GenConfig:
    initial: dict[str, list[float]]
    t_first: float = 100.0
    play_at: float = 100.05
    fps: float = 60.0
    jitter: float = 0.0
    seed: int = 1
    tail: float = 0.3
    child_index: int = 0
    children: bool = False
    object_name: str = "Target"
    extra_objects: list[str] = field(default_factory=list)
    device_class: str = "desktop-studio"
    is_studio: bool = True
    run: str = "r1"
    max_rows: int | None = None
    plays: int = 1
    play_gap: float = 1.0
    gone_at: float | None = None


def simulate(doc: dict, motion: str, cfg: GenConfig, faults: Faults | None = None) -> dict:
    faults = faults or Faults()
    steps, stagger = read_motion(doc, motion, cfg.children)
    extra = stagger * cfg.child_index if cfg.children else 0.0
    props = list(cfg.initial.keys())
    kinds = [KINDS[p] for p in props]
    rng = random.Random(cfg.seed)

    # per property, a piecewise timeline built from the steps at play time
    def plan(state: dict[str, list[float]], t0: float) -> dict[str, list[tuple]]:
        segs: dict[str, list[tuple]] = {}
        last: dict[str, list[float]] = {}
        for s in sorted(steps, key=lambda s: s.delay):
            if s.prop in last:
                base = last[s.prop]
            elif s.frm is not None:
                base = list(s.frm)
            else:
                base = list(state[s.prop])
            target = [b + d for b, d in zip(base, s.to)] if s.by else list(s.to)
            last[s.prop] = target
            start = t0 + s.delay + extra + faults.late
            style, direction = faults.ease_override or (s.style, s.direction)
            segs.setdefault(s.prop, []).append((start, s.dur, base, target, style, direction))
        return segs

    rows: list[list] = []
    overflow = {"overflow": False, "overflow_t": None, "overflow_frame": None}

    def push(row: list) -> bool:
        if cfg.max_rows is not None and len(rows) >= cfg.max_rows:
            if not overflow["overflow"]:
                overflow.update(overflow=True, overflow_t=row[2], overflow_frame=row[1])
            return False
        rows.append(row)
        return True

    state = {p: list(v) for p, v in cfg.initial.items()}
    recorded: dict[str, list[float] | None] = {p: None for p in props}
    plays = [cfg.play_at + i * cfg.play_gap for i in range(cfg.plays)]
    total = max((s.delay + s.dur for s in steps), default=0.0) + extra + faults.late
    t_end = plays[-1] + total + cfg.tail
    t, frame = cfg.t_first, 0
    segs: dict[str, list[tuple]] = {}
    pending = list(plays)
    played_at: float | None = None
    track_ids = {cfg.object_name: 1}
    for i, n in enumerate(cfg.extra_objects):
        track_ids[n] = i + 2
    gone = False
    while t <= t_end:
        # the motion is played between frames: mark, apply 'from', plan
        while pending and pending[0] <= t:
            tp = pending.pop(0)
            if not push(["M", frame, tp, "motion:" + motion]):
                break
            for s in steps:
                if s.frm is not None and s.prop in state and not any(x.prop == s.prop and x.delay < s.delay for x in steps):
                    state[s.prop] = list(s.frm)
            segs = plan(state, tp) if not faults.never else {}
            played_at = tp
        frame += 1
        if not push(["F", frame, t, 1.0 / cfg.fps, 0.0001]):
            break
        if cfg.gone_at is not None and t >= cfg.gone_at and not gone:
            gone = True
            push(["G", frame, t, 1, "destroyed"])
        for p, sl in segs.items():
            if p not in state:
                continue
            tt = t
            if faults.freeze_after is not None and played_at is not None:
                tt = min(t, played_at + faults.freeze_after)
            for (start, dur, a, b, style, direction) in sl:
                if tt >= start:
                    w = gen_ease((tt - start) / dur, style, direction)
                    state[p] = [x + (y - x) * w for x, y in zip(a, b)]
        ok = True
        if not gone:
            for i, p in enumerate(props):
                v = list(state[p])
                if faults.round_offsets and kinds[i] in ("udim2", "udim"):
                    for ci in ((1, 3) if kinds[i] == "udim2" else (1,)):
                        v[ci] = float(math.floor(v[ci] + 0.5))
                if recorded[p] != v:
                    enc = v if kinds[i] != "number" else v[0]
                    if not push(["C", frame, t, 1, i + 1, enc]):
                        ok = False
                        break
                    recorded[p] = v
            for name, tid in track_ids.items():
                if tid != 1 and frame == 1:
                    for i, p in enumerate(props):
                        push(["C", frame, t, tid, i + 1, cfg.initial[p] if kinds[i] != "number" else cfg.initial[p][0]])
        if not ok or overflow["overflow"]:
            break
        dt = 1.0 / cfg.fps
        if cfg.jitter:
            dt *= 1.0 + rng.uniform(-cfg.jitter, cfg.jitter)
        t += dt
    tracks = [{"id": tid, "name": name, "props": props, "kinds": kinds} for name, tid in track_ids.items()]
    return {
        "schema": "tig.tweentrace-dump/v0",
        "tool": "gen_dump",
        "run": cfg.run,
        "meta": {"device_class": cfg.device_class, "is_studio": cfg.is_studio, "scenario": "motion-test", "group": "motion",
                 **({"offset_probe": {"mode": "round"}} if faults.round_offsets and faults.declare_rounding else {})},
        "clock": "os.clock",
        "started_t": cfg.t_first,
        "stopped_t": t,
        **overflow,
        "marks_rejected": 0,
        "tracks": tracks,
        "rows": rows,
        "stats": {"rows": len(rows), "max_rows": cfg.max_rows},
    }


# --------------------------------------------------------------- transport

def to_chunk_lines(dump: dict, run: str | None = None, limit: int = 900, prefix: str = "") -> list[str]:
    """TTRACE chunk lines as the README's transport section describes them."""
    run = run or dump["run"]
    text = json.dumps(dump, ensure_ascii=True, separators=(",", ":"))
    text = text.replace(" ", "\\u0020").replace("|", "\\u007c")
    raw = text.encode("utf-8")
    head_room = limit - len(f"TTRACE|{run}|99999/99999||")
    parts = [text[i:i + head_room] for i in range(0, len(text), head_room)]
    total = len(parts) + 1
    lines = [f"{prefix}TTRACE|{run}|{i}/{total}|{p}|" for i, p in enumerate(parts, 1)]
    crc = zlib.crc32(raw) & 0xFFFFFFFF
    lines.append(f"{prefix}TTRACE|{run}|{total}/{total}|END:crc32={crc:08x}:bytes={len(raw)}:chunks={total - 1}|")
    return lines
