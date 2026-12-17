"""Time bases, alignment, layout and frame-time variation for TweenTrace.

Two models of WHEN a tween's value belongs to:

* ``play_clock`` (v0): alpha = (sample os.clock - os.clock read next to
  Play() - delay) / duration. This is what the runner's ``expected_frames``
  table uses.
* ``frame_step``: the engine's own tween clock as measured on desktop Studio
  0.751 (session 6b22d930d181, docs/measurements/tweentrace-timing.md). The
  tween starts at the timestamp S_p of the rendered frame in which Play() was
  called, and the value read by the main sampler in frame k is the tween at
  the previous frame's sample time: elapsed(k) = S_(k-1) - S_p. A delay ends at
  the first step whose elapsed time reaches it, and the movement restarts from
  zero there. Nothing is fitted to the recorded values: every time comes from
  the frame rows. ``RunnerCore.frameStepTimes`` (Luau) is the same rule; the
  analyzer recomputes it and reports the agreement with the runner's table.

The alignment fit (``fit_offset``) is a DIAGNOSTIC only: it estimates how far
the recorded values are shifted in time against the expected curve of a time
base, with a bootstrap confidence interval. It never feeds a verdict.
"""
from __future__ import annotations

import math
from typing import Any, Callable

import numpy as np

TIME_BASES = ("play_clock", "frame_step")
BOOTSTRAP_REPS = 1000
BOOTSTRAP_SEED = 20261216


def declared_time_base(dump: dict) -> str:
    """The time base the runner declares for its expected values; dumps
    without a declaration (v0) use play_clock, the base they were built on."""
    tb = dump.get("expected_time_base")
    return tb if tb in TIME_BASES else "play_clock"


def frame_step_times(frame_rows: list, seg: dict, win_end: float, col: int = 2) -> dict[int, tuple[float, float]]:
    """{frame: (elapsed_move_seconds, alpha)} for the frames of the window
    (play_t < t <= win_end) on the frame_step base; {} when no frame precedes
    Play() (no anchor). The anchor frame and the window are always chosen by
    os.clock (column 2); ``col`` picks the clock the elapsed times are taken
    from (2 = os.clock, 5 = the engine game clock when the rows carry it)."""
    play = float(seg["play_t"])
    anchor_row = None
    for r in frame_rows:
        if r[2] <= play:
            anchor_row = r
    if anchor_row is None:
        return {}
    delay = float(seg.get("delay") or 0.0)
    dur = float(seg["duration"])
    stop = seg.get("cancel_t") if seg.get("cancel_t") is not None else seg.get("superseded_t")
    anchor = float(anchor_row[col])
    prev_row = anchor_row
    move_anchor = None
    last = 0.0
    out: dict[int, tuple[float, float]] = {}
    for r in frame_rows:
        t = float(r[2])
        if not (play < t <= win_end):
            continue
        prev = float(prev_row[col])
        if stop is not None and float(prev_row[2]) > float(stop):
            elapsed = last
        else:
            if move_anchor is None and prev - anchor >= delay:
                move_anchor = prev
            elapsed = prev - move_anchor if move_anchor is not None else 0.0
        last = elapsed
        out[int(r[1])] = (elapsed, min(max(elapsed / dur, 0.0), 1.0))
        prev_row = r
    return out


def play_clock_alpha(seg: dict, t: float) -> float:
    play = float(seg["play_t"])
    delay = float(seg.get("delay") or 0.0)
    dur = float(seg["duration"])
    stop = seg.get("cancel_t") if seg.get("cancel_t") is not None else seg.get("superseded_t")
    tt = min(t, float(stop)) if stop is not None else t
    return min(max((tt - play - delay) / dur, 0.0), 1.0)


# ------------------------------------------------------------------ alignment

def _bootstrap_ratio(num: np.ndarray, den: np.ndarray) -> tuple[float, float] | None:
    n = num.size
    if n < 3:
        return None
    rng = np.random.default_rng(BOOTSTRAP_SEED)
    idx = rng.integers(0, n, size=(BOOTSTRAP_REPS, n))
    d = den[idx].sum(axis=1)
    ok = d > 0
    if not ok.any():
        return None
    est = num[idx].sum(axis=1)[ok] / d[ok]
    return float(np.percentile(est, 2.5)), float(np.percentile(est, 97.5))


def fit_offset(samples: list[tuple[float, float]]) -> dict | None:
    """samples = (velocity per second, residual recorded - expected) per frame
    and component. Least-squares time shift tau (seconds; positive = the
    recorded value trails the expected curve by tau): tau = -sum(v r) / sum(v^2).
    Frames at rest carry no timing information and get no weight. Returns the
    estimate, a 95 % bootstrap interval over frames and the frame count."""
    if not samples:
        return None
    v = np.array([s[0] for s in samples], dtype=float)
    r = np.array([s[1] for s in samples], dtype=float)
    keep = np.isfinite(v) & np.isfinite(r) & (np.abs(v) > 1e-9)
    v, r = v[keep], r[keep]
    if v.size == 0 or float(np.sum(v * v)) <= 0:
        return None
    num, den = -(v * r), v * v
    tau = float(num.sum() / den.sum())
    ci = _bootstrap_ratio(num, den)
    resid = r + v * tau
    return {
        "tau_ms": tau * 1000.0,
        "ci95_ms": [ci[0] * 1000.0, ci[1] * 1000.0] if ci else None,
        "n": int(v.size),
        "residual_after_fit_max": float(np.max(np.abs(resid))) if resid.size else None,
    }


def velocity(seg: dict, alpha: float, ease_fn: Callable[[float, str, str], float], comps_from: list[float], comps_to: list[float], moving: bool) -> list[float]:
    """d(value)/dt per component at alpha (central difference of the analyzer's
    easing; for the alignment diagnostic only). Zero when the tween is not
    moving at that frame (clamped, in its delay, or stopped)."""
    if not moving:
        return [0.0] * len(comps_from)
    dur = float(seg["duration"])
    h = 1e-4
    a0, a1 = max(alpha - h, 0.0), min(alpha + h, 1.0)
    if a1 <= a0:
        return [0.0] * len(comps_from)
    de = (ease_fn(a1, seg["style"], seg["direction"]) - ease_fn(a0, seg["style"], seg["direction"])) / (a1 - a0)
    return [(y - x) * de / dur for x, y in zip(comps_from, comps_to)]


# ------------------------------------------------------------------ frames

def frame_variation(frame_rows: list) -> dict:
    """Frame-time variation of the main sampler (os.clock), the engine dt it
    was handed, and the game clock when the rows carry one (6th column)."""
    t = np.array([float(r[2]) for r in frame_rows], dtype=float)
    d = np.diff(t) if t.size > 1 else np.array([])
    eng = np.array([float(r[3]) for r in frame_rows[1:]], dtype=float) if len(frame_rows) > 1 else np.array([])

    def stats(a: np.ndarray) -> dict:
        if a.size == 0:
            return {"n": 0, "median_ms": None, "p95_ms": None, "p99_ms": None, "std_ms": None, "jitter_ms": None}
        return {
            "n": int(a.size),
            "median_ms": float(np.median(a)) * 1000.0,
            "p95_ms": float(np.percentile(a, 95)) * 1000.0,
            "p99_ms": float(np.percentile(a, 99)) * 1000.0,
            "std_ms": float(np.std(a)) * 1000.0,
            # mean absolute change of the frame time from one frame to the next
            "jitter_ms": float(np.mean(np.abs(np.diff(a)))) * 1000.0 if a.size > 1 else None,
        }

    out: dict[str, Any] = {"clock_dt": stats(d), "engine_dt": stats(eng)}
    gt_rows = [r for r in frame_rows if len(r) > 5 and isinstance(r[5], (int, float)) and not isinstance(r[5], bool)]
    if len(gt_rows) > 1 and len(gt_rows) == len(frame_rows):
        g = np.array([float(r[5]) for r in gt_rows], dtype=float)
        gd = np.diff(g)
        out["game_clock_dt"] = stats(gd)
        out["game_minus_clock_dt_ms"] = {
            "median": float(np.median(gd - d)) * 1000.0,
            "max_abs": float(np.max(np.abs(gd - d))) * 1000.0,
        }
    else:
        out["game_clock_dt"] = None
    return out


# ------------------------------------------------------------------ probes

def probe_order(dump: dict, rows: list, frame_rows: list) -> list[dict] | None:
    """Where in the frame the probe target's value changes. For each probe
    event: over frames k where the main sampler's value changes between frame k
    and k+1, the share of probe reads in frame k that already show the value of
    main frame k+1 (the tween wrote before that probe), the share that still
    show main frame k, and the median time of the probe after main frame k."""
    sampling = dump.get("sampling") if isinstance(dump.get("sampling"), dict) else {}
    probes = sampling.get("probes") or []
    target = sampling.get("probe_target") or {}
    if not probes or not target:
        return None
    tid, pidx = target.get("track"), target.get("prop")
    main: dict[int, Any] = {}
    cur = None
    changes: dict[int, Any] = {}
    for r in rows:
        if r[0] == "C" and r[3] == tid and r[4] == pidx:
            changes[int(r[1])] = r[5]
    ft = {}
    for r in frame_rows:
        f = int(r[1])
        if f in changes:
            cur = changes[f]
        main[f] = cur
        ft[f] = float(r[2])
    out = []
    for i, p in enumerate(probes, 1):
        prs = [r for r in rows if r[0] == "P" and r[3] == i]
        n_moving = n_next = n_same = 0
        lags = []
        for r in prs:
            f = int(r[1])
            if f in ft:
                lags.append(float(r[2]) - ft[f])
            if f in main and f + 1 in main and main[f] is not None and main[f] != main[f + 1]:
                n_moving += 1
                if r[5] == main[f + 1]:
                    n_next += 1
                elif r[5] == main[f]:
                    n_same += 1
        out.append({
            "event": p.get("name") if isinstance(p, dict) else str(p),
            "bound": p.get("bound") if isinstance(p, dict) else None,
            "reads": len(prs),
            "moving_frames": n_moving,
            "share_shows_next_main_value": n_next / n_moving if n_moving else None,
            "share_shows_same_main_value": n_same / n_moving if n_moving else None,
            "median_after_main_ms": float(np.median(lags)) * 1000.0 if lags else None,
        })
    return out


# ------------------------------------------------------------------ session

def session_timing(results: list[dict]) -> dict:
    """Session-level summary of the per-segment timing diagnostics."""
    out: dict[str, Any] = {"time_bases_used": {}}
    for base in TIME_BASES:
        taus = []
        vmax = []
        for s in results:
            for g in s.get("segments") or []:
                tb = (g.get("time_bases") or {}).get(base)
                if not tb:
                    continue
                al = tb.get("alignment")
                if al and al.get("tau_ms") is not None:
                    taus.append(al["tau_ms"])
                px = (tb.get("value_errors") or {}).get("px")
                if px:
                    vmax.append(px["max"])
        entry: dict[str, Any] = {"segments": len(taus)}
        if taus:
            a = np.array(taus)
            entry["alignment_tau_ms_median"] = float(np.median(a))
            ci = None
            if a.size >= 3:
                rng = np.random.default_rng(BOOTSTRAP_SEED)
                meds = np.median(a[rng.integers(0, a.size, size=(BOOTSTRAP_REPS, a.size))], axis=1)
                ci = [float(np.percentile(meds, 2.5)), float(np.percentile(meds, 97.5))]
            entry["alignment_tau_ms_median_ci95"] = ci
            entry["alignment_tau_ms_range"] = [float(a.min()), float(a.max())]
        if vmax:
            entry["value_px_max_median"] = float(np.median(vmax))
            entry["value_px_max_max"] = float(np.max(vmax))
        out[base] = entry
    for s in results:
        for g in s.get("segments") or []:
            if g.get("time_base"):
                out["time_bases_used"][g["time_base"]] = out["time_bases_used"].get(g["time_base"], 0) + 1
    dts = [s["frames"].get("variation", {}).get("clock_dt", {}).get("median_ms") for s in results]
    dts = [x for x in dts if x is not None]
    p95 = [s["frames"].get("variation", {}).get("clock_dt", {}).get("p95_ms") for s in results]
    p95 = [x for x in p95 if x is not None]
    out["frame_dt_ms"] = {
        "median_of_run_medians": float(np.median(dts)) if dts else None,
        "max_run_p95": float(max(p95)) if p95 else None,
    }
    return out


def isnum(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(float(x))
