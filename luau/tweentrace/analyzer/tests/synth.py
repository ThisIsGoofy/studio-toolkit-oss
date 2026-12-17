"""Independent synthetic dump generator for analyzer tests.

Written separately from the analyzer: its own easing formulas (every curve
built from an "In" curve: Out(t) = 1 - In(1 - t), InOut by mirroring), its own
frame simulation, its own JSON-to-chunk encoder. It knows the ground truth
it injected and computes it with a plain loop.
"""
from __future__ import annotations

import json
import math
import zlib
from dataclasses import dataclass, field

import numpy as np

# ---------------------------------------------------------------- easing

def _in_curve(style: str, t: float) -> float:
    if style == "Linear":
        return t
    if style == "Quad":
        return t * t
    if style == "Cubic":
        return t * t * t
    if style == "Sine":
        return 1.0 - math.cos(t * math.pi / 2.0)
    if style == "Back":
        s = 1.70158
        return t * t * ((s + 1.0) * t - s)
    if style == "Elastic":
        if t <= 0.0 or t >= 1.0:
            return min(max(t, 0.0), 1.0)
        p = 0.3
        return -(2.0 ** (10.0 * (t - 1.0))) * math.sin(((t - 1.0) - p / 4.0) * (2.0 * math.pi) / p)
    if style == "Bounce":
        return 1.0 - _bounce(1.0 - t)
    raise ValueError(style)


def _bounce(t: float) -> float:
    # standard four-parabola bounce: k = 121/16, breakpoints at 4/11, 8/11, 10/11
    k = 121.0 / 16.0
    if t < 4.0 / 11.0:
        return k * t * t
    if t < 8.0 / 11.0:
        return k * (t - 6.0 / 11.0) ** 2 + 3.0 / 4.0
    if t < 10.0 / 11.0:
        return k * (t - 9.0 / 11.0) ** 2 + 15.0 / 16.0
    return k * (t - 21.0 / 22.0) ** 2 + 63.0 / 64.0


def synth_tween_probe(rule=lambda x: math.floor(x + 0.5), frozen=False, mode=None) -> dict:
    """A v2 tween rounding probe (RunnerCore.TWEEN_PROBE) on the frame_step
    model: 60 fps, Play() 4 ms after a render step, Linear 1 s from 0 to +3
    and -3, the value of frame k = rule(target * (S_(k-1) - S_p))."""
    from tweentrace_analyzer.analyze import classify_tween_probe
    dt, anchor = 1 / 60, 100.0 + 5 / 60
    readings, prev = [], None
    for k in range(6, 76):
        t = 100.0 + k * dt
        e = (prev if prev is not None else anchor) - anchor
        readings.append([e] + [0.0 if frozen else float(rule(tg * min(max(e, 0.0), 1.0))) for tg in (3, -3)])
        prev = t
    probe = {"version": 2, "targets": [3, -3], "duration": 1.0, "readings": readings}
    probe["mode"] = mode if mode is not None else classify_tween_probe(probe)["mode"]
    return probe


def synth_ease(alpha: float, style: str, direction: str) -> float:
    t = min(max(alpha, 0.0), 1.0)
    if direction == "In":
        return _in_curve(style, t)
    if direction == "Out":
        return 1.0 - _in_curve(style, 1.0 - t)
    if t < 0.5:
        return _in_curve(style, 2.0 * t) / 2.0
    return 1.0 - _in_curve(style, 2.0 - 2.0 * t) / 2.0


# ---------------------------------------------------------------- simulation

@dataclass
class Seg:
    id: str = "t1"
    obj: str = "Box"
    prop: str = "Position"
    frm: tuple = (0.0, 100.0, 0.0, 200.0)
    to: tuple = (0.0, 500.0, 0.0, 200.0)
    duration: float = 0.5
    style: str = "Linear"
    direction: str = "In"
    delay: float = 0.0
    play_frame: int = 10
    # injected engine behaviour
    start_shift: float = 0.0     # engine starts this much later than play+delay
    duration_scale: float = 1.0  # engine runs this much longer
    value_noise: float = 0.0     # added to every recorded offset component
    freeze: tuple = ()           # (first, last) frame numbers where the engine holds its value
    expect: bool = True


@dataclass
class Spec:
    run: str = "run-001"
    scenario: str = "durations.linear_0.50"
    group: str = "durations"
    device_class: str = "desktop-studio"
    session: str = "s1"
    frames: int = 90
    base_dt: float = 1.0 / 60.0
    jitter: float = 0.001
    seed: int = 7
    drop: dict = field(default_factory=dict)  # frame index -> extra seconds
    segs: list = field(default_factory=lambda: [Seg()])
    max_rows: int = 200000
    emit_expected: bool = True
    int_offsets: bool = False    # engine stores UDim offsets as integers (round half up)
    checks: dict | None = None
    extra_tracks: list = field(default_factory=list)


def _lerp(a, b, w):
    return [x + (y - x) * w for x, y in zip(a, b)]


def make_dump(spec: Spec) -> tuple[dict, dict]:
    """Returns (dump, truth). truth holds the injected and the exact expected errors."""
    rng = np.random.default_rng(spec.seed)
    dts = spec.base_dt + rng.uniform(-spec.jitter, spec.jitter, spec.frames)
    for k, extra in spec.drop.items():
        dts[k] += extra
    times = 50.0 + np.cumsum(dts)
    # one track per object, props in order of first appearance
    objs: dict[str, list[str]] = {}
    for s in spec.segs:
        objs.setdefault(s.obj, [])
        if s.prop not in objs[s.obj]:
            objs[s.obj].append(s.prop)
    for name, props in spec.extra_tracks:
        objs.setdefault(name, []).extend(p for p in props if p not in objs.get(name, []))
    track_ids = {name: i + 1 for i, name in enumerate(objs)}
    plays = {s.id: float(times[s.play_frame] + 0.004) for s in spec.segs}

    def engine_value(obj, prop, t):
        cur = None
        for s in spec.segs:
            if s.obj == obj and s.prop == prop and plays[s.id] <= t:
                cur = s
        base = [s for s in spec.segs if s.obj == obj and s.prop == prop][0]
        if cur is None:
            return list(base.frm)
        st = plays[cur.id] + cur.delay + cur.start_shift
        a = (t - st) / (cur.duration * cur.duration_scale)
        v = _lerp(cur.frm, cur.to, synth_ease(a, cur.style, cur.direction))
        if cur.value_noise and t > st:
            v = [x + (cur.value_noise if i % 2 == 1 else 0.0) for i, x in enumerate(v)]
        if spec.int_offsets and len(v) == 4:
            v = [v[0], float(math.floor(v[1] + 0.5)), v[2], float(math.floor(v[3] + 0.5))]
        return v

    rows, last, overflow = [], {}, None

    def push(row, f, t):
        nonlocal overflow
        if len(rows) >= spec.max_rows:
            overflow = (t, f)
            return False
        rows.append(row)
        return True

    for f in range(spec.frames):
        t = float(times[f])
        if overflow:
            break
        if not push(["F", f + 1, t, float(dts[f]), 2e-5], f + 1, t):
            break
        for name, props in objs.items():
            for pi, prop in enumerate(props, 1):
                frozen = any(s.obj == name and s.prop == prop and s.freeze and s.freeze[0] <= f + 1 <= s.freeze[1] for s in spec.segs)
                if frozen and (name, prop) in last:
                    v = last[(name, prop)]
                elif any(s.obj == name and s.prop == prop for s in spec.segs):
                    v = engine_value(name, prop, t)
                else:
                    v = [0.0, 0.0]
                key = (name, prop)
                if last.get(key) != v:
                    if not push(["C", f + 1, t, track_ids[name], pi, v], f + 1, t):
                        break
                    last[key] = v
            if overflow:
                break
        for s in spec.segs:
            if s.play_frame == f and not overflow:
                push(["M", f + 1, plays[s.id], "play:" + s.id], f + 1, t)

    # engine-expected easing for EVERY rendered frame of each tween's window,
    # as the runner emits it (play time based, the generator's own easing)
    expected_frames = []
    frames_rec = [r for r in rows if r[0] == "F"]
    if spec.emit_expected:
        for s in spec.segs:
            if not s.expect:
                continue
            later = [plays[o.id] for o in spec.segs if o.obj == s.obj and o.prop == s.prop and plays[o.id] > plays[s.id]]
            end_win = min(later) if later else math.inf
            for r in frames_rec:
                if overflow and r[1] >= overflow[1]:
                    continue
                if plays[s.id] < r[2] <= end_win:
                    alpha = min(max((r[2] - plays[s.id] - s.delay) / s.duration, 0.0), 1.0)
                    expected_frames.append([s.id, r[1], r[2], alpha, synth_ease(alpha, s.style, s.direction)])

    tweens = []
    for s in spec.segs:
        later = [plays[o.id] for o in spec.segs if o.obj == s.obj and o.prop == s.prop and plays[o.id] > plays[s.id]]
        tweens.append({
            "id": s.id, "object": s.obj, "property": s.prop, "play_t": plays[s.id], "from": list(s.frm), "to": list(s.to),
            "duration": s.duration, "style": s.style, "direction": s.direction, "delay": s.delay,
            "repeat_count": 0, "reverses": False, "expect": s.expect,
            **({"superseded_t": min(later)} if later else {}),
        })
    tracks = [{"id": track_ids[n], "name": n, "props": props, "kinds": ["udim2" if p in ("Position", "Size") else "vector2" for p in props]} for n, props in objs.items()]
    meta = {"scenario": spec.scenario, "group": spec.group, "device_class": spec.device_class, "session": spec.session, "label": "synthetic", "is_studio": True, "touch_enabled": False}
    if spec.checks:
        meta["checks"] = spec.checks
    if spec.int_offsets:
        meta["offset_probe"] = {"mode": "round", "pairs": [[x, float(math.floor(x + 0.5))] for x in (0.3, 0.5, 0.7, -0.5, -1.5)]}
        meta["tween_offset_probe"] = synth_tween_probe()
    dump = {
        "schema": "tig.tweentrace-dump/v0", "tool": "tweentrace", "tool_version": "0.0.0", "run": spec.run, "meta": meta,
        "clock": "os.clock", "step_event": "synthetic", "overflow": overflow is not None,
        "overflow_t": overflow[0] if overflow else None, "overflow_frame": overflow[1] if overflow else None,
        "marks_rejected": 0, "tracks": tracks, "rows": rows, "tweens": tweens, "expected_frames": expected_frames,
        "stats": {"rows": len(rows), "max_rows": spec.max_rows, "overflow": overflow is not None},
    }

    # ground truth by a plain loop over the frames the generator produced
    truth = {}
    for s in spec.segs:
        tid = track_ids[s.obj]
        pi = objs[s.obj].index(s.prop) + 1
        later = [plays[o.id] for o in spec.segs if o.obj == s.obj and o.prop == s.prop and plays[o.id] > plays[s.id]]
        end_win = min(later) if later else math.inf
        ch = [r[2] for r in rows if r[0] == "C" and r[3] == tid and r[4] == pi and plays[s.id] < r[2] <= end_win]
        st = plays[s.id] + s.delay
        # first/last frame at which the integer (round half up) expected value
        # steps, computed with a plain loop over the frames
        def q(v):
            return [v[0], math.floor(v[1] + 0.5), v[2], math.floor(v[3] + 0.5)] if spec.int_offsets else list(v)
        q0, prev, a_start, a_end = q(list(s.frm)), q(list(s.frm)), None, None
        for r in frames_rec:
            if plays[s.id] < r[2] <= end_win:
                al = min(max((r[2] - plays[s.id] - s.delay) / s.duration, 0.0), 1.0)
                qv = q(_lerp(s.frm, s.to, synth_ease(al, s.style, s.direction)))
                if a_start is None and qv != q0:
                    a_start = r[2]
                if qv != prev:
                    a_end = r[2]
                prev = qv
        truth[s.id] = {
            "start_error_aware": (ch[0] - a_start) if ch and a_start is not None else None,
            "end_error_aware": (ch[-1] - a_end) if ch and a_end is not None and not later else None,
            "start_error": (ch[0] - st) if ch else None,
            "end_error": (ch[-1] - (st + s.duration)) if ch and not later else None,
            "injected_start_shift": s.start_shift,
            "injected_end_shift": s.start_shift + s.duration * (s.duration_scale - 1.0),
            "max_dt": float(dts.max()),
        }
    return dump, truth


# ---------------------------------------------------------------- transport

def encode_chunks(dump: dict, run: str | None = None, limit: int = 900) -> list[str]:
    run = run or dump["run"]
    text = json.dumps(dump, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    # outside strings there is no whitespace; inside strings escape space and '|'
    text = text.replace(" ", "\\u0020").replace("|", "\\u007c")
    # non-ASCII whitespace and line separators are escaped as the Luau encoder does
    for cp in [0x85, 0xA0, 0x1680, *range(0x2000, 0x200B), 0x2028, 0x2029, 0x202F, 0x205F, 0x3000]:
        text = text.replace(chr(cp), "\\u%04x" % cp)
    raw = text.encode("utf-8")
    digits = 1
    while True:
        overhead = len("TTRACE|") + len(run) + 1 + digits + 1 + digits + 1 + 1
        size = limit - overhead
        pieces, pos = [], 0
        while pos < len(raw):
            cut = min(pos + size, len(raw))
            while cut < len(raw) and 0x80 <= raw[cut] < 0xC0:
                cut -= 1
            pieces.append(raw[pos:cut].decode("utf-8"))
            pos = cut
        total = len(pieces) + 1
        if len(str(total)) <= digits:
            break
        digits += 1
    lines = [f"TTRACE|{run}|{i}/{total}|{p}|" for i, p in enumerate(pieces, 1)]
    lines.append(f"TTRACE|{run}|{total}/{total}|END:crc32={zlib.crc32(raw) & 0xFFFFFFFF:08x}:bytes={len(raw)}:chunks={total - 1}|")
    return lines


def as_log(lines: list[str], noise: bool = True) -> str:
    """Wraps chunk lines like a Studio Output copy: timestamps, other lines, CRLF."""
    out = []
    for i, l in enumerate(lines):
        if noise:
            out.append(f"10:00:{i % 60:02d}.{i % 1000:03d}  {l}  -  Client - TweenTraceRunner:200")
            if i % 7 == 0:
                out.append("10:00:00.000  Some other message - Client")
        else:
            out.append(l)
    return "\r\n".join(out) + "\r\n"
