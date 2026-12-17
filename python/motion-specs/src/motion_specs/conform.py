"""``conform``: a recorded TweenTrace dump against a motion's expected timeline.

Alignment: ``Motion:play`` writes the marker ``motion:<name>`` (a TweenTrace
``M`` row) before it starts anything, so the marker's time ``t0`` is the
motion's time zero. Step *k* of a target is expected to start at
``t0 + delay (+ stagger.children * child_index)`` and to end ``duration``
later, following its easing from ``from`` to ``to``.

Every number is measured on the dump's own rendered frames (``F`` rows); the
recorded value carries forward between change rows (``C`` rows are written
only on change). Per step:

* ``start_error``: first frame where the recorded value is more than the
  value tolerance away from ``from``, minus the first frame where the expected
  curve is. Both are taken on the same frames, with the same threshold, so a
  perfect trace scores 0 and integer pixel rounding does not shift it.
* ``end_error``: the same for arrival (the first frame after which the value
  stays within tolerance of ``to``).
* ``start_error_raw`` / ``end_error_raw``: first and last exact change minus
  the nominal start and end times (reported, not judged).
* ``value_errors``: max and mean of |recorded - expected| per unit (px, unit,
  deg) at every frame from ``t0`` to the end of the step's window.
  ``value_errors_aligned`` repeats it with the expected curve shifted by the
  time offset within +-``start_ms`` (41 offsets tried) that fits the recording
  best (``align_shift``): a start offset the timing tolerance allows is not
  counted again as value error. Verdicts use the aligned numbers; a wrong
  easing or a late start beyond ``start_ms`` still fails.
* ``stall_frames``: the longest run of frames with no recorded change while
  the expected value moved by more than the tolerance.

Verdicts: a check PASSes only on data; missing data is ``NO_DATA``; a value
that never moved although the frames cover the step is a ``FAIL``. A motion
PASSes only if every check of every step passed.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable

from .errors import EXIT_INPUT, MotionError
from .properties import UNIT_TOLERANCE_KEY
from .spec import Motion, Step

DUMP_SCHEMA = "tig.tweentrace-dump/v0"
MARK_PREFIX = "motion:"
EPS = 1e-9
ALIGN_STEPS = 20  # time offsets tried on each side, within +-start_ms
END_HORIZON_S = 0.25  # at least this long after the nominal end is searched for the last change
REL_EQ = 1e-5  # "unchanged": equal within float32 storage precision

# UDim offset rounding rules (same names as the analyzer's criteria)
ROUNDERS: dict[str, Callable[[float], int]] = {
    "round": lambda x: math.floor(x + 0.5),
    "round_half_away": lambda x: math.floor(x + 0.5) if x >= 0 else -math.floor(-x + 0.5),
    "round_half_even": lambda x: round(x),
    "floor": math.floor,
    "ceil": math.ceil,
    "trunc": math.trunc,
}


def _same(a: tuple | None, b: tuple | None) -> bool:
    if a is None or b is None:
        return a is b
    return all(abs(x - y) <= REL_EQ * max(1.0, abs(x), abs(y)) for x, y in zip(a, b))


# ----------------------------------------------------------------- dump shape

def check_dump_shape(dump: Any, where: str) -> None:
    """Refuses a dump whose structure this module cannot read (exit 2)."""

    def bad(msg: str) -> MotionError:
        return MotionError("INPUT_UNSUPPORTED", EXIT_INPUT, f"{where}: malformed TweenTrace dump: {msg}")

    if not isinstance(dump, dict) or dump.get("schema") != DUMP_SCHEMA:
        raise bad(f"not a {DUMP_SCHEMA} object")
    rows = dump.get("rows")
    if rows is None:
        rows = []
    if not isinstance(rows, list):
        raise bad("rows must be a list")
    tracks = dump.get("tracks") or []
    if not isinstance(tracks, list):
        raise bad("tracks must be a list")
    for tr in tracks:
        if not (isinstance(tr, dict) and isinstance(tr.get("id"), int) and isinstance(tr.get("name"), str)
                and isinstance(tr.get("props"), list) and isinstance(tr.get("kinds"), list)
                and len(tr["props"]) == len(tr["kinds"])):
            raise bad("a track needs id, name, props and kinds of equal length")
    for i, r in enumerate(rows):
        if not isinstance(r, list) or not r or r[0] not in ("F", "C", "M", "G"):
            raise bad(f"row {i} is not a TweenTrace row")
        n = {"F": 4, "C": 6, "M": 4, "G": 5}[r[0]]
        if len(r) < n or not isinstance(r[1], int) or isinstance(r[1], bool) or not _finite(r[2]):
            raise bad(f"row {i} ({r[0]}) has the wrong fields")
        if r[0] == "C" and (not isinstance(r[3], int) or not isinstance(r[4], int)):
            raise bad(f"row {i} (C) has non-integer track/property indexes")
        if r[0] == "M" and not isinstance(r[3], str):
            raise bad(f"row {i} (M) has a non-string label")
    meta = dump.get("meta")
    if meta is not None and not isinstance(meta, (dict, list)):
        raise bad("meta must be an object")


def _finite(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _num(v: Any) -> float:
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return float(v)
    if v in ("NaN", "Infinity", "-Infinity"):
        return float(v.replace("Infinity", "inf"))
    raise ValueError(f"unexpected value component {v!r}")


def _comps(v: Any) -> tuple[float, ...]:
    if isinstance(v, list):
        return tuple(_num(x) for x in v)
    return (_num(v),)


def meta_of(dump: dict) -> dict:
    m = dump.get("meta")
    return m if isinstance(m, dict) else {}


def marks_of(dump: dict, motion: str) -> list[list]:
    label = MARK_PREFIX + motion
    return [r for r in usable_rows(dump) if r[0] == "M" and r[3] == label]


def usable_rows(dump: dict) -> list[list]:
    """Rows before the overflow frame (that frame may be partly recorded)."""
    rows = dump.get("rows") or []
    if dump.get("overflow") and isinstance(dump.get("overflow_frame"), int):
        cut = dump["overflow_frame"]
        return [r for r in rows if r[1] < cut]
    return list(rows)


# ----------------------------------------------------------------- checks

def _check(name: str, measured: float | None, limit: float, reason: str | None = None) -> dict:
    if measured is None:
        verdict = "FAIL" if reason in ("NEVER_MOVED", "NEVER_ARRIVED", "NON_FINITE_VALUE") else "NO_DATA"
    else:
        verdict = "PASS" if abs(measured) <= limit + 1e-12 else "FAIL"
    out = {"name": name, "measured": measured, "limit": limit, "verdict": verdict}
    if reason:
        out["reason"] = reason
    return out


def combine(verdicts: list[str]) -> str:
    if "FAIL" in verdicts:
        return "FAIL"
    if verdicts and all(v == "PASS" for v in verdicts):
        return "PASS"
    return "NO_DATA"


@dataclass
class _Frame:
    frame: int
    t: float


def _lerp(a: tuple[float, ...], b: tuple[float, ...], w: float) -> tuple[float, ...]:
    return tuple(x + (y - x) * w for x, y in zip(a, b))


def _stats(errs: dict[str, list[float]]) -> dict:
    return {u: {"max": max(v), "mean": sum(v) / len(v), "n": len(v)} for u, v in sorted(errs.items()) if v}


# ----------------------------------------------------------------- main

def conform(
    motion: Motion,
    dump: dict,
    ease: Callable[[float, str, str], float],
    *,
    object_name: str | None = None,
    child_index: int | None = None,
    occurrence: int = 1,
    median_dt: float | None = None,
    rounding: str | None = None,
    rounding_source: str | None = None,
) -> dict:
    """Compares one dump with one motion. Returns the ``result`` object.

    Raises :class:`MotionError` (exit 2) for argument problems: an ambiguous or
    unknown object, a child index for a motion without children steps.
    """
    if motion.tolerance is None:
        raise MotionError("ARGUMENT_INVALID", EXIT_INPUT, f"motion {motion.name!r} has no tolerance; add one to judge it")
    tol = motion.tolerance
    target = "self" if child_index is None else "children"
    steps = [s for s in motion.steps if s.target == target]
    if not steps:
        raise MotionError("ARGUMENT_INVALID", EXIT_INPUT, f"motion {motion.name!r} has no steps with target {target!r}"
                          + ("" if child_index is not None else "; pass --child-index for a children motion"))
    if child_index is not None and child_index < 0:
        raise MotionError("ARGUMENT_INVALID", EXIT_INPUT, "--child-index must be >= 0")
    if occurrence < 1:
        raise MotionError("ARGUMENT_INVALID", EXIT_INPUT, "--occurrence must be >= 1")

    meta = meta_of(dump)
    warnings: list[dict] = []
    result: dict[str, Any] = {
        "motion": motion.name,
        "device_class": meta.get("device_class"),
        "run": dump.get("run"),
        "target": target,
        "child_index": child_index,
        "object": object_name,
        "marks_found": 0,
        "t0": None,
        "overflow": bool(dump.get("overflow")),
        "overflow_t": dump.get("overflow_t"),
        "tolerance": dict(tol),
        "steps": [],
        "verdict": "NO_DATA",
        "reason": None,
    }
    if dump.get("overflow"):
        warnings.append({"code": "OVERFLOW", "message": "the recorder hit its row cap; frames from the overflow frame on are not used", "count": 1})

    rows = usable_rows(dump)
    marks = [r for r in rows if r[0] == "M" and r[3] == MARK_PREFIX + motion.name]
    result["marks_found"] = len(marks)
    if len(marks) > 1:
        warnings.append({"code": "SEVERAL_MARKS", "message": f"the motion was played {len(marks)} times; occurrence {occurrence} is judged", "count": len(marks)})
    if len(marks) < occurrence:
        result["reason"] = "MARK_NOT_FOUND"
        judged = {s.index for s in steps}
        result["steps"] = [_no_data_step(s, "MARK_NOT_FOUND") if s.index in judged else _not_judged(s, target) for s in motion.steps]
        return _finish(result, warnings)
    mark = marks[occurrence - 1]
    t0, mark_frame = float(mark[2]), int(mark[1])
    result["t0"] = t0
    # the next play of the same motion ends this one's window
    next_mark_t = float(marks[occurrence][2]) if len(marks) > occurrence else math.inf

    # ---- the track
    tracks = [tr for tr in (dump.get("tracks") or [])]
    needed = {s.property for s in steps}
    if object_name is not None:
        cands = [tr for tr in tracks if tr["name"] == object_name]
        if not cands:
            raise MotionError("ARGUMENT_INVALID", EXIT_INPUT, f"no tracked object named {object_name!r}; tracked: {sorted(tr['name'] for tr in tracks)[:50]}")
        if len(cands) > 1:
            raise MotionError("ARGUMENT_INVALID", EXIT_INPUT, f"{len(cands)} tracked objects are named {object_name!r}; names must be unique to judge one")
        track = cands[0]
    else:
        cands = [tr for tr in tracks if needed & set(tr["props"])]
        if len(cands) != 1:
            raise MotionError("ARGUMENT_INVALID", EXIT_INPUT, f"pass --object: {len(cands)} tracked objects have this motion's properties ({sorted(tr['name'] for tr in cands)[:50]})")
        track = cands[0]
    result["object"] = track["name"]

    # frames usable for this track: before it was gone, before the next play
    gone_t = min((float(r[2]) for r in rows if r[0] == "G" and r[3] == track["id"]), default=math.inf)
    if gone_t < math.inf:
        warnings.append({"code": "OBJECT_GONE", "message": f"{track['name']} was destroyed or reparented at t={gone_t}; later frames are not used", "count": 1})
    end_cover = min(gone_t, next_mark_t)
    frames = [_Frame(int(r[1]), float(r[2])) for r in rows if r[0] == "F" and float(r[2]) < end_cover]
    frames.sort(key=lambda f: (f.t, f.frame))
    last_t = frames[-1].t if frames else -math.inf
    if median_dt is None:
        d = sorted(b.t - a.t for a, b in zip(frames, frames[1:]))
        median_dt = d[len(d) // 2] if d else None
    result["median_dt"] = median_dt

    # ---- per step, chained per property
    resolved_to: dict[str, tuple[float, ...]] = {}
    stagger = motion.stagger_children * (child_index or 0)
    order = sorted(steps, key=lambda s: (s.delay, s.index))
    by_prop: dict[str, list[Step]] = {}
    for s in order:
        by_prop.setdefault(s.property, []).append(s)
    out_steps: dict[int, dict] = {}
    for s in order:
        if s.property not in track["props"]:
            out_steps[s.index] = _no_data_step(s, "PROPERTY_NOT_TRACKED")
            continue
        pidx = track["props"].index(s.property) + 1
        kind = track["kinds"][pidx - 1]
        if kind != s.kind:
            out_steps[s.index] = _no_data_step(s, "KIND_MISMATCH")
            warnings.append({"code": "KIND_MISMATCH", "message": f"{s.property} is recorded as {kind}, the motion says {s.kind}", "count": 1})
            continue
        changes = [(int(r[1]), _comps(r[5])) for r in rows if r[0] == "C" and r[3] == track["id"] and r[4] == pidx]
        group = by_prop[s.property]
        pos = group.index(s)
        start = t0 + s.delay + stagger
        end = start + s.duration
        nxt = group[pos + 1] if pos + 1 < len(group) else None
        win_end = min(t0 + nxt.delay + stagger, end_cover) if nxt else end_cover
        # the end is searched well past the nominal end, so a slow motion is seen
        win_end = min(win_end, end + max(0.5 * s.duration, END_HORIZON_S, 3.0 * tol["end_ms"] / 1000.0))
        # where the step starts from
        if s.from_value is not None:
            frm = s.from_value
        elif pos > 0:
            frm = resolved_to.get(s.property)
        else:
            frm = _value_at(changes, mark_frame)
        if frm is None:
            out_steps[s.index] = _no_data_step(s, "FROM_UNKNOWN")
            resolved_to[s.property] = None  # type: ignore[assignment]
            continue
        to = tuple(a + b for a, b in zip(frm, s.to_value)) if s.by else s.to_value
        resolved_to[s.property] = to
        t_start = t0 if pos == 0 else t0 + s.delay + stagger
        win = [f for f in frames if t_start < f.t <= win_end]
        out_steps[s.index] = _judge(s, frm, to, start, end, win, changes, last_t, tol, ease, median_dt, warnings,
                                    next_index=nxt.index if nxt else None, rounding=rounding, rounding_source=rounding_source)
    judged = {s.index for s in steps}
    result["steps"] = [out_steps[s.index] if s.index in judged else _not_judged(s, target) for s in motion.steps]
    return _finish(result, warnings)


def _end_resolution(c: dict, out: dict, rec_end: float, end_lim: float, dur: float, start: float, seq: list,
                    frm: tuple, to: tuple, ease: Callable, s: Step, candidates: list, last_change: Callable) -> dict:
    """Whole-pixel data shows the end only as the last pixel step, which for a
    curve with a long sub-pixel tail (Exponential Out over a few pixels) comes
    well before the nominal end and barely moves when the duration changes.
    So the end check asks which durations would have produced the same pixels
    on these frames (same last pixel step, at most one frame different): if one within end_ms and one outside it both
    fit, the duration was not resolved (NO_DATA, never PASS); if none within
    end_ms fits, FAIL with the nearest fitting duration error."""
    frames = [f for f, _ in seq]
    tres = out.get("t_resolution") or 0.0
    fits: list[float] = []
    n = 80
    for k in range(n + 1):
        d2 = dur * (0.5 + 1.5 * k / n)   # 0.5x .. 2x
        for q in candidates:
            vals = [q(_lerp(frm, to, ease(min(max((f.t - start) / d2, 0.0), 1.0), s.style, s.direction))) for f in frames]
            e2 = last_change(vals, q(frm))
            # the same last pixel step, and the same pixels on all but at most
            # one frame (one value read on the other side of a pixel edge)
            if e2 is not None and abs(e2 - rec_end) <= tres / 2 + 1e-9 and \
                    sum(1 for a, (_, b) in zip(vals, seq) if not _same(a, b)) <= 1:
                fits.append(d2 - dur)
                break
    out["end_fitting_duration_errors"] = [min(fits), max(fits)] if fits else None
    if not fits:
        return c
    inside = [e for e in fits if abs(e) <= end_lim + 1e-12]
    if not inside:
        best = min(fits, key=abs)
        out["end_error"] = best
        return _check("end_error", best, end_lim)
    if len(inside) < len(fits):
        out["end_error"] = None
        return _check("end_error", None, end_lim, "END_NOT_RESOLVED")
    return c


def _not_judged(s: Step, target: str) -> dict:
    how = "--child-index K" if s.target == "children" else "no --child-index"
    return {"index": s.index, "property": s.property, "target": s.target, "style": s.style, "direction": s.direction,
            "checks": [], "verdict": "NOT_JUDGED", "reason": f"target {s.target!r}: judge it in another run of conform ({how})"}


def _value_at(changes: list[tuple[int, tuple]], frame: int) -> tuple[float, ...] | None:
    cur = None
    for f, v in changes:
        if f <= frame:
            cur = v
        else:
            break
    return cur


def _no_data_step(s: Step, reason: str) -> dict:
    return {"index": s.index, "property": s.property, "target": s.target, "style": s.style, "direction": s.direction,
            "checks": [], "verdict": "NO_DATA", "reason": reason}


def _finish(result: dict, warnings: list[dict]) -> dict:
    verdicts = [st["verdict"] for st in result["steps"] if st["verdict"] != "NOT_JUDGED"]
    result["verdict"] = combine(verdicts)
    result["not_judged"] = [st["index"] for st in result["steps"] if st["verdict"] == "NOT_JUDGED"]
    if result["verdict"] == "PASS" and result["not_judged"]:
        # never a PASS for the motion while some of its steps were not looked at
        result["verdict"] = "INCOMPLETE"
    if result["reason"] is None and result["verdict"] == "NO_DATA":
        reasons = sorted({st.get("reason") for st in result["steps"] if st.get("reason") and st["verdict"] != "NOT_JUDGED"} | {c.get("reason") for st in result["steps"] for c in st["checks"] if c.get("reason")} - {None})
        result["reason"] = ",".join(reasons) if reasons else "NO_DATA"
    result["_warnings"] = warnings
    return result


def _judge(s: Step, frm: tuple, to: tuple, start: float, end: float, win: list[_Frame], changes: list[tuple[int, tuple]],
           last_t: float, tol: dict, ease: Callable, median_dt: float | None, warnings: list[dict],
           next_index: int | None = None, rounding: str | None = None, rounding_source: str | None = None) -> dict:
    thr = [max(tol.get(UNIT_TOLERANCE_KEY[u], 0.0), EPS) for u in s.units]
    start_lim = tol["start_ms"] / 1000.0
    end_lim = tol["end_ms"] / 1000.0
    dur = s.duration

    def expected(t: float) -> tuple[float, ...]:
        a = min(max((t - start) / dur, 0.0), 1.0)
        return _lerp(frm, to, ease(a, s.style, s.direction))

    out: dict[str, Any] = {
        "index": s.index, "property": s.property, "target": s.target, "style": s.style, "direction": s.direction,
        "start_expected": start, "end_expected": end, "from": list(frm), "to": list(to),
    }
    # recorded value per frame (carried forward); frames before any value are unknown
    seq: list[tuple[_Frame, tuple]] = []
    p, cur = 0, None
    for f in win:
        while p < len(changes) and changes[p][0] <= f.frame:
            cur = changes[p][1]
            p += 1
        if cur is not None:
            seq.append((f, cur))
    out["frames_scored"] = len(seq)
    covered_start = last_t >= start + start_lim
    # a step followed by another on the same property hands over at its end:
    # its arrival is not separately observable, the next step's start and the
    # value errors over the whole window judge that boundary
    chained = next_index is not None
    covered_end = last_t >= (end if chained else end + end_lim + (median_dt or 0.0))
    out["covered"] = {"start": covered_start, "end": covered_end, "last_frame_t": last_t if last_t > -math.inf else None}
    if win:
        gaps = [b.t - a.t for a, b in zip(win, win[1:])]
        out["t_resolution"] = max([*gaps, median_dt or 0.0])
    checks: list[dict] = []
    if not seq:
        out.update({"checks": [], "verdict": "NO_DATA", "reason": "NO_FRAMES"})
        return out
    nonfinite = any(not math.isfinite(c) for _, v in seq for c in v)

    # ---- timing: when the value starts changing and when it stops, measured
    # on the frames, against the same events of the expected curve on the same
    # frames. UDim offsets: when a rounding rule is declared (criteria, CLI or
    # the runner's probe in meta.offset_probe, as the analyzer does) the
    # expected curve is rounded that way and compared exactly. Without one,
    # whole-pixel data is never "explained" by a guessed rule: the time is
    # compared with every known rule, a FAIL needs it to be off by more than
    # the tolerance for all of them, otherwise the check is NO_DATA.
    qcomps = [ci for ci, u in enumerate(s.units) if u == "px" and s.kind in ("udim2", "udim")]
    data_integer = bool(qcomps) and not nonfinite and all(float(v[ci]).is_integer() for _, v in seq for ci in qcomps)
    curve_fractional = bool(qcomps) and any(not float(expected(f.t)[ci]).is_integer() for f, _ in seq for ci in qcomps)
    out["offset_rounding"] = rounding if qcomps else None
    out["offset_rounding_source"] = rounding_source if qcomps else None

    def quantizer(mode: str | None) -> Callable[[tuple], tuple]:
        if mode is None or not qcomps:
            return lambda v: tuple(v)
        fn = ROUNDERS[mode]

        def q(v: tuple) -> tuple:
            o = list(v)
            for ci in qcomps:
                o[ci] = float(fn(v[ci]))
            return tuple(o)
        return q

    q_decl = quantizer(rounding)
    exp_raw = [expected(f.t) for f, _ in seq]
    exp_vals = [q_decl(e) for e in exp_raw]
    rec_vals = [v for _, v in seq]

    def first_change(vals: list[tuple], ref: tuple) -> float | None:
        return next((seq[i][0].t for i, v in enumerate(vals) if not _same(v, ref)), None)

    def last_change(vals: list[tuple], baseline: tuple) -> float | None:
        """Time of the last frame whose value differs from the frame before
        (the first frame is compared with ``baseline``)."""
        lc, prev = None, baseline
        for i, v in enumerate(vals):
            if not _same(v, prev):
                lc = seq[i][0].t
            prev = v
        return lc

    # what the timing is compared with: the declared rule, or all rules
    if rounding is None and data_integer and curve_fractional:
        candidates = [quantizer(m) for m in ROUNDERS]
        out["offset_rounding_source"] = "undeclared"
    else:
        candidates = [q_decl]
    exp_starts = [first_change([q(e) for e in exp_raw], q(frm)) for q in candidates]
    exp_ends = [last_change([q(e) for e in exp_raw], q(frm)) for q in candidates]
    q_frm, q_to = q_decl(frm), q_decl(to)
    quantised_curve = bool(qcomps) and curve_fractional and (rounding is not None or len(candidates) > 1)
    rec_start = first_change(rec_vals, q_frm if len(candidates) == 1 else frm)
    if len(candidates) > 1:
        rec_start = next((seq[i][0].t for i, v in enumerate(rec_vals) if not any(_same(v, q(frm)) for q in candidates)), None)
    rec_end = last_change(rec_vals, rec_vals[0]) if rec_vals else None
    if rec_end is None and rec_vals and not _same(rec_vals[0], q_frm):
        rec_end = seq[0][0].t  # one jump, already at the first frame
    final_ok = bool(rec_vals) and any(_same(rec_vals[-1], q(to)) for q in candidates)
    out["final_value"] = list(rec_vals[-1]) if rec_vals else None

    def judge_time(name: str, measured: float | None, exps: list[float | None], lim: float) -> tuple[float | None, dict]:
        known = [e for e in exps if e is not None]
        if not known:
            return None, _check(name, None, lim, "NO_MOVEMENT_EXPECTED")
        errs_t = [measured - e for e in known]
        best = min(errs_t, key=abs)
        if len(candidates) == 1:
            return best, _check(name, best, lim)
        if abs(best) > lim + 1e-12:
            return best, _check(name, best, lim)      # wrong under every rounding rule
        return None, _check(name, None, lim, "OFFSET_ROUNDING_UNDECLARED")

    raw_first = next((f.t for f, v in seq if not _same(v, frm)), None)
    out["start_error_raw"] = None if raw_first is None else raw_first - start
    out["end_error_raw"] = None if rec_end is None else rec_end - end
    out["start_expected_frame_t"] = exp_starts[0] if len(candidates) == 1 else None
    out["end_expected_frame_t"] = exp_ends[0] if len(candidates) == 1 else None

    if rec_start is None and any(e is not None for e in exp_starts):
        out["start_error"] = None
        checks.append(_check("start_error", None, start_lim, "NEVER_MOVED" if covered_start else "NOT_COVERED"))
    else:
        if rec_start is None:
            out["start_error"], c = None, _check("start_error", None, start_lim, "NO_MOVEMENT_EXPECTED")
        else:
            out["start_error"], c = judge_time("start_error", rec_start, exp_starts, start_lim)
        checks.append(c)
    if chained:
        out["end_error"] = None
        out["end_judged_by"] = f"step {next_index} start"
    elif not covered_end:
        out["end_error"] = None
        checks.append(_check("end_error", None, end_lim, "NOT_COVERED"))
    elif rec_end is None or not final_ok:
        out["end_error"] = None
        checks.append(_check("end_error", None, end_lim, "NEVER_ARRIVED"))
    else:
        out["end_error"], c = judge_time("end_error", rec_end, exp_ends, end_lim)
        if quantised_curve and c["verdict"] != "FAIL":
            c = _end_resolution(c, out, rec_end, end_lim, dur, start, seq, frm, to, ease, s, candidates, last_change)
        checks.append(c)

    # values: on the nominal clock, and aligned: the expected curve shifted by
    # the time offset (within +-start_ms) that fits the recording best, so a
    # start offset the timing tolerance allows is not counted again as value
    # error (and pixel rounding of the first step does not skew the shift)
    errs: dict[str, list[float]] = {}
    for (f, v), e in zip(seq, exp_vals):
        for ci, u in enumerate(s.units):
            errs.setdefault(u, []).append(abs(v[ci] - e[ci]))
    differs = lambda a, b: any(abs(x - y) > h for x, y, h in zip(a, b, thr))  # noqa: E731
    shift, errs_al = 0.0, errs
    if not nonfinite and start_lim > 0:
        norm = [tol.get(UNIT_TOLERANCE_KEY[u], 0.0) or 1.0 for u in s.units]

        def cost(sh: float) -> tuple[float, dict[str, list[float]]]:
            worst, ev = 0.0, {}
            for f, v in seq:
                ea = q_decl(expected(f.t - sh))
                for ci, u in enumerate(s.units):
                    d = abs(v[ci] - ea[ci])
                    ev.setdefault(u, []).append(d)
                    worst = max(worst, d / norm[ci])
            return worst, ev

        best = cost(0.0)
        for k in range(-ALIGN_STEPS, ALIGN_STEPS + 1):
            if k == 0:
                continue
            sh = start_lim * k / ALIGN_STEPS
            c = cost(sh)
            if c[0] < best[0] - 1e-12:
                best, shift = c, sh
        errs_al = best[1]
    if nonfinite:
        out["value_errors"] = None
        out["value_errors_aligned"] = None
        warnings.append({"code": "NON_FINITE_VALUE", "message": f"{s.property} recorded a NaN or infinite value", "count": 1})
        for u in sorted(set(s.units)):
            checks.append(_check(f"value_error_{u}", None, tol[UNIT_TOLERANCE_KEY[u]], "NON_FINITE_VALUE"))
    else:
        out["value_errors"] = _stats(errs)
        out["value_errors_aligned"] = _stats(errs_al)
        for u, st in out["value_errors_aligned"].items():
            ok_cov = covered_end
            checks.append(_check(f"value_error_{u}", st["max"] if ok_cov or st["max"] > tol[UNIT_TOLERANCE_KEY[u]] else None,
                                 tol[UNIT_TOLERANCE_KEY[u]], None if ok_cov else "NOT_COVERED"))
    out["align_shift"] = shift

    # stall: frames with no recorded change while the expected value moved
    recs = [q_frm] + [v for _, v in seq]
    exps = [q_frm] + exp_vals
    stall, stall_t, run_start, moved_at = 0, None, 0, None
    for k in range(1, len(recs)):
        if recs[k] == recs[k - 1]:
            if moved_at is None and differs(exps[k], exps[run_start]):
                moved_at = k
            if moved_at is not None and k - moved_at + 1 > stall:
                stall, stall_t = k - moved_at + 1, seq[moved_at - 1][0].t
        else:
            run_start, moved_at = k, None
    out["stall_frames"] = stall
    out["stall_start_t"] = stall_t
    if "stall_frames" in tol:
        checks.append(_check("stall_frames", float(stall), tol["stall_frames"]))

    out["checks"] = checks
    out["verdict"] = combine([c["verdict"] for c in checks])
    if out["verdict"] == "NO_DATA":
        out["reason"] = ",".join(sorted({c.get("reason") for c in checks if c.get("reason")})) or "NO_DATA"
    return out
