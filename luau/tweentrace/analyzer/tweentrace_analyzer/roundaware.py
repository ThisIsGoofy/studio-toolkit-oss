"""Rounding-aware evaluation mode (opt-in, ``--eval-mode rounding-aware``).

Strict mode (the default) judges an integer UDim offset against the expected
continuous value rounded by the engine's verified rule, with the 0.5 px limit.
A recorded integer that differs by one step from that rounded value FAILS,
even when the expected value lies a few thousandths of a pixel from a rounding
boundary, where a microsecond of timing or a float32 rounding difference in the
engine decides which integer is stored.

This mode excuses such a frame ONLY when the engine's rounding could
legitimately have produced the recorded integer, given an uncertainty band u
around the expected value that is derived from measured quantities, never from
the failures:

    u = u_timing + u_float

    u_timing = max |v(e') - v(e)| over e' in [e - T, e + T]      (expected curve)
    T        = T_align + T_jitter + T_quantum                    (seconds)
      T_align   largest |bound| of the session's 95 % bootstrap CI of the
                frame_step alignment tau (median over segments); at least the
                CI half-width and it also covers a non-zero centre. Fallback
                when the session has fewer than 3 segments: the largest |bound|
                of the scored segments' own CIs.
      T_jitter  95th percentile, over the scenario run's frames, of
                |(S_k - S_(k-1)) - engine_dt_k|: os.clock frame time against the
                engine's own frame time. Both this mismatch and the error of an
                elapsed time S_(k-1) - S_p are differences of two per-frame
                sample offsets, so they share one distribution; its p95 bounds
                the per-frame elapsed error at the same 95 % level as T_align.
      T_quantum the os.clock resolution measured from the run's frame
                timestamps (the coarsest power-of-ten grid every timestamp lies
                on); an elapsed time is a difference of two quantised reads.
    u_float  = U32 * (2 |b-a| |w| + |v| + K_EASE |b-a| max(1, |w|) + 2 |dv/dalpha| alpha)
                float32 evaluation of v = a + (b-a) w with w = ease(alpha),
                alpha = elapsed / duration: unit roundoff U32 = 2^-24 per
                operation (subtraction, product, sum, the division for alpha),
                K_EASE = 8 roundoffs for the easing function itself (an
                assumption: a few float32 operations; Sine's 1 - cos near 0 is
                covered by the max(1, |w|) absolute term). a and b are integer
                offsets, exact in float32 below 2^24.

A frame's offset component is excused when, and only when, all hold:
  * the scenario is scored on the frame_step time base;
  * the rounding rule comes from the tween probe and the analyzer verified it
    (offset_probes.verified); otherwise this mode equals strict, including its
    NO_DATA / INCOMPLETE;
  * u < 0.5 px (a wider band would excuse any one-pixel error: not a rounding
    argument; such frames stay FAIL and are counted as band_too_wide);
  * the recorded integer g differs from Q(v) by exactly one step and lies in
    Q([v - u, v + u]), i.e. a rounding boundary lies within u of v.
A mismatch of more than one step is never excused. Raw (non-integer) errors and
every other check (start, end, stall, unit, deg, easing cross-check, overhead,
overflow, UIScale) are left exactly as in strict mode. The layout check accepts
origin + g only in a frame where the property value g itself was excused.
"""
from __future__ import annotations

import copy
import math
from typing import Any

import numpy as np

from .easing import DIRECTIONS, STYLES, ease

EVAL_MODES = ("strict", "rounding-aware")
U32 = 2.0 ** -24
K_EASE = 8.0
MAX_BAND_PX = 0.5
JITTER_QUANTILE = 95.0


# ------------------------------------------------------------------ measured inputs

def clock_quantum(frame_rows: list) -> tuple[float | None, str]:
    """The os.clock resolution: the coarsest power-of-ten grid (1 ms .. 1 ns)
    that every frame timestamp lies on (within 1 % of a step). Without one,
    the smallest positive step between frame timestamps (an upper bound)."""
    ts = np.array([float(r[2]) for r in frame_rows], dtype=float)
    if ts.size == 0:
        return None, "no_frames"
    for n in range(3, 10):
        q = 10.0 ** -n
        x = ts / q
        if np.all(np.abs(x - np.round(x)) <= 0.01):
            return q, "grid"
    d = np.diff(np.unique(ts))
    d = d[d > 0]
    return (float(d.min()), "min_step_upper_bound") if d.size else (None, "no_steps")


def frame_jitter(frame_rows: list) -> float | None:
    """p95 of |os.clock frame time - engine frame time| over the run's frames."""
    if len(frame_rows) < 3:
        return None
    t = np.array([float(r[2]) for r in frame_rows], dtype=float)
    eng = np.array([float(r[3]) for r in frame_rows[1:]], dtype=float)
    a = np.abs(np.diff(t) - eng)
    a = a[np.isfinite(a)]
    return float(np.percentile(a, JITTER_QUANTILE)) if a.size else None


def alignment_bound(timing: dict, results: list[dict]) -> tuple[float | None, str, list | None]:
    """T_align in seconds: the largest |bound| of the session's frame_step tau
    CI; fallback the largest |bound| over the segments' own CIs."""
    ci = ((timing or {}).get("frame_step") or {}).get("alignment_tau_ms_median_ci95")
    if ci:
        return max(abs(ci[0]), abs(ci[1])) / 1000.0, "session_tau_median_ci95", list(ci)
    bounds = []
    for s in results:
        for g in s.get("segments") or []:
            al = ((g.get("time_bases") or {}).get("frame_step") or {}).get("alignment") or {}
            if al.get("ci95_ms"):
                bounds.append(max(abs(al["ci95_ms"][0]), abs(al["ci95_ms"][1])))
    if bounds:
        return max(bounds) / 1000.0, "segment_tau_ci95_max", None
    return None, "none", None


# ------------------------------------------------------------------ per frame

def boundary_distance(rule: str, x: float) -> float:
    """Distance from x to the nearest value where the rule changes its integer."""
    if rule in ("round", "round_half_away", "round_half_even"):
        return abs(x - (math.floor(x) + 0.5))
    return min(x - math.floor(x), math.ceil(x) - x) if x != math.floor(x) else 0.0


def _value_at(frm: float, to: float, e: float, dur: float, style: str, direction: str) -> float:
    a = min(max(e / dur, 0.0), 1.0) if dur > 0 else 1.0
    return frm + (to - frm) * ease(a, style, direction)


def band(seg: dict, i: int, ev: float, e: float, alpha: float, w: float, T: float) -> dict:
    """u for one offset component of one frame, with its parts."""
    frm, to, dur = seg["frm"][i], seg["to"][i], seg["duration"]
    style, direction = seg["style"], seg["direction"]
    if style in STYLES and direction in DIRECTIONS:
        v0 = _value_at(frm, to, e, dur, style, direction)
        u_t = max(abs(_value_at(frm, to, e + k * T, dur, style, direction) - v0) for k in (-1.0, -0.5, 0.5, 1.0))
        h = 1e-6
        dva = abs((to - frm) * (ease(min(alpha + h, 1.0), style, direction) - ease(max(alpha - h, 0.0), style, direction))) / (min(alpha + h, 1.0) - max(alpha - h, 0.0))
    else:
        u_t, dva = math.inf, 0.0
    span = abs(to - frm)
    u_f = U32 * (2.0 * span * abs(w) + abs(ev) + K_EASE * span * max(1.0, abs(w)) + 2.0 * dva * alpha)
    return {"u": u_t + u_f, "u_timing": u_t, "u_float": u_f}


def _allowed(Q, ev: float, u: float) -> set[int]:
    q = int(Q(ev))
    lo, hi = int(Q(ev - u)), int(Q(ev + u))
    return {n for n in range(lo, hi + 1) if abs(n - q) <= 1}


# ------------------------------------------------------------------ one scenario

def _same(a: float | None, b: float | None) -> bool:
    return a is not None and b is not None and abs(a - b) <= 1e-12


def evaluate_scenario(res: dict, stash: dict, T_align: float | None, criteria: dict, rounders: dict, check_fn, combine_fn) -> dict:
    """Rounding-aware checks and verdict for one analysed scenario. Returns
    {"verdict", "checks", "status", "reason", "excused", "derivation"}; the
    strict checks in res are not modified."""
    checks = copy.deepcopy(res["checks"])
    out: dict[str, Any] = {"status": "applied", "reason": None, "excused": [], "unexplained": [], "band_too_wide": 0, "derivation": None}

    def done(status: str, reason: str | None) -> dict:
        out.update(status=status, reason=reason, checks=checks, verdict=combine_fn(checks))
        return out

    if criteria.get("offset_int_aware") is not True:
        return done("not_applicable", "offset_int_aware is false: there are no integer-aware checks")
    if stash.get("base") != "frame_step":
        return done("not_applicable", f"time base {stash.get('base')}: the band needs the frame_step base")
    if not stash.get("probe_verified"):
        return done("not_applicable", "no verified tween rounding rule (offset_probes.verified is not true): same as strict")
    if not stash.get("segments"):
        return done("not_applicable", "no integer offsets scored")
    t_jit, (t_q, q_src) = stash.get("t_jitter"), stash.get("t_quantum") or (None, "none")
    if T_align is None or t_jit is None or t_q is None:
        return done("not_applicable", "uncertainty not derivable (alignment CI, frame jitter or clock quantum missing)")
    T = T_align + t_jit + t_q
    out["derivation"] = {"T_align_ms": T_align * 1000.0, "T_jitter_ms": t_jit * 1000.0, "T_quantum_ms": t_q * 1000.0,
                         "T_quantum_source": q_src, "T_ms": T * 1000.0, "jitter_quantile": JITTER_QUANTILE,
                         "max_band_px": MAX_BAND_PX, "u32": U32, "k_ease": K_EASE}
    by_name = {c["name"]: c for c in checks}
    max_u = 0.0
    for sid, sg in stash["segments"].items():
        if sg["mode_src"] != "tween_probe" or sg["mode"] not in rounders:
            continue
        Q = rounders[sg["mode"]]
        excused_at: dict[tuple[int, int], int] = {}
        errs_strict, errs_ra = [], []
        for j, (f, t, rec, alpha, w) in enumerate(sg["frames"]):
            ev, qv, e = sg["exps"][j], sg["qexps"][j], sg["elapsed"][j]
            for i, u_ in enumerate(sg["units"]):
                if u_ == "bool":
                    continue
                g = rec[i]
                strict_err = abs(g - (qv[i] if u_ == "px" else ev[i]))
                if u_ != "px":
                    continue
                errs_strict.append(strict_err)
                if strict_err == 0 or i not in sg["offsets"]:
                    errs_ra.append(strict_err)
                    continue
                b = band(sg, i, ev[i], e, alpha, w, T)
                max_u = max(max_u, b["u"])
                if strict_err == 1.0 and b["u"] >= MAX_BAND_PX:
                    out["band_too_wide"] += 1
                if strict_err == 1.0 and b["u"] < MAX_BAND_PX and int(g) in _allowed(Q, ev[i], b["u"]):
                    errs_ra.append(0.0)
                    excused_at[(j, i)] = int(g)
                    out["excused"].append({
                        "check": f"{sid}.value_error_px", "frame": f, "t": t, "component": i, "recorded": g,
                        "expected": ev[i], "expected_rounded": qv[i], "rule": sg["mode"],
                        "distance_to_boundary_px": boundary_distance(sg["mode"], ev[i]),
                        "u_px": b["u"], "u_timing_px": b["u_timing"], "u_float_px": b["u_float"], "elapsed_s": e,
                    })
                else:
                    errs_ra.append(strict_err)
                    if strict_err >= 1.0:
                        out["unexplained"].append({
                            "check": f"{sid}.value_error_px", "frame": f, "t": t, "component": i, "recorded": g,
                            "expected": ev[i], "expected_rounded": qv[i], "step_error": strict_err,
                            "distance_to_boundary_px": boundary_distance(sg["mode"], ev[i]), "u_px": b["u"],
                            "why": "more than one step" if strict_err > 1.0 else ("band_too_wide" if b["u"] >= MAX_BAND_PX else "no rounding boundary within u"),
                        })
        c = by_name.get(f"{sid}.value_error_px")
        if c is not None and c["verdict"] != "NO_DATA" and errs_strict:
            if not _same(float(max(errs_strict)), c["measured"]):
                return done("not_applicable", f"{sid}: recomputed strict error {max(errs_strict)} differs from the strict check {c['measured']}")
            nc = check_fn(c["name"], float(max(errs_ra)), c["limit"])
            nc.update(eval_mode="rounding-aware", strict_measured=c["measured"], strict_verdict=c["verdict"],
                      excused_frames=sum(1 for k in excused_at))
            c.clear()
            c.update(nc)
        lay = sg.get("layout")
        c = by_name.get(f"{sid}.layout_error_px")
        if lay and c is not None and c["verdict"] != "NO_DATA":
            ox, oy = lay["origin"]
            l_strict, l_ra, l_exc = [], [], 0
            for j, cur in lay["frames"]:
                qv = sg["qexps"][j]
                ref = qv if lay["use_q"] else sg["exps"][j]
                es = max(abs(cur[0] - (ox + ref[1])), abs(cur[1] - (oy + ref[3])))
                l_strict.append(es)
                alt = list(ref)
                for i in (1, 3):
                    if (j, i) in excused_at:
                        alt[i] = float(excused_at[(j, i)])
                ea = max(abs(cur[0] - (ox + alt[1])), abs(cur[1] - (oy + alt[3])))
                if ea < es:
                    l_exc += 1
                    f, t = sg["frames"][j][0], sg["frames"][j][1]
                    out["excused"].append({"check": f"{sid}.layout_error_px", "frame": f, "t": t, "layout": list(cur),
                                           "follows_excused_property_value": [alt[1], alt[3]]})
                l_ra.append(min(ea, es))
            if not _same(float(max(l_strict)), c["measured"]):
                return done("not_applicable", f"{sid}: recomputed strict layout error {max(l_strict)} differs from the strict check {c['measured']}")
            nc = check_fn(c["name"], float(max(l_ra)), c["limit"])
            nc.update(eval_mode="rounding-aware", strict_measured=c["measured"], strict_verdict=c["verdict"], excused_frames=l_exc)
            c.clear()
            c.update(nc)
    out["derivation"]["max_u_px_mismatches"] = max_u
    return done("applied", None)


def apply(results: list[dict], timing: dict, criteria: dict, rounders: dict, check_fn, combine_fn) -> dict:
    """Adds the rounding-aware verdicts to every scenario result (popping the
    private per-frame stash) and returns the session-level block."""
    T_align, src, ci = alignment_bound(timing, results)
    total, changed, by = 0, [], {}
    for r in results:
        stash = r.pop("_ra", None) or {}
        ev = evaluate_scenario(r, stash, T_align, criteria, rounders, check_fn, combine_fn)
        strict_v, strict_checks = r["verdict"], r["checks"]
        r["checks_strict"] = strict_checks
        r["checks"] = ev.pop("checks")
        r["verdict"] = ev["verdict"]
        r["verdict_by_mode"] = {"strict": strict_v, "rounding-aware": ev.pop("verdict")}
        r["rounding_aware"] = ev
        n = sum(1 for x in ev["excused"] if x["check"].endswith(".value_error_px"))
        total += n
        if strict_v != r["verdict"]:
            changed.append({"scenario": r.get("scenario"), "strict": strict_v, "rounding-aware": r["verdict"]})
        by[r["verdict"]] = by.get(r["verdict"], 0) + 1
    return {"T_align_ms": None if T_align is None else T_align * 1000.0, "T_align_source": src, "alignment_ci95_ms": ci,
            "excused_value_frames": total, "verdict_changes": changed}
