"""Rounding-aware evaluation mode (--eval-mode rounding-aware).

Three kinds of evidence:

1. Strict mode is pinned: the strict verdict tables of the three recorded
   desktop Studio sessions (run when the private recordings are reachable via
   TIG_TT_RECORDINGS, a folder searched for the chunk files) and of the reduced
   copy of the final run kept in fixtures/ (always run).
2. Independent synthetic fixtures, generated here: tweens with known easing
   (synth.synth_ease, written separately from the analyzer), the engine's
   frame_step clock with injected per-frame timing jitter of known size, an
   explicit round-to-nearest (floor(x + 0.5)) of the engine's value, and
   injected one- and two-pixel errors. The generator knows the true continuous
   value of every frame, so every excused frame is checked against the truth.
3. The mode's preconditions: a verified tween rounding rule and the frame_step
   time base; without them the verdicts equal strict.
"""
from __future__ import annotations

import copy
import json
import math
import os
from pathlib import Path

import numpy as np
import pytest

from synth import synth_ease, synth_tween_probe
from tweentrace_analyzer.analyze import AnalysisError, analyze_dumps
from tweentrace_analyzer.cli import main
from tweentrace_analyzer.roundaware import MAX_BAND_PX, U32, boundary_distance, clock_quantum
from tweentrace_analyzer.transport import read_runs

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def q_round(x: float) -> float:
    """Round to nearest, the rule the v2 tween probe measured on desktop Studio."""
    return float(math.floor(x + 0.5))


# ---------------------------------------------------------------- independent generator

def gen_dump(run: str, *, style="Linear", direction="In", frm=100.0, to=500.0, duration=0.5, jitter=0.0, seed=1,
             n=80, play_after=10, quantum=1e-7, float32=False, inject=(), probe="verified", base="frame_step",
             forced_elapsed=None):
    """One scenario run on the frame_step model.

    os.clock frame samples S_k on a 1e-7 s grid (60 fps). The engine's own
    frame time is E_k = S_k + d_k with d_k uniform in [-jitter, +jitter]
    (known, injected); the engine dt column is E_k - E_(k-1). The value read in
    frame k is the tween at the engine's previous frame time,
    E_(k-1) - E_p, eased by synth_ease and stored as floor(v + 0.5) (in float32
    arithmetic when float32=True). inject = [(frame, +/-steps)] adds whole-pixel
    errors after rounding. forced_elapsed = {frame: elapsed} moves S_(frame-1)
    so the analyzer's elapsed for that frame is exactly that (on the grid).
    Returns (dump, truth) with truth[frame] = (true value, stored, injected)."""
    rng = np.random.default_rng(seed)
    S = [round((20.0 + k / 60.0) / quantum) * quantum for k in range(n)]
    anchor = S[play_after - 1]
    for f, el in (forced_elapsed or {}).items():
        S[f - 2] = round((anchor + el) / quantum) * quantum
    d = rng.uniform(-jitter, jitter, n) if jitter > 0 else np.zeros(n)
    E = [s + float(x) for s, x in zip(S, d)]
    play_t = anchor + 0.004
    seg = {"id": "t1", "object": "Box", "property": "Position", "play_t": play_t, "from": [0, frm, 0, 200], "to": [0, to, 0, 200],
           "duration": duration, "style": style, "direction": direction, "delay": 0, "repeat_count": 0, "reverses": False, "expect": True}
    inj = dict(inject)
    rows, truth, val = [], {}, None
    origin = (10.0, -58.0)
    for k in range(1, n + 1):
        f = k
        rows.append(["F", f, S[k - 1], (E[k - 1] - E[k - 2]) if k > 1 else 1 / 60, 2e-5])
        if f > play_after + 1:
            el = E[k - 2] - E[play_after - 1]
            a = min(max(el / duration, 0.0), 1.0)
            if float32:
                a32 = np.float32(np.float32(el) / np.float32(duration))
                a32 = min(max(a32, np.float32(0.0)), np.float32(1.0))
                w = np.float32(synth_ease(float(a32), style, direction))
                v = float(np.float32(frm) + np.float32(np.float32(to - frm) * w))
            else:
                v = frm + (to - frm) * synth_ease(a, style, direction)
            stored = q_round(v) + inj.get(f, 0)
            truth[f] = (v, stored, inj.get(f, 0))
        else:
            stored = frm
        new = [0, stored, 0, 200.0]
        if new != val:
            rows.append(["C", f, S[k - 1], 1, 1, new])
            rows.append(["C", f, S[k - 1], 1, 2, [origin[0] + stored, origin[1] + 200.0]])
            val = new
        if f == play_after:
            rows.append(["M", f, play_t, "play:t1"])
    meta = {"scenario": f"synthetic.{run}", "group": "synthetic", "device_class": "desktop-studio", "session": "syn",
            "is_studio": True, "touch_enabled": False, "offset_probe": {"mode": "trunc"}}
    if probe == "verified":
        meta["tween_offset_probe"] = synth_tween_probe(rule=q_round, mode="round")
    elif probe == "unverified":
        meta["tween_offset_probe"] = {"mode": "round"}  # an old probe without raw readings
    dump = {"schema": "tig.tweentrace-dump/v0", "tool": "tweentrace", "run": run, "meta": meta, "clock": "os.clock",
            "overflow": False, "marks_rejected": 0,
            "tracks": [{"id": 1, "name": "Box", "props": ["Position", "AbsolutePosition"], "kinds": ["udim2", "vector2"]}],
            "rows": rows, "tweens": [seg], "expected_frames": []}
    if base == "frame_step":
        dump["expected_time_base"] = "frame_step"
        # the runner's table: os.clock elapsed S_(k-1) - S_p, the generator's own easing
        tab = []
        for k in range(play_after + 1, n + 1):
            el = (S[k - 2] - anchor) if k > play_after + 1 else 0.0
            a = min(max(el / duration, 0.0), 1.0)
            tab.append(["t1", k, S[k - 1], a, synth_ease(a, style, direction), el])
        dump["expected_frames_frame_step"] = tab
    return dump, truth


SESSION = [("Linear", "In", 100.0, 500.0, 0.5), ("Quad", "Out", 50.0, 450.0, 0.5),
           ("Sine", "InOut", 300.0, 20.0, 0.6), ("Bounce", "Out", 0.0, 380.0, 0.7)]


def session(jitter=0.0, seed=11, **kw):
    dumps, truths = [], {}
    for i, (st, di, a, b, dur) in enumerate(SESSION):
        d, t = gen_dump(f"syn-{i:03d}", style=st, direction=di, frm=a, to=b, duration=dur, jitter=jitter, seed=seed + i, **kw)
        dumps.append(d)
        truths[d["meta"]["scenario"]] = t
    return dumps, truths


def both(dumps, criteria, **kw):
    strict = analyze_dumps(copy.deepcopy(dumps), criteria, **kw)
    ra = analyze_dumps(copy.deepcopy(dumps), criteria, eval_mode="rounding-aware", **kw)
    return strict, ra


def core(checks):
    """Name, measured, limit and verdict of each check (the mode adds annotations)."""
    return [(c["name"], c["measured"], c["limit"], c["verdict"]) for c in checks]


def value_excused(s):
    return [e for e in s["rounding_aware"]["excused"] if e["check"].endswith(".value_error_px")]


# ---------------------------------------------------------------- 1. strict is pinned

STRICT_PINNED = {
    # session -> (strict summary, rounding-aware summary), re-analysis of recorded data
    "6b2306929799": ({"PASS": 32, "FAIL": 10, "INCOMPLETE": 1, "NO_DATA": 1}, {"PASS": 41, "FAIL": 1, "INCOMPLETE": 1, "NO_DATA": 1}),
    "6b2301951212": ({"PASS": 5, "INCOMPLETE": 38, "NO_DATA": 1}, {"PASS": 5, "INCOMPLETE": 38, "NO_DATA": 1}),
    "6b22d930d181": ({"PASS": 3, "FAIL": 4, "INCOMPLETE": 36, "NO_DATA": 1}, {"PASS": 3, "FAIL": 4, "INCOMPLETE": 36, "NO_DATA": 1}),
}
STRICT_FAILS = {
    "6b2306929799": {"durations.linear_0.10", "durations.linear_0.50", "durations.linear_1.00", "easing.quad_out", "easing.back_inout",
                     "easing.bounce_inout", "properties.size", "overlapping.two_properties", "dropped_frames.busy_200ms", "visibility.toggles"},
    "6b2301951212": set(),
    "6b22d930d181": {"durations.linear_0.50_delay_0.20", "properties.background_transparency", "properties.rotation", "overlapping.two_properties"},
}
STRICT_NON_PASS = {
    "6b2306929799": {"memory_cap.rows_500_props_50": "INCOMPLETE", "overhead.baseline": "NO_DATA"},
}


def _recording(session_id: str) -> Path | None:
    root = os.environ.get("TIG_TT_RECORDINGS")
    if not root or not Path(root).is_dir():
        return None
    hits = sorted(Path(root).rglob(f"tweentrace-{session_id}-chunks.txt"))
    return hits[0] if hits else None


@pytest.mark.parametrize("session_id", sorted(STRICT_PINNED))
def test_strict_verdict_tables_of_the_recordings_are_pinned(session_id, criteria):
    path = _recording(session_id)
    if path is None:
        pytest.skip("private recordings not reachable (set TIG_TT_RECORDINGS to the runs folder)")
    dumps = read_runs(path)
    default = analyze_dumps(copy.deepcopy(dumps), criteria)
    strict_sum, ra_sum = STRICT_PINNED[session_id]
    assert default["eval_mode"] == "strict"
    assert default["summary"] == strict_sum
    fails = {s["scenario"] for s in default["scenarios"] if s["verdict"] == "FAIL"}
    assert fails == STRICT_FAILS[session_id]
    for name, v in STRICT_NON_PASS.get(session_id, {}).items():
        assert next(s["verdict"] for s in default["scenarios"] if s["scenario"] == name) == v
    ra = analyze_dumps(copy.deepcopy(dumps), criteria, eval_mode="rounding-aware")
    # the opt-in mode reports strict unchanged, scenario by scenario, next to its own verdicts
    assert ra["summary_by_mode"] == {"strict": strict_sum, "rounding-aware": ra_sum}
    by_strict = {s["scenario"]: s["verdict"] for s in default["scenarios"]}
    for s in ra["scenarios"]:
        assert s["verdict_by_mode"]["strict"] == by_strict[s["scenario"]]
        assert s["checks_strict"] == next(d["checks"] for d in default["scenarios"] if d["scenario"] == s["scenario"])
    if session_id == "6b2306929799":
        assert ra["rounding_aware"]["excused_value_frames"] == 13
        still = {s["scenario"] for s in ra["scenarios"] if s["verdict"] == "FAIL"}
        assert still == {"durations.linear_1.00"}


def test_reduced_final_run_both_modes_pinned(criteria):
    """Three runs of session 6b2306929799, lines unchanged. A smaller session
    gives a wider alignment CI (T_align 0.10 ms instead of 0.03 ms), so the
    band differs from the full-session analysis: here the 0.1 s tween's band is
    above 0.5 px and its two mismatches stay FAIL (band_too_wide)."""
    dumps = read_runs(FIXTURES / "desktop-6b2306929799-reduced.txt")
    strict, ra = both(dumps, criteria)
    v = {s["scenario"]: s["verdict"] for s in strict["scenarios"]}
    assert v == {"durations.linear_0.10": "FAIL", "durations.linear_0.25": "PASS", "durations.linear_0.50": "FAIL"}
    assert strict["summary"] == ra["summary_by_mode"]["strict"]
    w = {s["scenario"]: s["verdict"] for s in ra["scenarios"]}
    assert w == {"durations.linear_0.10": "FAIL", "durations.linear_0.25": "PASS", "durations.linear_0.50": "PASS"}
    s010 = next(s for s in ra["scenarios"] if s["scenario"] == "durations.linear_0.10")
    assert s010["rounding_aware"]["band_too_wide"] == 2
    assert {e["why"] for e in s010["rounding_aware"]["unexplained"]} == {"band_too_wide"}
    s050 = next(s for s in ra["scenarios"] if s["scenario"] == "durations.linear_0.50")
    (e,) = value_excused(s050)
    assert e["frame"] == 38 and e["recorded"] == 393.0 and abs(e["expected"] - 393.532) < 1e-3
    assert e["distance_to_boundary_px"] < e["u_px"] < MAX_BAND_PX
    # the excused frame's laid-out value follows the excused property value
    assert any(x["check"] == "t1.layout_error_px" for x in s050["rounding_aware"]["excused"])
    # strict checks are carried unchanged
    assert s050["checks_strict"] == next(s["checks"] for s in strict["scenarios"] if s["scenario"] == "durations.linear_0.50")


# ---------------------------------------------------------------- 2. synthetic fixtures

def test_generator_is_on_the_os_clock_grid():
    d, _ = gen_dump("g")
    q, src = clock_quantum([r for r in d["rows"] if r[0] == "F"])
    assert src == "grid" and abs(q - 1e-7) < 1e-12


def test_zero_jitter_double_engine_equals_strict(criteria):
    dumps, _ = session(jitter=0.0)
    strict, ra = both(dumps, criteria)
    assert strict["summary"] == {"PASS": 4}
    assert ra["summary"] == strict["summary"]
    assert ra["rounding_aware"]["excused_value_frames"] == 0
    for s in ra["scenarios"]:
        assert s["rounding_aware"]["status"] == "applied"
        assert core(s["checks"]) == core(s["checks_strict"])


def test_zero_jitter_float32_engine_differs_only_at_exact_boundaries(criteria):
    """A slow Linear tween (10 px/s, so one 1e-7 s clock tick moves 1e-6 px)
    with frames placed so that the expected double value is 1e-6 px below a .5
    boundary; the float32 engine stores it as exactly .5 and rounds up. Strict
    FAILS those frames; the mode excuses exactly them, each by the float term."""
    k_frames = {20: 0.0499999, 30: 0.1499999, 40: 0.2499999}  # elapsed s: v = 100 + 10 e = 100.499999, 101.499999, 102.499999
    slow, _ = gen_dump("syn-slow", frm=100.0, to=110.0, duration=1.0, float32=True, forced_elapsed=k_frames, n=90)
    others, _ = session(jitter=0.0)
    strict, ra = both(others + [slow], criteria)
    sv = {s["scenario"]: s["verdict"] for s in strict["scenarios"]}
    assert sv["synthetic.syn-slow"] == "FAIL" and sum(v == "PASS" for v in sv.values()) == 4
    s = next(x for x in ra["scenarios"] if x["scenario"] == "synthetic.syn-slow")
    exc = value_excused(s)
    assert sorted(e["frame"] for e in exc) == sorted(k_frames)
    for e in exc:
        assert e["distance_to_boundary_px"] < 2e-6
        assert e["distance_to_boundary_px"] <= e["u_float_px"]
    assert s["verdict"] == "PASS"
    # every other scenario: identical to strict
    for x in ra["scenarios"]:
        if x["scenario"] != "synthetic.syn-slow":
            assert core(x["checks"]) == core(x["checks_strict"]) and not x["rounding_aware"]["excused"]


@pytest.mark.parametrize("jitter_ms", [0.05, 0.2])
def test_jitter_mismatches_are_excused_only_in_band_and_only_when_true(jitter_ms, criteria):
    dumps, truths = session(jitter=jitter_ms / 1000.0, seed=3, n=90)
    strict, ra = both(dumps, criteria)
    mism = exc_n = usable = 0
    for s in ra["scenarios"]:
        tr = truths[s["scenario"]]
        excused = {e["frame"]: e for e in value_excused(s)}
        for e in excused.values():
            v_true, stored, injected = tr[e["frame"]]
            assert injected == 0
            assert stored == q_round(v_true)            # a genuine rounding of the true value
            assert abs(stored - e["expected_rounded"]) == 1.0
            assert e["distance_to_boundary_px"] <= e["u_px"] < MAX_BAND_PX
            assert e["distance_to_boundary_px"] == pytest.approx(boundary_distance("round", e["expected"]))
        for x in s["rounding_aware"]["unexplained"]:
            assert x["distance_to_boundary_px"] > x["u_px"] or x["why"] == "band_too_wide"
        mism += len(excused) + len(s["rounding_aware"]["unexplained"])
        exc_n += len(excused)
        usable += len(excused) + sum(1 for x in s["rounding_aware"]["unexplained"] if x["why"] != "band_too_wide")
    assert mism > 0, "the injected jitter produced no mismatch: the fixture tests nothing"
    assert any(s["verdict"] == "FAIL" for s in strict["scenarios"])
    # coverage: of the real timing flips whose band is below the 0.5 px cap, the
    # share the band explains. T_jitter is the p95 of a quantity with the same
    # distribution as the elapsed error, so most (not all) flips are covered.
    assert exc_n / usable >= 0.8, (exc_n, usable, mism)


def test_injected_out_of_band_and_two_pixel_errors_stay_fail(criteria):
    clean, truth = gen_dump("syn-inj", jitter=0.05e-3, seed=5, n=90)
    # pick frames far from a boundary (> 0.3 px) for +1, and the frame nearest a boundary for +2
    moving = [f for f, (v, s, _) in truth.items() if 100.0 < v < 500.0]
    far = [f for f in moving if boundary_distance("round", truth[f][0]) > 0.3][:2]
    near = min(moving, key=lambda f: boundary_distance("round", truth[f][0]))
    assert len(far) == 2
    others, _ = session(jitter=0.05e-3, seed=3, n=90)
    for inject, why in (([(far[0], 1), (far[1], -1)], "no rounding boundary within u"), ([(near, 2)], "more than one step")):
        d, tr = gen_dump("syn-inj", jitter=0.05e-3, seed=5, n=90, inject=inject)
        strict, ra = both(others + [d], criteria)
        s = next(x for x in ra["scenarios"] if x["scenario"] == "synthetic.syn-inj")
        assert s["verdict_by_mode"] == {"strict": "FAIL", "rounding-aware": "FAIL"}
        frames = {f for f, _ in inject}
        assert not frames & {e["frame"] for e in value_excused(s)}
        un = {x["frame"]: x for x in s["rounding_aware"]["unexplained"]}
        assert frames <= set(un)
        assert {un[f]["why"] for f in frames} == {why}
        c = next(c for c in s["checks"] if c["name"] == "t1.value_error_px")
        assert c["verdict"] == "FAIL" and c["measured"] == (2.0 if why == "more than one step" else 1.0)


def test_huge_jitter_gives_no_rounding_argument(criteria):
    """5 ms of jitter on a 800 px/s tween: u is several pixels, above the 0.5 px
    cap, so no mismatch is excused (a wide band would excuse any 1-px error)."""
    d, _ = gen_dump("syn-wide", jitter=5e-3, seed=9, n=90)
    others, _ = session(jitter=0.0)
    strict, ra = both(others + [d], criteria)
    s = next(x for x in ra["scenarios"] if x["scenario"] == "synthetic.syn-wide")
    assert s["verdict_by_mode"]["strict"] == "FAIL"
    assert s["verdict"] == "FAIL"
    assert not value_excused(s)
    assert s["rounding_aware"]["band_too_wide"] > 0


def test_band_derivation_is_reported_and_independent_of_values(criteria):
    """u comes from frame timing and the curve only: changing a recorded value
    (an injected error) does not change T or the band of any frame."""
    others, _ = session(jitter=0.05e-3, seed=3, n=90)
    a, truth = gen_dump("syn-d", jitter=0.05e-3, seed=5, n=90)
    far = next(f for f, (v, s, _) in truth.items() if 100 < v < 500 and boundary_distance("round", v) > 0.3)
    b, _ = gen_dump("syn-d", jitter=0.05e-3, seed=5, n=90, inject=[(far, 1)])
    ra_a = analyze_dumps(copy.deepcopy(others + [a]), criteria, eval_mode="rounding-aware")
    ra_b = analyze_dumps(copy.deepcopy(others + [b]), criteria, eval_mode="rounding-aware")
    da = next(s for s in ra_a["scenarios"] if s["scenario"] == "synthetic.syn-d")["rounding_aware"]["derivation"]
    db = next(s for s in ra_b["scenarios"] if s["scenario"] == "synthetic.syn-d")["rounding_aware"]["derivation"]
    for k in ("T_jitter_ms", "T_quantum_ms"):
        assert da[k] == db[k]
    # T_align uses raw residuals of the whole session: one injected pixel moves it only marginally
    assert abs(da["T_align_ms"] - db["T_align_ms"]) < 0.25 * da["T_align_ms"] + 1e-6
    assert set(da) >= {"T_align_ms", "T_jitter_ms", "T_quantum_ms", "T_ms", "u32", "k_ease", "max_band_px"}
    assert da["u32"] == U32


# ---------------------------------------------------------------- 3. preconditions

def test_without_a_verified_probe_the_mode_equals_strict(criteria):
    for probe in ("unverified", None):
        dumps = [gen_dump(f"syn-{i:03d}", style=st, direction=di, frm=a, to=b, duration=dur, jitter=0.2e-3, seed=3 + i, n=90, probe=probe)[0]
                 for i, (st, di, a, b, dur) in enumerate(SESSION)]
        strict, ra = both(dumps, criteria)
        assert ra["summary"] == strict["summary"]
        for s in ra["scenarios"]:
            assert s["checks"] == s["checks_strict"]  # not even annotated
            assert s["rounding_aware"]["status"] == "not_applicable"
            assert not s["rounding_aware"]["excused"]
        if probe is None:
            # no tween probe: the integer checks are NO_DATA, scenario INCOMPLETE, in both modes
            assert set(ra["summary"]) == {"INCOMPLETE"}


def test_play_clock_base_is_not_applicable(criteria):
    dumps, _ = session(jitter=0.2e-3, seed=3, n=90)
    strict, ra = both(dumps, criteria, time_base="play_clock")
    assert ra["summary"] == strict["summary"]
    assert all("frame_step" in s["rounding_aware"]["reason"] for s in ra["scenarios"])


def test_int_aware_off_is_not_applicable(criteria):
    dumps, _ = session(jitter=0.2e-3, seed=3, n=90)
    c = dict(criteria, offset_int_aware=False)
    strict, ra = both(dumps, c)
    assert ra["summary"] == strict["summary"]
    assert all(s["checks"] == s["checks_strict"] for s in ra["scenarios"])


def test_unknown_eval_mode_is_refused(criteria):
    dumps, _ = session()
    with pytest.raises(AnalysisError):
        analyze_dumps(dumps, criteria, eval_mode="lenient")


# ---------------------------------------------------------------- CLI

def test_cli_records_and_labels_the_mode(capsys):
    path = str(FIXTURES / "desktop-6b2306929799-reduced.txt")
    assert main(["analyze", path, "--json", "--no-hash"]) == 0
    env = json.loads(capsys.readouterr().out)
    assert env["params"]["eval_mode"] == "strict" and env["result"]["eval_mode"] == "strict"
    assert "summary_by_mode" not in env["result"]
    assert main(["analyze", path, "--json", "--no-hash", "--eval-mode", "rounding-aware"]) == 0
    env = json.loads(capsys.readouterr().out)
    assert env["params"]["eval_mode"] == "rounding-aware" and env["result"]["eval_mode"] == "rounding-aware"
    assert set(env["result"]["summary_by_mode"]) == {"strict", "rounding-aware"}
    assert main(["analyze", path, "--eval-mode", "rounding-aware"]) == 0
    out = capsys.readouterr().out
    assert "eval mode: rounding-aware" in out and "NOT the strict verdicts of record" in out and "(strict FAIL)" in out
    assert main(["analyze", path, "--eval-mode", "lenient", "--json"]) == 2
