"""Per-run analysis of TweenTrace dumps.

Everything here is MEASURED from the dump. Verdicts only compare measured
numbers with the owner's criteria (criteria.json); a check with no data is
NO_DATA and a criterion set to null is NOT_SET, and neither ever becomes PASS.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np

from .easing import DIRECTIONS, STYLES, ease
from .timebase import TIME_BASES, declared_time_base, fit_offset, frame_step_times, frame_variation, probe_order, session_timing, velocity

DEVICE_CLASSES = ("desktop-studio", "emulator", "physical")
DEFAULT_CRITERIA_PATH = Path(__file__).resolve().parent.parent / "criteria.json"
CRITERIA_KEYS = (
    "start_end_within_frames",
    "value_px",
    "value_unit",
    "value_deg",
    "uiscale_px",
    "overhead_callback_p95_ms",
    "overhead_frame_p95_delta_ms",
    "stall_max_frames",
)


class AnalysisError(Exception):
    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


# ------------------------------------------------------------------ helpers

# criteria schema: key -> (type, nullable). Numbers are non-negative.
CRITERIA_SCHEMA: dict[str, tuple[str, bool]] = {
    "start_end_within_frames": ("number", False),
    "value_px": ("number", False),
    "value_unit": ("number", False),
    "value_deg": ("number", False),
    "stall_max_frames": ("number", False),
    "uiscale_px": ("number", False),
    # owner-only thresholds: null is allowed (NOT_SET, never PASS)
    "overhead_callback_p95_ms": ("number", True),
    "overhead_frame_p95_delta_ms": ("number", True),
    "offset_int_aware": ("bool", False),
    "offset_rounding": ("rounding", False),
    "offset_rounding_require_probe": ("bool", False),
    "overflow_expected_groups": ("str_list", False),
    "easing_crosscheck_max": ("number", False),
    "easing_crosscheck_divergent_max": ("number", False),
    "owner_may_change": ("key_list", False),
}

# Easings whose analyzer formula is KNOWN to differ from the engine's TweenService:GetValue
# (first desktop Studio run, 2026-12-16: max |diff| Elastic InOut 0.133, Back InOut 0.066,
# Elastic Out 0.024, Elastic In 0.024; every other style/direction <= 2e-7). Their
# cross-check is judged against easing_crosscheck_divergent_max, all others against
# easing_crosscheck_max.
DIVERGENT_EASINGS = {("Elastic", "In"), ("Elastic", "Out"), ("Elastic", "InOut"), ("Back", "InOut")}


def validate_criteria(data: Any) -> dict:
    """Strict schema check: every key known and present, types right, nulls
    only where the schema allows them. Keys starting with '_' are comments."""
    if not isinstance(data, dict):
        raise AnalysisError("CRITERIA_INVALID", "criteria must be a JSON object")
    for k, v in data.items():
        if k.startswith("_"):
            if not isinstance(v, str):
                raise AnalysisError("CRITERIA_INVALID", f"comment key {k} must be a string")
            if k.startswith("_why_") and k[5:] not in CRITERIA_SCHEMA:
                raise AnalysisError("CRITERIA_INVALID", f"{k} explains an unknown criterion")
            continue
        if k not in CRITERIA_SCHEMA:
            raise AnalysisError("CRITERIA_INVALID", f"unknown criterion {k!r}")
    for k, (typ, nullable) in CRITERIA_SCHEMA.items():
        if k not in data:
            raise AnalysisError("CRITERIA_INVALID", f"criterion {k} is missing")
        v = data[k]
        if v is None:
            if not nullable:
                raise AnalysisError("CRITERIA_INVALID", f"criterion {k} must not be null")
            continue
        ok = {
            "number": isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0,
            "bool": isinstance(v, bool),
            "rounding": v in ROUNDING_MODES,
            "str_list": isinstance(v, list) and all(isinstance(x, str) for x in v),
            "key_list": isinstance(v, list) and all(isinstance(x, str) and x in CRITERIA_SCHEMA for x in v),
        }[typ]
        if not ok:
            raise AnalysisError("CRITERIA_INVALID", f"criterion {k} has the wrong type or value ({v!r}; expected {typ})")
    return data


def load_criteria(path: str | Path | None = None) -> dict:
    p = Path(path) if path is not None else DEFAULT_CRITERIA_PATH
    try:
        data = json.loads(Path(p).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AnalysisError("CRITERIA_UNREADABLE", f"cannot read criteria {p}: {exc}") from exc
    return validate_criteria(data)


def _f(x: Any) -> float | None:
    if x is None:
        return None
    return float(x)


def _pct(a: np.ndarray, q: float) -> float | None:
    return float(np.percentile(a, q)) if a.size else None


def _num(v: Any) -> float:
    """Value component to float; non-finite markers become nan."""
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return float(v)
    if v in ("NaN", "Infinity", "-Infinity"):
        return float(v.replace("Infinity", "inf"))
    raise AnalysisError("BAD_VALUE", f"unexpected value component {v!r}")


def _components(v: Any) -> list[float]:
    if isinstance(v, list):
        return [_num(x) for x in v]
    return [_num(v)]


def _units(kind: str, prop: str) -> list[str]:
    if kind == "udim2":
        return ["unit", "px", "unit", "px"]
    if kind == "udim":
        return ["unit", "px"]
    if kind == "vector2":
        return ["px", "px"]
    if kind == "color3":
        return ["unit", "unit", "unit"]
    if kind == "boolean":
        return ["bool"]
    if prop == "Rotation":
        return ["deg"]
    return ["unit"]


def _check(name: str, measured: float | None, limit: float | None, *, abs_value: bool = True) -> dict:
    if measured is None or (isinstance(measured, float) and math.isnan(measured)):
        verdict = "NO_DATA"
    elif limit is None:
        verdict = "NOT_SET"
    else:
        m = abs(measured) if abs_value else measured
        verdict = "PASS" if m <= limit else "FAIL"
    return {"name": name, "measured": measured, "limit": limit, "verdict": verdict}


def _combine(checks: list[dict]) -> str:
    vs = [c["verdict"] for c in checks]
    if "FAIL" in vs:
        return "FAIL"
    if "PASS" not in vs:
        return "NO_DATA"
    if all(v == "PASS" for v in vs):
        return "PASS"
    return "INCOMPLETE"


# ------------------------------------------------------------------ frames

def frame_stats(rows: list) -> dict:
    fr = [r for r in rows if r[0] == "F"]
    t = np.array([r[2] for r in fr], dtype=float)
    dt_engine = np.array([r[3] for r in fr], dtype=float)
    cb = np.array([r[4] for r in fr], dtype=float) if fr and len(fr[0]) > 4 else np.array([])
    d = np.diff(t) if t.size > 1 else np.array([])
    median = float(np.median(d)) if d.size else None
    gaps = []
    missing = 0
    if median and median > 0:
        for i in np.nonzero(d > 1.5 * median)[0]:
            g = float(d[i])
            gaps.append({"frame": int(fr[i + 1][1]), "t": float(t[i + 1]), "gap": g, "gap_frames": g / median})
            missing += max(0, int(round(g / median)) - 1)
    eng = dt_engine[1:] if dt_engine.size > 1 else np.array([])
    eng_median = float(np.median(eng)) if eng.size else None
    eng_gaps = int(np.count_nonzero(eng > 1.5 * eng_median)) if eng_median else 0
    return {
        "frames": int(t.size),
        "clock_dt": {
            "median": median,
            "mean": float(d.mean()) if d.size else None,
            "p95": _pct(d, 95),
            "p99": _pct(d, 99),
            "max": float(d.max()) if d.size else None,
        },
        "engine_dt": {"median": eng_median, "max": float(eng.max()) if eng.size else None, "gaps": eng_gaps},
        "clock_minus_engine_dt": {
            "mean": float((d - eng).mean()) if d.size and d.size == eng.size else None,
            "max_abs": float(np.abs(d - eng).max()) if d.size and d.size == eng.size else None,
        },
        "gaps": gaps,
        "gap_count": len(gaps),
        "missing_frames_estimate": missing,
        "callback_seconds": {
            "n": int(cb.size),
            "mean": float(cb.mean()) if cb.size else None,
            "p95": _pct(cb, 95),
            "max": float(cb.max()) if cb.size else None,
        },
        "_t": t,
        "_d": d,
    }



def _overhead_frame_dt(dump: dict) -> tuple[dict, str]:
    """Frame-time stats for overhead runs: the runner's minimal frame timer
    when the dump has one (always for overhead scenarios, also when the
    recorder is off), else the recorder's own frame rows."""
    ft = dump.get("frame_timer")
    if isinstance(ft, dict) and isinstance(ft.get("t"), list) and len(ft["t"]) > 1:
        dts = ft.get("dt") if isinstance(ft.get("dt"), list) and len(ft.get("dt")) == len(ft["t"]) else [0.0] * len(ft["t"])
        fake = [["F", i + 1, float(t), float(dt), 0.0] for i, (t, dt) in enumerate(zip(ft["t"], dts))]
        st = frame_stats(fake)
        return st["clock_dt"], "frame_timer"
    return frame_stats(dump.get("rows") or [])["clock_dt"], "recorder_frames"


# ------------------------------------------------------------------ per frame

def _half_even(x: float) -> int:
    f = math.floor(x)
    d = x - f
    if d != 0.5:
        return f + 1 if d > 0.5 else f
    return f if f % 2 == 0 else f + 1


_ROUNDERS = {
    "round": lambda x: math.floor(x + 0.5),
    "round_half_away": lambda x: math.floor(x + 0.5) if x >= 0 else -math.floor(-x + 0.5),
    "round_half_even": _half_even,
    "floor": math.floor,
    "ceil": math.ceil,
    "trunc": math.trunc,
}
ROUNDING_MODES = ("auto", *_ROUNDERS)


# The runner's frame_step alpha must equal the analyzer's own (same doubles,
# same arithmetic); otherwise its eased value is not used for that frame.
ALPHA_AGREE = 1e-9


# ------------------------------------------------------------------ rounding rule of tween-written offsets

# Same constants as RunnerCore.TWEEN_PROBE (v2). The analyzer classifies the
# probe's raw readings itself and uses the runner's rule only when both agree.
TWEEN_RULES = ("round", "floor", "ceil", "trunc")
TWEEN_PROBE_TIME_MARGIN = 0.002
TWEEN_PROBE_PX_MARGIN = 0.05
TWEEN_PROBE_MIN_READINGS = 20
TWEEN_PROBE_MIN_REFUTING = 3


def classify_tween_probe(tp: dict) -> dict:
    """Python twin of RunnerCore.classifyTweenProbe for a v2 probe
    ({targets, duration, readings = [[frame_step elapsed, v1, v2, ...], ...]})."""
    res: dict[str, Any] = {"mode": "unknown", "reason": None, "readings": 0, "counted": 0, "moved": 0,
                           "matches": {n: 0 for n in TWEEN_RULES}, "refuting": {n: 0 for n in TWEEN_RULES}}
    targets, dur, readings = tp.get("targets"), tp.get("duration"), tp.get("readings")
    if not isinstance(readings, list):
        readings = []
    res["readings"] = len(readings)
    if not isinstance(targets, list) or not isinstance(dur, (int, float)) or isinstance(dur, bool) or dur <= 0 or not readings:
        res["reason"] = "no_readings"
        return res

    def x(target: float, e: float) -> float:
        return target * min(max(e / dur, 0.0), 1.0)

    for r in readings:
        if not isinstance(r, list) or not r or not isinstance(r[0], (int, float)):
            continue
        e = float(r[0])
        for i, target in enumerate(targets):
            v = r[i + 1] if i + 1 < len(r) else None
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                continue
            if not float(v).is_integer():
                res["mode"], res["reason"] = "none", "fractional value read"
                return res
            if v != 0:
                res["moved"] += 1
            a, b = x(target, e - TWEEN_PROBE_TIME_MARGIN), x(target, e + TWEEN_PROBE_TIME_MARGIN)
            lo, hi = min(a, b) - TWEEN_PROBE_PX_MARGIN, max(a, b) + TWEEN_PROBE_PX_MARGIN
            if any(_ROUNDERS[n](lo) != _ROUNDERS[n](hi) for n in TWEEN_RULES):
                continue
            res["counted"] += 1
            xe = x(target, e)
            for n in TWEEN_RULES:
                res["matches" if _ROUNDERS[n](xe) == v else "refuting"][n] += 1
    if res["moved"] == 0:
        res["mode"], res["reason"] = "not_moving", "no reading left the start value"
        return res
    if res["counted"] < TWEEN_PROBE_MIN_READINGS:
        res["reason"] = "too_few_readings"
        return res
    fits = [n for n in TWEEN_RULES if res["refuting"][n] == 0]
    if not fits:
        res["reason"] = "no_rule_fits_every_reading"
    elif len(fits) > 1:
        res["reason"] = "ambiguous"
    elif any(res["refuting"][n] < TWEEN_PROBE_MIN_REFUTING for n in TWEEN_RULES if n != fits[0]):
        res["reason"] = "not_discriminating"
    else:
        res["mode"] = fits[0]
    return res


def _legacy_pairs_summary(tp: dict) -> dict | None:
    """v1 probe ({pairs = [[x_high, read, x_low], ...]}): how many reads left
    the start value 0 while the expected value was at least half a pixel away."""
    pairs = tp.get("pairs")
    if not isinstance(pairs, list) or not pairs:
        return None
    ok = [p for p in pairs if isinstance(p, list) and len(p) >= 3 and all(isinstance(v, (int, float)) for v in p[:3])]
    return {"format": "v1_pairs", "reads": len(ok), "reads_moved": sum(1 for p in ok if p[1] != 0),
            "reads_expected_to_move": sum(1 for p in ok if min(abs(p[0]), abs(p[2])) >= 0.5)}


def rounding_rule(meta: dict) -> tuple[str | None, str | None, dict]:
    """The engine's rounding rule for offsets a TWEEN writes, from the dump's
    meta: (rule, source, info). Only the tween probe is a source. The
    constructor probe (meta.offset_probe, UDim2.new) measures a different code
    path (trunc where tweens round to nearest, measured 2026-12-16), so it is
    reported but never used for tween values. A v2 probe is used only when the
    analyzer's own classification of its raw readings gives the same rule."""
    probe = meta.get("offset_probe") if isinstance(meta.get("offset_probe"), dict) else {}
    tp = meta.get("tween_offset_probe") if isinstance(meta.get("tween_offset_probe"), dict) else {}
    info: dict[str, Any] = {"constructor": probe.get("mode"), "tween": tp.get("mode") if tp else None, "used": None}
    if not tp:
        info["reason"] = "no tween probe in the dump (the constructor probe measures a different code path)"
        return None, None, info
    if isinstance(tp.get("readings"), list):
        own = classify_tween_probe(tp)
        info["tween_version"] = tp.get("version")
        info["analyzer_classification"] = {k: own[k] for k in ("mode", "reason", "readings", "counted", "moved", "refuting")}
        if tp.get("mode") in TWEEN_RULES and own["mode"] == tp.get("mode"):
            info["used"], info["verified"] = "tween_probe", True
            return tp["mode"], "tween_probe", info
        info["verified"] = False
        info["reason"] = f"tween probe gave {tp.get('mode')!r}, analyzer's classification of its readings {own['mode']!r}"
        return None, None, info
    legacy = _legacy_pairs_summary(tp)
    if legacy is not None:
        info["legacy"] = legacy
    if tp.get("mode") in _ROUNDERS:
        # an older probe without raw readings: the runner's decision, unverified
        info["used"], info["verified"] = "tween_probe", False
        return tp["mode"], "tween_probe", info
    info["reason"] = f"tween probe gave {tp.get('mode')!r}"
    if legacy is not None and legacy["reads_moved"] == 0:
        info["reason"] += f": none of its {legacy['reads']} reads left the start value (the probe tween never moved)"
    return None, None, info


def _score_frames(seg: dict, kind: str, frame_rows: list, key_changes: list, exp_frames: dict, win_end: float, criteria: dict, probe_mode: str | None = None,
                  alphas: dict | None = None, probe_src: str = "probe") -> dict:
    """Scores a tween at EVERY rendered frame of its window, not only at
    change rows: the recorder writes change-only rows, so between rows the
    last recorded value carries forward.

    alphas=None: play_clock time base (alpha from play_t and the sample time;
    exp_frames = the runner's expected_frames). alphas={frame: (elapsed, alpha)}:
    that time base (frame_step; exp_frames = expected_frames_frame_step), the
    runner's eased value used only where its alpha equals the analyzer's."""
    play = float(seg["play_t"])
    delay = float(seg.get("delay") or 0.0)
    dur = float(seg["duration"])
    stop = seg.get("cancel_t") if seg.get("cancel_t") is not None else seg.get("superseded_t")
    frm, to = _components(seg["from"]), _components(seg["to"])
    units = _units(kind, seg["property"])
    offsets = [i for i, u in enumerate(units) if u == "px"] if kind in ("udim2", "udim") else []
    tol = {"px": criteria.get("value_px"), "unit": criteria.get("value_unit"), "deg": criteria.get("value_deg")}

    window = [r for r in frame_rows if play < r[2] <= win_end]
    out: dict[str, Any] = {"errs": {}, "aware_start_t": None, "aware_end_t": None, "result": {"frames_scored": 0}}
    if not window:
        return out

    # recorded value per frame, carried forward from the last change row; a
    # frame before any recorded value for this property is unknown (skipped)
    p, cur = 0, None
    seq = []  # (frame, t, recorded, alpha, eased, source)
    first_frame = window[0][1]
    while p < len(key_changes) and key_changes[p][3] < first_frame:
        cur = _components(key_changes[p][2])
        p += 1
    prev_rec = list(cur) if cur is not None else None
    unknown = 0
    alpha_mismatch = 0
    for r in window:
        f, t = r[1], r[2]
        while p < len(key_changes) and key_changes[p][3] <= f:
            cur = _components(key_changes[p][2])
            p += 1
        if cur is None:
            unknown += 1
            continue
        e = exp_frames.get((seg["id"], f))
        if alphas is not None:
            if f not in alphas:
                unknown += 1
                continue
            alpha = alphas[f][1]
            if e is not None and abs(e[0] - alpha) <= ALPHA_AGREE:
                seq.append((f, t, list(cur), alpha, e[1], "engine"))
            else:
                alpha_mismatch += e is not None
                seq.append((f, t, list(cur), alpha, ease(alpha, seg["style"], seg["direction"]), "analyzer"))
            continue
        tt = min(t, float(stop)) if stop is not None else t
        alpha = min(max((tt - play - delay) / dur, 0.0), 1.0)
        if e is not None:
            seq.append((f, t, list(cur), e[0], e[1], "engine"))
        else:
            seq.append((f, t, list(cur), alpha, ease(alpha, seg["style"], seg["direction"]), "analyzer"))
    out["result"]["frames_unknown"] = unknown
    if alphas is not None:
        out["result"]["runner_alpha_mismatches"] = alpha_mismatch
    if not seq:
        return out
    if prev_rec is None:
        prev_rec = seq[0][2]

    def lerp(w: float) -> list[float]:
        return [x + (y - x) * w for x, y in zip(frm, to)]

    exps = [lerp(s[4]) for s in seq]
    n_engine = sum(1 for s in seq if s[5] == "engine")
    cross = [abs(s[4] - ease(s[3], seg["style"], seg["direction"])) for s in seq if s[5] == "engine" and seg["style"] in STYLES and seg["direction"] in DIRECTIONS]

    # integer UDim offsets: rounding mode, configured or inferred from the data
    # Precedence: an explicit criteria mode, then the runner's tween probe
    # (meta.tween_offset_probe, see rounding_rule), then inference from the
    # recorded frames, always flagged as inferred.
    # Inference is a last resort: with a timing error it can pick the rule
    # that best hides that error.
    mode, match, mode_src = None, None, None
    if offsets and all(float(s[2][i]).is_integer() for s in seq for i in offsets):
        want = criteria.get("offset_rounding", "auto")
        if want in _ROUNDERS:
            mode, mode_src = want, "criteria"
        elif probe_mode in _ROUNDERS:
            mode, mode_src = probe_mode, probe_src
        else:
            mode_src = "inferred"
            if criteria.get("offset_rounding_require_probe") is True:
                mode_src = "inferred_not_trusted"
            best = -1
            for name, fn in _ROUNDERS.items():
                hits = sum(1 for s, ev in zip(seq, exps) if all(s[2][i] == fn(ev[i]) for i in offsets))
                if hits > best:
                    best, mode = hits, name
        fn = _ROUNDERS[mode]
        match = sum(1 for s, ev in zip(seq, exps) if all(s[2][i] == fn(ev[i]) for i in offsets)) / len(seq)

    def quant(v: list[float]) -> list[float]:
        if mode is None:
            return list(v)
        q = list(v)
        for i in offsets:
            q[i] = float(_ROUNDERS[mode](v[i]))
        return q

    # without a trusted rounding rule the integer-aware numbers are not produced
    trusted = mode is None or mode_src != "inferred_not_trusted"
    qexps = [quant(ev) for ev in exps]
    errs: dict[str, list[float]] = {}
    for s, ev, qv in zip(seq, exps, qexps):
        for ci, u in enumerate(units):
            if u == "bool":
                continue
            g = s[2][ci]
            errs.setdefault(u, []).append(abs(g - ev[ci]))
            if u == "px" and trusted:
                errs.setdefault("px_int_aware", []).append(abs(g - qv[ci]))

    # stall: longest run of frames with no recorded change while the expected
    # value had moved by more than the tolerance since the run began. A
    # virtual frame before the window (recorded value then, expected = from)
    # makes a late start count too.
    use_q = criteria.get("offset_int_aware") is True and mode is not None and trusted
    ref = qexps if use_q else exps
    recs = [prev_rec] + [s[2] for s in seq]
    expv = [quant(frm) if use_q else list(frm)] + ref

    def moved(a: list[float], b: list[float]) -> bool:
        for ci, u in enumerate(units):
            if u == "bool":
                continue
            lim = tol.get(u) or 0.0
            if abs(a[ci] - b[ci]) > lim:
                return True
        return False

    # A frame in which both the recorded and the expected value are at the
    # tween's final value is not a stall: the tween is over (stream tt-probe:
    # on the frame_step base, with the wrong rounding rule, the expected last
    # step landed one frame after the recorded one and every frame after it,
    # 23 to 54, counted as a stall).
    fin = quant(to) if use_q else list(to)
    stall, stall_t, run_start, moved_at = 0, None, 0, None
    for k in range(1, len(recs)):
        if recs[k] == recs[k - 1] and not moved(recs[k], fin) and not moved(expv[k], fin):
            run_start, moved_at = k, None
        elif recs[k] == recs[k - 1]:
            if moved_at is None and moved(expv[k], expv[run_start]):
                moved_at = k
            if moved_at is not None and k - moved_at + 1 > stall:
                stall, stall_t = k - moved_at + 1, seq[moved_at - 1][1]
        else:
            run_start, moved_at = k, None

    # quantisation-aware expected times of the first and last visible step
    q0 = quant(frm)
    aware_start = next((s[1] for s, qv in zip(seq, qexps) if qv != q0), None)
    aware_end = None
    prev = q0
    for s, qv in zip(seq, qexps):
        if qv != prev:
            aware_end = s[1]
        prev = qv

    if not trusted:
        aware_start = aware_end = None
    out["seq"], out["exps"], out["qexps"], out["mode"], out["trusted"] = seq, exps, qexps, mode, trusted
    out["mode_src"], out["offsets"] = mode_src, offsets
    # frame_step elapsed seconds per scored frame (rounding-aware mode only)
    out["elapsed"] = [alphas[s[0]][0] for s in seq] if alphas is not None else None
    out["frm"], out["to"], out["units"] = frm, to, units
    out["errs"] = errs
    out["aware_start_t"] = aware_start
    out["aware_end_t"] = aware_end
    out["result"] = {
        "frames_scored": len(seq),
        "frames_unknown": unknown,
        "value_error_source": "engine" if n_engine == len(seq) else ("analyzer_easing" if n_engine == 0 else "mixed"),
        "frames_engine_expected": n_engine,
        "value_errors": {u: {"max": float(np.max(v)), "mean": float(np.mean(v)), "n": len(v)} for u, v in errs.items()},
        "offset_rounding": mode,
        "offset_rounding_source": mode_src,
        "offset_rounding_match": match,
        "stall_frames": stall,
        "stall_start_t": stall_t,
        "aware_start_expected_t": aware_start,
        "aware_end_expected_t": aware_end,
    }
    if alphas is not None:
        out["result"]["runner_alpha_mismatches"] = alpha_mismatch
    if cross:
        out["result"]["easing_crosscheck_max_diff"] = float(max(cross))
    out["cross"] = float(max(cross)) if cross else None
    return out


# ------------------------------------------------------------------ time bases

def _base_summary(seg: dict, sc: dict) -> dict:
    """Value errors, alignment diagnostic and rounding-boundary count of one
    segment on one time base (reported for every base, verdict or not)."""
    r = sc.get("result") or {}
    out: dict[str, Any] = {
        "frames_scored": r.get("frames_scored", 0),
        "value_error_source": r.get("value_error_source"),
        "value_errors": r.get("value_errors"),
        "stall_frames": r.get("stall_frames"),
        "aware_start_expected_t": r.get("aware_start_expected_t"),
        "aware_end_expected_t": r.get("aware_end_expected_t"),
    }
    if "runner_alpha_mismatches" in r:
        out["runner_alpha_mismatches"] = r["runner_alpha_mismatches"]
    seq, exps, qexps = sc.get("seq") or [], sc.get("exps") or [], sc.get("qexps") or []
    frm, to, units = sc.get("frm") or [], sc.get("to") or [], sc.get("units") or []
    moving_comps = [i for i, u in enumerate(units) if u != "bool" and i < len(frm) and frm[i] != to[i]]
    samples = []
    prev_alpha = None
    for s_, ev in zip(seq, exps):
        alpha = s_[3]
        moving = prev_alpha is not None and alpha != prev_alpha and 0.0 < alpha < 1.0
        prev_alpha = alpha
        if seg["style"] not in STYLES or seg["direction"] not in DIRECTIONS:
            continue
        vel = velocity(seg, alpha, ease, frm, to, moving)
        for i in moving_comps:
            samples.append((vel[i], s_[2][i] - ev[i]))
    out["alignment"] = fit_offset(samples)
    # integer offsets that miss the rounded expected value by one step while
    # the expected value lies within 0.1 px of a rounding boundary: a timing
    # or float difference of microseconds flips them (reported, not excused)
    if sc.get("mode") is not None and sc.get("trusted"):
        near = 0
        for s_, ev, qv in zip(seq, exps, qexps):
            for i, u in enumerate(units):
                if u == "px" and abs(s_[2][i] - qv[i]) >= 1 and abs(abs(ev[i] - math.floor(ev[i])) - 0.5) < 0.1:
                    near += 1
        out["int_mismatches_near_rounding_boundary"] = near
    return out


ABS_OF = {"Position": "AbsolutePosition", "Size": "AbsoluteSize"}


def _layout(seg: dict, tr: dict, kind: str, sc: dict, changes: dict, play: float, meta_checks: dict, int_aware: bool) -> dict | None:
    """Rendered-layout accuracy: the engine's laid-out Absolute* value against
    the expected offsets of the same time base, for a UDim2 Position/Size
    tween whose scale parts do not move, with no UIScale check on the object.
    origin = Absolute* minus the offsets at the last recorded value at or
    before Play(), so it uses no tween frame. Absolute* is the layout engine's
    result, not pixels captured from the screen."""
    abs_prop = ABS_OF.get(seg["property"])
    if kind != "udim2" or abs_prop is None or abs_prop not in tr["props"]:
        return None
    if meta_checks.get("absScaleOf"):
        return {"skipped": "object has a UIScale check (uiscale_abs_size_px)"}
    frm, to = _components(seg["from"]), _components(seg["to"])
    if frm[0] != to[0] or frm[2] != to[2]:
        return {"skipped": "scale components move"}
    seq = sc.get("seq") or []
    if not seq:
        return None
    pidx = tr["props"].index(seg["property"]) + 1
    aidx = tr["props"].index(abs_prop) + 1
    pch = changes.get((tr["id"], pidx), [])
    ach = changes.get((tr["id"], aidx), [])
    p_at = next((c[2] for c in reversed(pch) if c[1] <= play), None)
    a_at = next((c[2] for c in reversed(ach) if c[1] <= play), None)
    if p_at is None or a_at is None:
        return {"skipped": "no value before Play()"}
    p_at, a_at = _components(p_at), _components(a_at)
    origin = (a_at[0] - p_at[1], a_at[1] - p_at[3])
    use_q = int_aware and sc.get("mode") is not None and sc.get("trusted")
    exps, qexps = sc.get("exps") or [], sc.get("qexps") or []
    k, cur = 0, None
    errs, raw, follow = [], [], []
    frames_cur = []  # (index into seq, laid-out value): rounding-aware mode only
    for j, (s_, ev, qv) in enumerate(zip(seq, exps, qexps)):
        f = s_[0]
        while k < len(ach) and ach[k][3] <= f:
            cur = _components(ach[k][2])
            k += 1
        if cur is None:
            continue
        ref = qv if use_q else ev
        frames_cur.append((j, list(cur)))
        errs.append(max(abs(cur[0] - (origin[0] + ref[1])), abs(cur[1] - (origin[1] + ref[3]))))
        raw.append(max(abs(cur[0] - (origin[0] + ev[1])), abs(cur[1] - (origin[1] + ev[3]))))
        follow.append(max(abs(cur[0] - (origin[0] + s_[2][1])), abs(cur[1] - (origin[1] + s_[2][3]))))
    if not errs:
        return None
    # integer offsets under the integer-aware rule but no trusted rounding
    # rule (no usable tween probe): the same NO_DATA as value_error_px; the
    # raw numbers are reported, not judged
    no_rule = int_aware and sc.get("mode") is not None and not sc.get("trusted")
    return {
        "absolute_property": abs_prop,
        "origin": list(origin),
        "int_aware": bool(use_q),
        "frames": len(errs),
        "layout_error_px": None if no_rule else {"max": float(max(errs)), "mean": float(np.mean(errs))},
        "layout_error_px_raw": {"max": float(max(raw)), "mean": float(np.mean(raw))},
        # does the laid-out value follow the property in the same sampled frame?
        "layout_minus_property_max_px": float(max(follow)),
        "_frames": {"origin": list(origin), "use_q": bool(use_q), "frames": frames_cur},
    }


# ------------------------------------------------------------------ one run

def analyze_dump(dump: dict, criteria: dict, all_dumps: list[dict] | None = None, time_base: str = "auto", keep_frames: bool = False) -> dict:
    """time_base: "auto" (the dump's declared expected_time_base; v0 dumps
    declare none and use play_clock), "frame_step" or "play_clock". Every
    segment reports BOTH bases under time_bases; the checks use the selected
    one. keep_frames: leave the per-frame data the rounding-aware mode needs
    under the private key "_ra" (analyze_dumps pops it); strict results are
    the same either way."""
    if time_base not in ("auto", *TIME_BASES):
        raise AnalysisError("ARGUMENT_INVALID", f"time_base must be auto, frame_step or play_clock, got {time_base!r}")
    base = declared_time_base(dump) if time_base == "auto" else time_base
    meta = dump.get("meta") or {}
    if isinstance(meta, list):  # an empty Luau table encodes as []
        meta = {}
    all_rows = dump.get("rows") or []
    # the frame at overflow_frame may be partially recorded: it and anything
    # after it are left out of every timing/value result
    ovf = dump.get("overflow_frame") if dump.get("overflow") else None
    rows = [r for r in all_rows if ovf is None or r[1] < ovf]
    group = meta.get("group") or str(meta.get("scenario", "")).split(".")[0]
    fs = frame_stats(rows)
    fs["variation"] = frame_variation([r for r in rows if r[0] == "F"])
    median = fs["clock_dt"]["median"]
    tvec, dvec = fs.pop("_t"), fs.pop("_d")
    warnings: list[dict] = []

    tracks = {tr["id"]: tr for tr in dump.get("tracks") or []}
    by_name = {tr["name"]: tr for tr in tracks.values()}
    changes: dict[tuple[int, int], list[tuple[int, float, Any]]] = {}
    marks, gone = [], []
    for idx, r in enumerate(rows, 1):
        kind = r[0]
        if kind == "C":
            changes.setdefault((r[3], r[4]), []).append((idx, r[2], r[5], r[1]))
        elif kind == "M":
            marks.append({"frame": r[1], "t": r[2], "label": r[3]})
        elif kind == "G":
            gone.append({"frame": r[1], "t": r[2], "track": r[3], "reason": r[4]})
    # engine-expected easing per rendered frame: {(seg_id, frame): (alpha, eased)}
    # The tween probe measures the rounding of values a TWEEN writes; the
    # constructor probe (offset_probe) measures UDim2.new, a different path,
    # and is never used for tween values. Without a usable tween probe the
    # rule is inferred from the frames and flagged (offset_rounding_source
    # "inferred" / "inferred_not_trusted"); with offset_rounding_require_probe
    # the integer-aware checks are then NO_DATA, never a PASS.
    probe_mode, probe_src, probe_info = rounding_rule(meta)
    exp_frames: dict[tuple[str, int], tuple[float, float]] = {}
    for e in dump.get("expected_frames") or []:
        exp_frames[(e[0], int(e[1]))] = (float(e[3]), float(e[4]))
    exp_fs: dict[tuple[str, int], tuple[float, float]] = {}
    for e in dump.get("expected_frames_frame_step") or []:
        exp_fs[(e[0], int(e[1]))] = (float(e[3]), float(e[4]))
    meta_checks = meta.get("checks") if isinstance(meta.get("checks"), dict) else {}

    checks: list[dict] = []
    frames_tol = criteria.get("start_end_within_frames")
    time_limit = frames_tol * median if (frames_tol is not None and median) else None
    unit_limits = {"px": criteria.get("value_px"), "unit": criteria.get("value_unit"), "deg": criteria.get("value_deg")}
    int_aware = criteria.get("offset_int_aware") is True
    frame_rows = [r for r in rows if r[0] == "F"]
    prev_t = {int(b[1]): float(a[2]) for a, b in zip(frame_rows, frame_rows[1:])}

    # ---- tween segments
    segs_out = []
    ra_segs: dict[str, dict] = {}
    segments = dump.get("tweens") or []
    for seg in segments:
        res: dict[str, Any] = {"id": seg["id"], "object": seg["object"], "property": seg["property"], "style": seg["style"], "direction": seg["direction"], "duration": seg["duration"], "delay": seg["delay"]}
        tr = by_name.get(seg["object"])
        if tr is None or seg["property"] not in tr["props"]:
            res["tracked"] = False
            segs_out.append(res)
            continue
        pidx = tr["props"].index(seg["property"]) + 1
        kind = tr["kinds"][pidx - 1]
        later = [s["play_t"] for s in segments if s is not seg and s["object"] == seg["object"] and s["property"] == seg["property"] and s["play_t"] > seg["play_t"]]
        win_end = min(later) if later else math.inf
        play = float(seg["play_t"])
        delay = float(seg.get("delay") or 0.0)
        key_changes = changes.get((tr["id"], pidx), [])
        if base == "frame_step":
            # on the frame_step base the value sampled in frame k belongs to
            # the previous frame's time, so a change is attributed to the
            # segment by that time (a superseded tween's last step is sampled
            # one frame after the next Play())
            win = [c for c in key_changes if c[3] in prev_t and play < prev_t[c[3]] <= win_end]
        else:
            win = [c for c in key_changes if play < c[1] <= win_end]
        start_expected = play + delay
        end_expected = start_expected + float(seg["duration"])
        expected_src = "play_t"
        if base == "frame_step":
            # on the frame_step base the first frame that can show movement is
            # the first whose elapsed time is above 0, and the end is the first
            # frame whose PREVIOUS step reached the duration (alpha 1)
            t_of = {int(r[1]): float(r[2]) for r in frame_rows}
            fsa = frame_step_times(frame_rows, seg, win_end)
            mv = [t_of[f] for f in sorted(fsa) if fsa[f][1] > 0.0]
            done = [t_of[f] for f in sorted(fsa) if fsa[f][1] >= 1.0]
            if mv:
                start_expected, expected_src = mv[0], "frame_step"
            end_expected = done[0] if done and mv else math.inf
        repeating = (seg.get("repeat_count") or 0) != 0
        completed = not repeating and seg.get("cancel_t") is None and seg.get("superseded_t") is None
        res.update({"tracked": True, "play_t": play, "start_expected": start_expected, "start_expected_source": expected_src, "changes": len(win)})
        if win:
            first_t, last_t = win[0][1], win[-1][1]
            res["first_change_t"] = first_t
            res["last_change_t"] = last_t
            res["start_error"] = first_t - start_expected
            in_win = (tvec[1:] >= start_expected) & (tvec[1:] <= last_t) if tvec.size > 1 else np.array([], dtype=bool)
            res["t_resolution"] = float(max(dvec[in_win].max() if in_win.any() else 0.0, median or 0.0))
            if completed:
                res["end_expected"] = end_expected if math.isfinite(end_expected) else None
                res["end_error"] = last_t - end_expected if math.isfinite(end_expected) else None
            elif seg.get("cancel_t") is not None:
                res["cancel_t"] = seg["cancel_t"]
                res["last_change_after_cancel"] = last_t - float(seg["cancel_t"])
            elif seg.get("superseded_t") is not None:
                res["superseded_t"] = seg["superseded_t"]

        per_frame = None
        if seg.get("expect") and not repeating:
            scored = {}
            fs_alphas = frame_step_times(frame_rows, seg, win_end)
            for b in TIME_BASES:
                if b == "frame_step":
                    scored[b] = _score_frames(seg, kind, frame_rows, key_changes, exp_fs, win_end, criteria, probe_mode, alphas=fs_alphas, probe_src=probe_src)
                else:
                    scored[b] = _score_frames(seg, kind, frame_rows, key_changes, exp_frames, win_end, criteria, probe_mode, probe_src=probe_src)
            per_frame = scored[base]
            res.update(per_frame["result"])
            res["time_base"] = base
            res["time_bases"] = {b: _base_summary(seg, scored[b]) for b in TIME_BASES}
            # independent clock reference: the same rule on the engine's game
            # clock (6th frame column) instead of os.clock
            if frame_rows and all(len(r) > 5 and isinstance(r[5], (int, float)) and not isinstance(r[5], bool) for r in frame_rows):
                gt_alphas = frame_step_times(frame_rows, seg, win_end, col=5)
                diffs = [abs(gt_alphas[f][0] - fs_alphas[f][0]) for f in fs_alphas if f in gt_alphas]
                res["time_bases"]["frame_step"]["game_clock_elapsed_max_diff_ms"] = max(diffs) * 1000.0 if diffs else None
            lay = _layout(seg, tr, kind, per_frame, changes, play, meta_checks, int_aware)
            lay_frames = lay.pop("_frames", None) if lay is not None else None
            if lay is not None:
                res["layout"] = lay
            if keep_frames and per_frame.get("seq") and per_frame.get("mode") is not None and per_frame.get("elapsed") is not None:
                ra_segs[seg["id"]] = {
                    "frames": [(s_[0], s_[1], s_[2], s_[3], s_[4]) for s_ in per_frame["seq"]],
                    "exps": per_frame["exps"], "qexps": per_frame["qexps"], "elapsed": per_frame["elapsed"],
                    "units": per_frame["units"], "offsets": per_frame["offsets"], "mode": per_frame["mode"],
                    "mode_src": per_frame["mode_src"], "frm": per_frame["frm"], "to": per_frame["to"],
                    "duration": float(seg["duration"]), "style": seg["style"], "direction": seg["direction"],
                    "layout": lay_frames if lay is not None and lay.get("layout_error_px") is not None else None,
                }
            if win and per_frame["aware_start_t"] is not None:
                res["start_error_aware"] = win[0][1] - per_frame["aware_start_t"]
            if win and completed and per_frame["aware_end_t"] is not None:
                res["end_error_aware"] = win[-1][1] - per_frame["aware_end_t"]

        if not repeating:
            sk, ek = ("start_error_aware", "end_error_aware") if int_aware else ("start_error", "end_error")
            checks.append(_check(f"{seg['id']}.start_error", res.get(sk), time_limit))
            if completed:
                checks.append(_check(f"{seg['id']}.end_error", res.get(ek), time_limit))

        if per_frame is not None:
            # Security fix F2: the engine's own eased values (expected_frames) must agree with
            # the declared style/direction. A dump whose expected_frames disagree with the
            # tween it claims (e.g. a Linear tween declared Quad/Out) FAILS here instead of
            # being scored against its own forged expectation.
            if per_frame.get("cross") is not None:
                divergent = (seg["style"], seg["direction"]) in DIVERGENT_EASINGS
                lim = criteria.get("easing_crosscheck_divergent_max" if divergent else "easing_crosscheck_max")
                checks.append(_check(f"{seg['id']}.easing_crosscheck", per_frame["cross"], lim))
            errs = per_frame["errs"]
            if not errs:
                checks.append(_check(f"{seg['id']}.value_error", None, None))
            if int_aware and "px" in errs and "px_int_aware" not in errs:
                # integer offsets without a trusted rounding rule: no verdict
                checks.append(_check(f"{seg['id']}.value_error_px", None, unit_limits["px"]))
            for u, v in errs.items():
                if u == "px" and int_aware:
                    continue
                if u == "px_int_aware":
                    if not int_aware:
                        continue
                    u = "px"
                if u in unit_limits:
                    checks.append(_check(f"{seg['id']}.value_error_{u}", float(np.max(v)), unit_limits[u]))
            if errs:
                checks.append(_check(f"{seg['id']}.stall_frames", float(res["stall_frames"]), criteria.get("stall_max_frames")))
            # additional check: the laid-out Absolute* value, same half-pixel rule
            lay = res.get("layout")
            if lay and "layout_error_px" in lay:
                le = lay["layout_error_px"]
                checks.append(_check(f"{seg['id']}.layout_error_px", le["max"] if le else None, unit_limits["px"]))
        segs_out.append(res)

    # ---- overflow
    overflow = bool(dump.get("overflow"))
    stats = dump.get("stats") or {}
    expected_overflow = group in (criteria.get("overflow_expected_groups") or [])
    ov = {"overflow": overflow, "overflow_t": dump.get("overflow_t"), "overflow_frame": dump.get("overflow_frame"), "rows": len(all_rows), "rows_scored": len(rows), "max_rows": stats.get("max_rows"), "expected": expected_overflow, "marks_rejected": dump.get("marks_rejected", 0)}
    if expected_overflow:
        ok = overflow and stats.get("max_rows") is not None and len(all_rows) == stats.get("max_rows")
        checks.append({"name": "overflow_reported", "measured": overflow, "limit": True, "verdict": "PASS" if ok else "FAIL"})
    elif overflow:
        warnings.append({"code": "OVERFLOW", "message": f"run {dump.get('run')} hit maxRows; later frames were not recorded", "count": 1})

    # ---- visibility transitions
    vis = []
    for tr in tracks.values():
        if "EffectiveVisible" in tr["props"]:
            pidx = tr["props"].index("EffectiveVisible") + 1
            vis.append({"object": tr["name"], "transitions": [{"t": c[1], "value": c[2]} for c in changes.get((tr["id"], pidx), [])]})
    vis_marks = [m for m in marks if m["label"].startswith(("visible:", "enabled="))]

    # ---- nested UIScale
    uiscale = None
    chk = meta.get("checks") if isinstance(meta.get("checks"), dict) else {}
    a = chk.get("absScaleOf") if chk else None
    if a:
        tr = by_name.get(a["object"])
        uiscale = {"factor": a["factor"], "max_error_px": None, "n": 0}
        if tr and a["property"] in tr["props"] and "AbsoluteSize" in tr["props"]:
            pi = tr["props"].index(a["property"]) + 1
            ai = tr["props"].index("AbsoluteSize") + 1
            cur = {pi: None, ai: None}
            errs = []
            last_frame = None
            pending = False

            def _eval():
                p, s = cur[pi], cur[ai]
                if p is not None and s is not None and p[0] == 0 and p[2] == 0:
                    errs.append(max(abs(s[0] - p[1] * a["factor"]), abs(s[1] - p[3] * a["factor"])))

            for r in rows:
                if r[0] == "F":
                    if pending:
                        _eval()
                    pending = False
                    last_frame = r[1]
                elif r[0] == "C" and r[3] == tr["id"] and r[4] in cur:
                    cur[r[4]] = _components(r[5])
                    pending = True
            if pending:
                _eval()
            uiscale.update({"max_error_px": float(max(errs)) if errs else None, "n": len(errs)})
        checks.append(_check("uiscale_abs_size_px", uiscale["max_error_px"], criteria.get("uiscale_px")))

    # ---- overhead
    overhead = None
    oh = chk.get("overhead") if chk else None
    if oh:
        cb = fs["callback_seconds"]
        own_dt, own_src = _overhead_frame_dt(dump)
        overhead = {
            "tracked": oh.get("tracked"),
            "recorder": "off" if dump.get("recorder") == "off" or meta.get("recorder") == "off" else "on",
            "callback_ms": {k: (cb[k] * 1000.0 if cb[k] is not None else None) for k in ("mean", "p95", "max")},
            "frame_source": own_src,
            "frame_ms": {k: (own_dt[k] * 1000.0 if own_dt[k] is not None else None) for k in ("median", "mean", "p95", "p99", "max")},
            "baseline": oh.get("baseline"),
            "delta_vs_baseline_ms": None,
        }
        if oh.get("baseline") and oh.get("baseline") != meta.get("scenario") and all_dumps:
            cands = [d for d in all_dumps if (d.get("meta") or {}).get("scenario") == oh["baseline"]]
            same = [d for d in cands if d["meta"].get("session") == meta.get("session")]
            base_dump = (same or cands or [None])[0]
            if base_dump is not None:
                b_dt, b_src = _overhead_frame_dt(base_dump)
                overhead["baseline_run"] = base_dump.get("run")
                overhead["baseline_frame_source"] = b_src
                # only like-for-like frame timings are compared
                if b_src == own_src:
                    overhead["delta_vs_baseline_ms"] = {
                        k: (own_dt[k] - b_dt[k]) * 1000.0 if own_dt[k] is not None and b_dt[k] is not None else None
                        for k in ("median", "mean", "p95", "p99", "max")
                    }
                else:
                    warnings.append({"code": "FRAME_SOURCE_MISMATCH", "message": f"run {dump.get('run')}: frame times from {own_src} vs baseline {b_src}; no delta reported", "count": 1})
        if oh.get("tracked"):
            checks.append(_check("overhead_callback_p95_ms", overhead["callback_ms"]["p95"], criteria.get("overhead_callback_p95_ms")))
            d = overhead["delta_vs_baseline_ms"]
            checks.append(_check("overhead_frame_p95_delta_ms", d["p95"] if d else None, criteria.get("overhead_frame_p95_delta_ms"), abs_value=False))

    out = {
        "run": dump.get("run"),
        "scenario": meta.get("scenario"),
        "group": group,
        "device_class": meta.get("device_class"),
        "device_class_source": "self-reported",
        "frames": fs,
        "segments": segs_out,
        "overflow": ov,
        "gone": gone,
        "marks": len(marks),
        "visibility": {"effective_visible": vis, "action_marks": vis_marks} if vis else None,
        "uiscale": uiscale,
        "overhead": overhead,
        "time_base": base,
        "sampling": dump.get("sampling") if isinstance(dump.get("sampling"), dict) else None,
        "meta_sampling": meta.get("sampling") if isinstance(meta.get("sampling"), dict) else None,
        "offset_probes": probe_info,
        "probe_order": probe_order(dump, rows, frame_rows),
        "checks": checks,
        "verdict": _combine(checks),
        "_warnings": warnings,
    }
    if keep_frames:
        from .roundaware import clock_quantum, frame_jitter
        out["_ra"] = {"base": base, "probe_verified": probe_info.get("verified") is True and probe_info.get("used") == "tween_probe",
                      "segments": ra_segs, "t_jitter": frame_jitter(frame_rows), "t_quantum": clock_quantum(frame_rows)}
    return out


# ------------------------------------------------------------------ many runs

def analyze_dumps(dumps: dict[str, dict] | list[dict], criteria: dict, device_class: str | None = None, time_base: str = "auto",
                  eval_mode: str = "strict") -> dict:
    """eval_mode: "strict" (default; the verdicts of record) or
    "rounding-aware" (opt-in, see roundaware.py): the same checks, except that
    an integer offset one step off the rounded expected value is excused when
    the expected value lies within an independently derived uncertainty band
    of a rounding boundary. Both modes' verdicts are then reported."""
    from .roundaware import EVAL_MODES
    if eval_mode not in EVAL_MODES:
        raise AnalysisError("ARGUMENT_INVALID", f"eval_mode must be one of {EVAL_MODES}, got {eval_mode!r}")
    items = list(dumps.values()) if isinstance(dumps, dict) else list(dumps)
    warnings: list[dict] = []
    for d in items:
        meta = d.get("meta") if isinstance(d.get("meta"), dict) else {}
        dc = meta.get("device_class")
        if dc not in DEVICE_CLASSES:
            raise AnalysisError("DEVICE_CLASS_MISSING", f"run {d.get('run')}: device_class missing or invalid ({dc!r})")
        # A label the dump's own meta contradicts is refused, never warned:
        # physical results must come only from runs that prove they ran
        # outside Studio, and Studio-only classes must have run in Studio.
        is_studio = meta.get("is_studio")
        if dc == "physical" and is_studio is not False:
            raise AnalysisError("DEVICE_LABEL_CONTRADICTED", f"run {d.get('run')} is labelled physical but its meta does not show a non-Studio client (is_studio={is_studio!r})")
        if dc in ("desktop-studio", "emulator") and is_studio is False:
            raise AnalysisError("DEVICE_LABEL_CONTRADICTED", f"run {d.get('run')} is labelled {dc} but its meta shows it did not run in Studio")
        if dc == "desktop-studio" and meta.get("touch_enabled") is True:
            warnings.append({"code": "DEVICE_LABEL_SUSPECT", "message": f"run {d.get('run')} is labelled desktop-studio but touch was enabled (emulator?)", "count": 1})
    if device_class is not None:
        if device_class not in DEVICE_CLASSES:
            raise AnalysisError("ARGUMENT_INVALID", f"--device-class must be one of {DEVICE_CLASSES}")
        items = [d for d in items if d["meta"]["device_class"] == device_class]
    classes = sorted({d["meta"]["device_class"] for d in items})
    if len(classes) > 1:
        raise AnalysisError("MIXED_DEVICE_CLASSES", f"input mixes device classes {classes}; analyze one class at a time with --device-class")
    items.sort(key=lambda d: str(d.get("run")))
    results = []
    for d in items:
        r = analyze_dump(d, criteria, items, time_base, keep_frames=eval_mode == "rounding-aware")
        warnings.extend(r.pop("_warnings"))
        results.append(r)
    timing = session_timing(results)
    strict_summary: dict[str, int] = {}
    for r in results:
        strict_summary[r["verdict"]] = strict_summary.get(r["verdict"], 0) + 1
    summary, extra = strict_summary, {}
    if eval_mode == "rounding-aware":
        from . import roundaware
        block = roundaware.apply(results, timing, criteria, _ROUNDERS, _check, _combine)
        summary = {}
        for r in results:
            summary[r["verdict"]] = summary.get(r["verdict"], 0) + 1
        extra = {"summary_by_mode": {"strict": strict_summary, "rounding-aware": summary}, "rounding_aware": block}
    return {
        "device_class": classes[0] if classes else device_class,
        # The log is unauthenticated and the device class is the dump's own claim
        # (meta.device_class / meta.is_studio): see README "Trust".
        "device_class_source": "self-reported",
        "log_authenticated": False,
        "runs": len(results),
        "criteria": {k: criteria.get(k) for k in CRITERIA_SCHEMA},
        "summary": summary,
        "eval_mode": eval_mode,
        **extra,
        "time_base": time_base,
        "timing": timing,
        "scenarios": results,
        "_warnings": warnings,
    }
