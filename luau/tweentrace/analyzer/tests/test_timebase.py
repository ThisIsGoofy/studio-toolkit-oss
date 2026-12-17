"""Time bases, alignment, layout, probes and frame-time variation.

The regression tests use a reduced copy of the first real desktop Studio run
(session 6b22d930d181, Studio 0.751; five of its 44 runs, lines unchanged):
fixtures/desktop-6b22d930d181-reduced.txt. They pin the finding of
docs/measurements/tweentrace-timing.md: against the play_clock time base the
recorded values trail the expected curve by about 0.8 frame, against the
frame_step time base (no fitted parameter) they do not.
"""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path

import pytest

from tweentrace_analyzer import load_criteria
from tweentrace_analyzer.analyze import AnalysisError, analyze_dump, analyze_dumps
from tweentrace_analyzer.cli import main
from tweentrace_analyzer.easing import ease
from tweentrace_analyzer.timebase import (
    declared_time_base,
    fit_offset,
    frame_step_times,
    frame_variation,
    play_clock_alpha,
)
from tweentrace_analyzer.transport import read_runs

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "desktop-6b22d930d181-reduced.txt"
CRITERIA_FILE = Path(__file__).resolve().parent.parent / "criteria.json"


# ---------------------------------------------------------------- helpers

def frames(ts, gts=None):
    rows = []
    for i, t in enumerate(ts, 1):
        row = ["F", i, t, (t - ts[i - 2]) if i > 1 else 0.016, 0.0]
        if gts is not None:
            row.append(gts[i - 1])
        rows.append(row)
    return rows


def seg(**kw):
    s = {"id": "t1", "object": "Box", "property": "Position", "play_t": 1.0, "from": [0, 100, 0, 200], "to": [0, 500, 0, 200],
         "duration": 0.5, "style": "Linear", "direction": "In", "delay": 0, "repeat_count": 0, "reverses": False, "expect": True}
    s.update(kw)
    return s


def engine_dump(ts, play_after_frame, s, *, rounding=round, abs_origin=(0.0, -58.0), gts=None, frame_step_table=True, probes=False):
    """A dump whose recorded values follow the frame_step rule exactly (the
    engine model measured on desktop Studio), with integer offsets rounded to
    nearest, AbsolutePosition = origin + offset, and optional probe rows that
    read the value after the engine's step of the same frame."""
    fr = frames(ts, gts)
    play = ts[play_after_frame - 1] + 0.004  # Play() in Heartbeat, 4 ms after the render step
    s = dict(s, play_t=play)
    rows = []
    val = list(s["from"])
    anchor = ts[play_after_frame - 1]
    for i, r in enumerate(fr):
        f = r[1]
        rows.append(r)
        # value read by the main sampler in frame f: the tween at S_(f-1)
        if f > play_after_frame + 1:
            el = ts[f - 2] - anchor
            a = min(max(el / s["duration"], 0.0), 1.0)
            w = ease(a, s["style"], s["direction"])
            new = [x + (y - x) * w for x, y in zip(s["from"], s["to"])]
            new = [new[0], float(rounding(new[1])), new[2], float(rounding(new[3]))]
        else:
            new = list(s["from"])
        if f == 1 or new != val:
            rows.append(["C", f, r[2], 1, 1, new])
            rows.append(["C", f, r[2], 1, 2, [new[1] + abs_origin[0], new[3] + abs_origin[1]]])
            val = new
        if probes and f >= play_after_frame:
            # a probe after the engine step: shows the NEXT main sample's value
            el = ts[f - 1] - anchor
            a = min(max(el / s["duration"], 0.0), 1.0)
            w = ease(a, s["style"], s["direction"])
            nxt = [x + (y - x) * w for x, y in zip(s["from"], s["to"])]
            nxt = [nxt[0], float(rounding(nxt[1])), nxt[2], float(rounding(nxt[3]))]
            rows.append(["P", f, r[2] + 0.005, 1, "none", nxt])
        if f == play_after_frame:
            rows.append(["M", f, play, "play:t1"])
    dump = {
        "schema": "tig.tweentrace-dump/v0", "tool": "tweentrace", "run": "x-001",
        "meta": {"scenario": "durations.synthetic", "group": "durations", "device_class": "desktop-studio", "is_studio": True,
                 "touch_enabled": False, "offset_probe": {"mode": "trunc"}, "tween_offset_probe": {"mode": "round"}},
        "clock": "os.clock", "overflow": False, "marks_rejected": 0,
        "tracks": [{"id": 1, "name": "Box", "props": ["Position", "AbsolutePosition"], "kinds": ["udim2", "vector2"]}],
        "rows": rows, "tweens": [s], "expected_frames": [],
        "expected_time_base": "frame_step",
    }
    if probes:
        dump["sampling"] = {"mode": "render_last+probes", "probes": [{"name": "PostSimulation", "bound": True}], "probe_target": {"track": 1, "prop": 1}}
    if frame_step_table:
        win = frame_step_times([r for r in fr], s, math.inf)
        dump["expected_frames_frame_step"] = [["t1", f, fr[f - 1][2], a, ease(a, s["style"], s["direction"]), el] for f, (el, a) in sorted(win.items())]
    return dump


def steady(n=60, dt=1 / 60, t0=10.0):
    return [t0 + i * dt for i in range(n)]


def jittery(n=60, t0=10.0):
    ts, t = [], t0
    for i in range(n):
        ts.append(t)
        t += (0.012, 0.0185, 0.016, 0.022, 0.0145)[i % 5]
    return ts


# ---------------------------------------------------------------- the rule itself

def test_frame_step_times_rule():
    ts = steady(20)
    fr = frames(ts)
    s = seg(play_t=ts[4] + 0.004)  # Play() after the render step of frame 5
    w = frame_step_times(fr, s, math.inf)
    assert min(w) == 6
    assert w[6] == (0.0, 0.0)  # first frame after Play(): the start value
    assert w[7][0] == pytest.approx(ts[5] - ts[4])  # previous frame's time minus the anchor
    assert w[12][0] == pytest.approx(ts[10] - ts[4])
    assert frame_step_times(fr, seg(play_t=ts[0] - 1), math.inf) == {}  # no frame before Play(): no anchor


def test_frame_step_delay_drops_the_overshoot():
    ts = [10.0 + 0.0167 * i for i in range(40)]
    fr = frames(ts)
    s = seg(play_t=ts[2] + 0.003, delay=0.1)
    w = frame_step_times(fr, s, math.inf)
    # first step whose elapsed time reaches the delay: elapsed S_(k-1)-S_3 >= 0.1
    j = next(f for f in sorted(w) if ts[f - 2] - ts[2] >= 0.1)
    assert w[j][0] == 0.0
    assert w[j + 1][0] == pytest.approx(ts[j - 1] - ts[j - 2])
    assert all(w[f][1] == 0.0 for f in w if f < j)


def test_frame_step_cancel_freezes_after_the_next_frame():
    ts = steady(40)
    fr = frames(ts)
    s = seg(play_t=ts[2] + 0.004, duration=1.0, cancel_t=ts[12] + 0.004)
    w = frame_step_times(fr, s, math.inf)
    assert w[14][0] == pytest.approx(ts[12] - ts[2])  # the step of the cancel frame is still sampled
    assert w[15][0] == w[14][0] and w[30][0] == w[14][0]


def test_game_clock_column():
    ts = steady(20)
    gts = [5.0 + (t - ts[0]) for t in ts]
    fr = frames(ts, gts)
    s = seg(play_t=ts[4] + 0.004)
    a = frame_step_times(fr, s, math.inf)
    b = frame_step_times(fr, s, math.inf, col=5)
    assert all(abs(a[f][0] - b[f][0]) < 1e-9 for f in a)
    v = frame_variation(fr)
    assert v["game_clock_dt"]["median_ms"] == pytest.approx(1000 / 60, abs=1e-6)
    assert v["game_minus_clock_dt_ms"]["max_abs"] < 1e-6


def test_fit_offset_recovers_a_shift_with_ci():
    vel = 800.0
    samples = []
    for k in range(40):
        noise = ((k * 7) % 11 - 5) / 10.0 * 0.5  # deterministic, +-0.25 px
        samples.append((vel, -vel * 0.013 + noise))  # recorded trails by 13 ms
    r = fit_offset(samples)
    assert r["tau_ms"] == pytest.approx(13.0, abs=0.2)
    lo, hi = r["ci95_ms"]
    assert lo <= 13.0 <= hi and hi - lo < 1.0
    assert fit_offset([]) is None
    assert fit_offset([(0.0, 1.0)]) is None


def test_frame_variation_stats():
    ts = jittery(30)
    v = frame_variation(frames(ts))
    assert v["clock_dt"]["n"] == 29
    assert v["clock_dt"]["p99_ms"] >= v["clock_dt"]["p95_ms"] >= v["clock_dt"]["median_ms"]
    assert v["clock_dt"]["jitter_ms"] > 1.0
    assert v["game_clock_dt"] is None


# ---------------------------------------------------------------- analyzer on engine-model dumps

def test_engine_model_dump_passes_on_frame_step_and_fails_on_play_clock(criteria):
    d = engine_dump(jittery(60), 10, seg())
    fs = analyze_dump(copy.deepcopy(d), criteria)
    assert fs["time_base"] == "frame_step"
    g = fs["segments"][0]
    assert g["time_base"] == "frame_step"
    assert g["value_error_source"] == "engine"
    assert g["value_errors"]["px_int_aware"]["max"] == 0.0
    assert g["offset_rounding_source"] == "tween_probe" and g["offset_rounding"] == "round"
    assert fs["verdict"] == "PASS", [c for c in fs["checks"] if c["verdict"] != "PASS"]
    # the same dump judged on the v0 base: the alignment diagnostic finds the lag
    pc = analyze_dump(copy.deepcopy(d), criteria, time_base="play_clock")
    assert pc["verdict"] == "FAIL"
    al_pc = pc["segments"][0]["time_bases"]["play_clock"]["alignment"]
    al_fs = pc["segments"][0]["time_bases"]["frame_step"]["alignment"]
    assert al_pc["tau_ms"] > 8.0 and al_pc["ci95_ms"][0] > 5.0
    assert abs(al_fs["tau_ms"]) < 1.0
    # both bases are always reported, whichever one the checks use
    assert set(fs["segments"][0]["time_bases"]) == {"play_clock", "frame_step"}


def test_layout_is_scored_separately(criteria):
    d = engine_dump(steady(60), 10, seg())
    r = analyze_dump(d, criteria)
    lay = r["segments"][0]["layout"]
    assert lay["absolute_property"] == "AbsolutePosition"
    assert lay["origin"] == [0.0, -58.0]
    assert lay["layout_error_px"]["max"] == 0.0 and lay["layout_minus_property_max_px"] == 0.0
    assert any(c["name"] == "t1.layout_error_px" and c["verdict"] == "PASS" for c in r["checks"])
    # a layout that lags the property by one frame fails the ADDITIONAL check only
    rows = d["rows"]
    abs_rows = [r_ for r_ in rows if r_[0] == "C" and r_[4] == 2]
    for a, b in zip(abs_rows[::-1], abs_rows[-2::-1]):
        a[5] = list(b[5])
    r2 = analyze_dump(d, criteria)
    names = {c["name"]: c["verdict"] for c in r2["checks"]}
    assert names["t1.layout_error_px"] == "FAIL"
    assert names["t1.value_error_px"] == "PASS"


def test_runner_table_that_disagrees_is_not_used(criteria):
    d = engine_dump(steady(60), 10, seg())
    for e in d["expected_frames_frame_step"]:
        e[3] = min(1.0, e[3] + 0.01)
        e[4] = e[3]
    r = analyze_dump(d, criteria)
    g = r["segments"][0]
    assert g["runner_alpha_mismatches"] > 0
    # only frames whose alpha still agrees (clamped at 1) use the runner value
    assert g["value_error_source"] in ("mixed", "analyzer_easing")
    assert g["frames_engine_expected"] < g["frames_scored"]


def test_constructor_probe_is_never_used_for_tween_values(criteria):
    # stream tt-probe (D1): the constructor probe measures UDim2.new (trunc);
    # tweens round to nearest. Without a usable tween probe the rule is
    # inferred and flagged, and the integer-aware checks are NO_DATA.
    for tp in (None, {"mode": "unknown", "pairs": [[0.878, 0, 0.828], [1.756, 0, 1.656]]}):
        d = engine_dump(steady(60), 10, seg())
        if tp is None:
            del d["meta"]["tween_offset_probe"]
        else:
            d["meta"]["tween_offset_probe"] = tp
        r = analyze_dump(d, criteria)
        g = r["segments"][0]
        assert g["offset_rounding_source"] == "inferred_not_trusted" and g["offset_rounding"] == "round"
        assert r["offset_probes"]["constructor"] == "trunc" and r["offset_probes"]["used"] is None
        names = {c["name"]: c["verdict"] for c in r["checks"]}
        assert names["t1.value_error_px"] == "NO_DATA" and names["t1.layout_error_px"] == "NO_DATA"
        assert names["t1.start_error"] == "NO_DATA" and names["t1.end_error"] == "NO_DATA"
        assert r["verdict"] == "INCOMPLETE"
        assert r["segments"][0]["layout"]["layout_error_px_raw"]["max"] <= 0.5
    assert "never moved" in r["offset_probes"]["reason"]


def test_v2_tween_probe_is_verified_by_the_analyzer(criteria):
    from synth import synth_tween_probe
    d = engine_dump(steady(60), 10, seg())
    d["meta"]["tween_offset_probe"] = synth_tween_probe()
    r = analyze_dump(copy.deepcopy(d), criteria)
    assert r["offset_probes"]["used"] == "tween_probe" and r["offset_probes"]["verified"] is True
    assert r["segments"][0]["offset_rounding_source"] == "tween_probe"
    assert r["verdict"] == "PASS", [c for c in r["checks"] if c["verdict"] != "PASS"]
    # a runner claim its own readings do not support is not used
    d["meta"]["tween_offset_probe"] = synth_tween_probe(mode="trunc")
    r = analyze_dump(copy.deepcopy(d), criteria)
    assert r["offset_probes"]["used"] is None and r["offset_probes"]["verified"] is False
    assert r["segments"][0]["offset_rounding_source"] == "inferred_not_trusted"
    assert r["verdict"] != "PASS"
    # a probe tween that never moved
    d["meta"]["tween_offset_probe"] = synth_tween_probe(frozen=True)
    r = analyze_dump(copy.deepcopy(d), criteria)
    assert r["offset_probes"]["analyzer_classification"]["mode"] == "not_moving"
    assert r["offset_probes"]["used"] is None and r["verdict"] != "PASS"


@pytest.mark.parametrize("rule,name", [(lambda x: math.floor(x + 0.5), "round"), (math.floor, "floor"), (math.ceil, "ceil"), (math.trunc, "trunc")])
def test_v2_probe_classifier_tells_the_rules_apart(rule, name):
    from synth import synth_tween_probe
    from tweentrace_analyzer.analyze import classify_tween_probe
    c = classify_tween_probe(synth_tween_probe(rule=rule))
    assert c["mode"] == name, c
    assert c["counted"] >= 20 and all(c["refuting"][o] >= 3 for o in c["refuting"] if o != name)


def test_stall_ignores_frames_at_the_final_value(criteria):
    # D2: with the wrong rule (trunc on a rounding engine) the expected last
    # step lands one frame after the recorded one. The frames after it, where
    # recorded and expected both sit at the final value, are not a stall.
    d = engine_dump(steady(90), 10, seg())
    c = dict(criteria, offset_rounding="trunc")
    g = analyze_dump(copy.deepcopy(d), c)["segments"][0]
    assert g["stall_frames"] <= 1
    # a real freeze (the value stops changing 5 frames before the end and never
    # reaches the final value) still counts, also after the expected end
    changes = sorted(r[1] for r in d["rows"] if r[0] == "C" and r[4] == 1)
    cut = changes[-5]
    d["rows"] = [r for r in d["rows"] if not (r[0] == "C" and r[1] >= cut)]
    g = analyze_dump(copy.deepcopy(d), criteria)["segments"][0]
    assert g["stall_frames"] > 20


def test_raw_start_end_follow_the_frame_step_base(criteria):
    d = engine_dump(steady(90), 10, seg())
    g = analyze_dump(copy.deepcopy(d), criteria)["segments"][0]
    assert g["start_expected_source"] == "frame_step"
    assert g["start_error"] == pytest.approx(0.0, abs=1e-12)
    assert g["end_error"] == pytest.approx(0.0, abs=1e-12)


def test_v0_dump_keeps_play_clock_by_default(criteria):
    d = engine_dump(steady(60), 10, seg())
    del d["expected_time_base"]
    assert declared_time_base(d) == "play_clock"
    assert analyze_dump(d, criteria)["time_base"] == "play_clock"
    with pytest.raises(AnalysisError):
        analyze_dump(d, criteria, time_base="wallclock")


def test_probe_order_reports_where_the_value_changes(criteria):
    d = engine_dump(steady(60), 10, seg(), probes=True)
    r = analyze_dump(d, criteria)
    po = r["probe_order"]
    assert po[0]["event"] == "PostSimulation"
    assert po[0]["moving_frames"] > 10
    assert po[0]["share_shows_next_main_value"] == 1.0
    assert po[0]["median_after_main_ms"] == pytest.approx(5.0, abs=1e-6)


def test_play_clock_alpha_matches_v0():
    s = seg(play_t=1.0, delay=0.1, cancel_t=1.3)
    assert play_clock_alpha(s, 1.2) == pytest.approx(0.2)
    assert play_clock_alpha(s, 2.0) == pytest.approx(0.4)


# ---------------------------------------------------------------- regression: the real desktop run

@pytest.fixture(scope="module")
def real():
    return read_runs(FIXTURE)


def _seg(result, scenario, sid="t1"):
    s = next(x for x in result["scenarios"] if x["scenario"] == scenario)
    return next(g for g in s["segments"] if g["id"] == sid), s


def test_fixture_is_the_real_run(real):
    assert sorted(real) == ["6b22d930d181-001", "6b22d930d181-005", "6b22d930d181-006", "6b22d930d181-032", "6b22d930d181-035"]
    for d in real.values():
        assert d["meta"]["device_class"] == "desktop-studio" and d["meta"]["is_studio"] is True
        assert "expected_time_base" not in d  # a v0 dump


def test_real_run_alignment_finding(real, criteria):
    r = analyze_dumps(copy.deepcopy(real), criteria, time_base="frame_step")
    t = r["timing"]
    # play_clock: the recorded values trail the runner's expectation by ~0.75 frame
    pc = t["play_clock"]
    assert 10.0 < pc["alignment_tau_ms_median"] < 15.0
    # frame_step: no fitted parameter, and the remaining shift is below 1 ms
    fs = t["frame_step"]
    assert abs(fs["alignment_tau_ms_median"]) < 1.0
    for scenario, sid in (("easing.linear_in", "t1"), ("durations.linear_0.10", "t1"), ("durations.linear_0.50_delay_0.20", "t1"),
                          ("interrupted.override", "t1"), ("interrupted.override", "t2"), ("variable_frame_time.jitter_5_40ms", "t1")):
        g, _ = _seg(r, scenario, sid)
        tb = g["time_bases"]
        # raw px error: within the half-pixel storage step (+ a 0.06 px margin) on frame_step,
        # several px on play_clock
        assert tb["frame_step"]["value_errors"]["px"]["max"] <= 0.56, (scenario, sid, tb["frame_step"]["value_errors"])
        assert tb["play_clock"]["value_errors"]["px"]["max"] > 5.0 or scenario == "interrupted.override"
    # Easing.linear_in: Play() 4.2 ms after the render step -> lag ~12 ms
    g, _ = _seg(r, "easing.linear_in")
    al = g["time_bases"]["play_clock"]["alignment"]
    assert 10.0 < al["tau_ms"] < 14.0 and al["ci95_ms"][0] > 9.0
    # layout follows the property in the same sampled frame
    assert g["layout"]["layout_minus_property_max_px"] == 0.0


def test_real_run_verdicts_with_the_measured_rounding(real, tmp_path):
    # The v0 dumps carry only the constructor probe (trunc); the tween writes
    # round-to-nearest. A criteria copy with a fixed rule shows the verdicts the
    # time base alone produces. The repo's criteria.json is not changed.
    c = json.loads(CRITERIA_FILE.read_text(encoding="utf-8"))
    c["offset_rounding"] = "round"
    p = tmp_path / "criteria.json"
    p.write_text(json.dumps(c), encoding="utf-8")
    crit = load_criteria(p)
    fs = analyze_dumps(copy.deepcopy(real), crit, time_base="frame_step")
    pc = analyze_dumps(copy.deepcopy(real), crit, time_base="play_clock")
    v_fs = {s["scenario"]: s["verdict"] for s in fs["scenarios"]}
    v_pc = {s["scenario"]: s["verdict"] for s in pc["scenarios"]}
    assert all(v == "FAIL" for v in v_pc.values())
    for sc in ("easing.linear_in", "durations.linear_0.10", "durations.linear_0.50_delay_0.20", "variable_frame_time.jitter_5_40ms"):
        assert v_fs[sc] == "PASS", sc
    # interrupted.override still FAILS on frame_step: one frame whose expected
    # offset is 0.02 px from a rounding boundary reads 1 px off. Honest result.
    g, s = _seg(fs, "interrupted.override")
    assert v_fs["interrupted.override"] == "FAIL"
    assert g["time_bases"]["frame_step"]["int_mismatches_near_rounding_boundary"] == 1


def test_criteria_limits_unchanged():
    c = json.loads(CRITERIA_FILE.read_text(encoding="utf-8"))
    assert (c["value_px"], c["value_unit"], c["value_deg"], c["start_end_within_frames"], c["stall_max_frames"], c["uiscale_px"]) == (0.5, 0.005, 0.5, 1.0, 1, 0.5)
    assert c["offset_rounding"] == "auto" and c["offset_int_aware"] is True and c["offset_rounding_require_probe"] is True


def test_cli_time_base_flag(capsys):
    code = main(["analyze", str(FIXTURE), "--no-hash", "--json", "--time-base", "frame_step"])
    assert code == 0
    env = json.loads(capsys.readouterr().out)
    assert env["params"]["time_base"] == "frame_step"
    assert env["result"]["timing"]["time_bases_used"] == {"frame_step": 6}
    code = main(["analyze", str(FIXTURE), "--no-hash", "--json"])
    env = json.loads(capsys.readouterr().out)
    assert env["result"]["timing"]["time_bases_used"] == {"play_clock": 6}
    assert main(["analyze", str(FIXTURE), "--time-base", "nope"]) != 0
