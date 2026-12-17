"""Analysis on independent synthetic dumps: injected start/end errors are
recovered, gaps, overflow and mixed device classes are flagged, value
errors are measured, verdicts come only from criteria."""
import copy
import math

import pytest

from synth import Seg, Spec, make_dump, synth_ease
from tweentrace_analyzer import AnalysisError, analyze_dumps, ease


def _one(spec, criteria):
    dump, truth = make_dump(spec)
    res = analyze_dumps({dump["run"]: dump}, criteria)
    return res["scenarios"][0], truth, res


@pytest.mark.parametrize("shift,scale,style,direction", [
    (0.0, 1.0, "Linear", "In"),
    (0.020, 1.0, "Linear", "In"),
    (0.045, 1.0, "Quad", "Out"),
    (0.0, 1.10, "Sine", "InOut"),
    (0.030, 0.90, "Cubic", "In"),
])
def test_recovers_injected_start_and_end_errors(criteria, shift, scale, style, direction):
    seg = Seg(start_shift=shift, duration_scale=scale, style=style, direction=direction, duration=0.5)
    s, truth, _ = _one(Spec(segs=[seg], frames=80, seed=3), criteria)
    g = s["segments"][0]
    t = truth["t1"]
    # exact agreement with the generator's own ground truth
    assert g["start_error"] == pytest.approx(t["start_error"], abs=1e-12)
    assert g["end_error"] == pytest.approx(t["end_error"], abs=1e-12)
    # and within one frame of what was injected (change-only rows quantise
    # to the frame grid)
    assert t["injected_start_shift"] - 1e-9 <= g["start_error"] <= t["injected_start_shift"] + t["max_dt"] + 1e-9
    assert abs(g["end_error"] - t["injected_end_shift"]) <= t["max_dt"] + 1e-9
    assert g["t_resolution"] >= s["frames"]["clock_dt"]["median"]


def test_start_verdict_follows_criteria(criteria):
    seg = Seg(start_shift=0.1, duration=0.5)
    s, _, _ = _one(Spec(segs=[seg]), criteria)
    names = {c["name"]: c for c in s["checks"]}
    assert names["t1.start_error"]["verdict"] == "FAIL"
    loose = dict(criteria, start_end_within_frames=20.0)
    s2, _, _ = _one(Spec(segs=[seg]), loose)
    assert {c["name"]: c for c in s2["checks"]}["t1.start_error"]["verdict"] == "PASS"
    unset = dict(criteria, start_end_within_frames=None)
    s3, _, _ = _one(Spec(segs=[seg]), unset)
    assert {c["name"]: c for c in s3["checks"]}["t1.start_error"]["verdict"] == "NOT_SET"
    assert s3["verdict"] != "PASS"


def test_value_error_measured_against_expected(criteria):
    s0, _, _ = _one(Spec(segs=[Seg()]), criteria)
    v0 = s0["segments"][0]["value_errors"]
    assert s0["segments"][0]["value_error_source"] == "engine"
    assert v0["px"]["max"] == pytest.approx(0.0, abs=1e-9)
    s1, _, _ = _one(Spec(segs=[Seg(value_noise=0.75)]), criteria)
    v1 = s1["segments"][0]["value_errors"]
    assert v1["px"]["max"] == pytest.approx(0.75, abs=1e-9)
    assert {c["name"]: c for c in s1["checks"]}["t1.value_error_px"]["verdict"] == "FAIL"


def test_value_error_without_engine_expected_uses_analyzer_easing(criteria):
    s, _, _ = _one(Spec(segs=[Seg(style="Quad", direction="Out")], emit_expected=False), criteria)
    g = s["segments"][0]
    assert g["value_error_source"] == "analyzer_easing"
    assert g["value_errors"]["px"]["max"] < 1e-9


def test_flags_gaps(criteria):
    s, _, _ = _one(Spec(drop={40: 0.2}, jitter=0.0005), criteria)
    f = s["frames"]
    assert f["gap_count"] == 1
    assert f["gaps"][0]["frame"] == 41
    assert f["gaps"][0]["gap"] == pytest.approx(1 / 60 + 0.2, abs=0.002)
    assert f["missing_frames_estimate"] >= 11
    assert f["engine_dt"]["gaps"] == 1
    s2, _, _ = _one(Spec(jitter=0.0005), criteria)
    assert s2["frames"]["gap_count"] == 0


def test_flags_unexpected_overflow(criteria):
    s, _, res = _one(Spec(max_rows=60), criteria)
    assert s["overflow"]["overflow"] is True
    assert s["overflow"]["rows"] == 60
    assert any(w["code"] == "OVERFLOW" for w in res["_warnings"])


def test_expected_overflow_reported(criteria):
    s, _, _ = _one(Spec(max_rows=60, group="memory_cap", scenario="memory_cap.rows_500_props_50"), criteria)
    c = {c["name"]: c for c in s["checks"]}["overflow_reported"]
    assert c["verdict"] == "PASS"
    s2, _, _ = _one(Spec(group="memory_cap", scenario="memory_cap.rows_500_props_50"), criteria)
    assert {c["name"]: c for c in s2["checks"]}["overflow_reported"]["verdict"] == "FAIL"


def test_refuses_mixed_device_classes(criteria):
    a, _ = make_dump(Spec(run="r1", device_class="desktop-studio"))
    b, _ = make_dump(Spec(run="r2", device_class="emulator"))
    with pytest.raises(AnalysisError) as e:
        analyze_dumps({"r1": a, "r2": b}, criteria)
    assert e.value.reason == "MIXED_DEVICE_CLASSES"
    only = analyze_dumps({"r1": a, "r2": b}, criteria, device_class="emulator")
    assert only["runs"] == 1
    assert only["device_class"] == "emulator"
    assert only["scenarios"][0]["device_class"] == "emulator"


def test_missing_device_class_refused(criteria):
    a, _ = make_dump(Spec())
    del a["meta"]["device_class"]
    with pytest.raises(AnalysisError) as e:
        analyze_dumps([a], criteria)
    assert e.value.reason == "DEVICE_CLASS_MISSING"


# Review fix 3: a label the dump's own meta contradicts is refused.
def test_physical_label_contradicted_is_refused(criteria):
    for dc, is_studio in [("physical", True), ("physical", None), ("desktop-studio", False), ("emulator", False)]:
        a, _ = make_dump(Spec(device_class=dc))
        if is_studio is None:
            del a["meta"]["is_studio"]
        else:
            a["meta"]["is_studio"] = is_studio
        with pytest.raises(AnalysisError) as e:
            analyze_dumps([a], criteria)
        assert e.value.reason == "DEVICE_LABEL_CONTRADICTED", (dc, is_studio)
    ok, _ = make_dump(Spec(device_class="physical"))
    ok["meta"]["is_studio"] = False
    res = analyze_dumps([ok], criteria)
    assert res["device_class"] == "physical" and res["runs"] == 1


def test_touch_on_desktop_label_is_warned(criteria):
    a, _ = make_dump(Spec())
    a["meta"]["touch_enabled"] = True
    res = analyze_dumps([a], criteria)
    assert any(w["code"] == "DEVICE_LABEL_SUSPECT" for w in res["_warnings"])


def test_empty_dump_is_no_data_not_pass(criteria):
    a, _ = make_dump(Spec(frames=5, segs=[Seg(play_frame=2)]))
    a["rows"] = [r for r in a["rows"] if r[0] == "F"]
    a["expected"] = []
    res = analyze_dumps([a], criteria)
    assert res["scenarios"][0]["verdict"] == "NO_DATA"


def test_interrupted_second_tween_wins(criteria):
    t1 = Seg(id="t1", duration=1.0, play_frame=10)
    t2 = Seg(id="t2", frm=(0.0, 300.0, 0.0, 200.0), to=(0.0, 150.0, 0.0, 300.0), duration=0.5, style="Quad", direction="Out", play_frame=35)
    s, truth, _ = _one(Spec(segs=[t1, t2], frames=90), criteria)
    g1, g2 = s["segments"]
    assert "end_error" not in g1 and "superseded_t" in g1
    assert g2["end_error"] == pytest.approx(truth["t2"]["end_error"], abs=1e-12)


def test_uiscale_product_check(criteria):
    seg = Seg(prop="Size", frm=(0.0, 100.0, 0.0, 100.0), to=(0.0, 200.0, 0.0, 160.0))
    dump, _ = make_dump(Spec(segs=[seg], checks={"absScaleOf": {"object": "Box", "property": "Size", "factor": 1.5}}, extra_tracks=[("Box", ["AbsoluteSize"])]))
    # synthesize AbsoluteSize rows = Size offsets x 1.5 on the same frames
    rows = []
    for r in dump["rows"]:
        rows.append(r)
        if r[0] == "C" and r[4] == 1:
            rows.append(["C", r[1], r[2], r[3], 2, [r[5][1] * 1.5, r[5][3] * 1.5]])
    dump["rows"] = [r for r in rows if not (r[0] == "C" and r[4] == 2 and r[5] == [0.0, 0.0])]
    dump["expected"] = []
    res = analyze_dumps([dump], criteria)
    u = res["scenarios"][0]["uiscale"]
    assert u["n"] > 5
    assert u["max_error_px"] == pytest.approx(0.0, abs=1e-9)
    # wrong factor -> measured error and FAIL
    bad = copy.deepcopy(dump)
    bad["meta"]["checks"]["absScaleOf"]["factor"] = 1.0
    r2 = analyze_dumps([bad], criteria)["scenarios"][0]
    assert r2["uiscale"]["max_error_px"] > 10
    assert {c["name"]: c for c in r2["checks"]}["uiscale_abs_size_px"]["verdict"] == "FAIL"


def test_overhead_delta_vs_baseline(criteria):
    base, _ = make_dump(Spec(run="r-0", scenario="overhead.baseline", group="overhead", base_dt=1 / 60, jitter=0.0, checks={"overhead": {"tracked": 0, "baseline": "overhead.baseline"}}))
    load, _ = make_dump(Spec(run="r-1", scenario="overhead.props_200", group="overhead", base_dt=1 / 50, jitter=0.0, checks={"overhead": {"tracked": 200, "baseline": "overhead.baseline"}}))
    res = analyze_dumps([base, load], dict(criteria, overhead_callback_p95_ms=None))
    o = [s for s in res["scenarios"] if s["scenario"] == "overhead.props_200"][0]["overhead"]
    assert o["delta_vs_baseline_ms"]["median"] == pytest.approx((1 / 50 - 1 / 60) * 1000, abs=1e-6)
    assert o["callback_ms"]["p95"] == pytest.approx(0.02, abs=1e-9)
    checks = {c["name"]: c for c in [s for s in res["scenarios"] if s["scenario"] == "overhead.props_200"][0]["checks"]}
    assert checks["overhead_callback_p95_ms"]["verdict"] == "NOT_SET"  # null = owner has not set a limit
    res2 = analyze_dumps([base, load], criteria)  # default limit 1 ms; measured 0.02 ms
    c2 = {c["name"]: c for c in [s for s in res2["scenarios"] if s["scenario"] == "overhead.props_200"][0]["checks"]}
    assert c2["overhead_callback_p95_ms"]["verdict"] == "PASS"


@pytest.mark.parametrize("style", ["Linear", "Quad", "Cubic", "Sine", "Back", "Bounce", "Elastic"])
@pytest.mark.parametrize("direction", ["In", "Out", "InOut"])
def test_easing_crosscheck_against_independent_formulas(style, direction):
    diffs = [abs(ease(a / 200, style, direction) - synth_ease(a / 200, style, direction)) for a in range(201)]
    assert ease(0.0, style, direction) == pytest.approx(0.0, abs=1e-12)
    assert ease(1.0, style, direction) == pytest.approx(1.0, abs=1e-12)
    if (style, direction) in {("Back", "InOut"), ("Elastic", "InOut")}:
        # published InOut variants differ (overshoot 1.525x / period 0.45):
        # reported by the analyzer as a cross-check, never used for value errors
        assert max(diffs) > 1e-6
    else:
        assert max(diffs) < 1e-9


def test_crosscheck_reported_in_results(criteria):
    s, _, _ = _one(Spec(segs=[Seg(style="Back", direction="Out")]), criteria)
    assert s["segments"][0]["easing_crosscheck_max_diff"] < 1e-9


def test_int_offset_quantisation_reported_and_owner_selectable(criteria):
    dump, _ = make_dump(Spec(segs=[Seg()]))
    for r in dump["rows"]:
        if r[0] == "C":
            r[5] = [r[5][0], float(math.floor(r[5][1])), r[5][2], float(math.floor(r[5][3]))]
    # no probe in this dump: allow inference to test the metric itself
    criteria = dict(criteria, offset_int_aware=False, offset_rounding_require_probe=False)
    raw = analyze_dumps([dump], criteria)["scenarios"][0]
    errs = raw["segments"][0]["value_errors"]
    assert 0.5 < errs["px"]["max"] < 1.0
    assert errs["px_int_aware"]["max"] == pytest.approx(0.0, abs=1e-12)
    assert {c["name"]: c for c in raw["checks"]}["t1.value_error_px"]["verdict"] == "FAIL"
    aware = analyze_dumps([dump], dict(criteria, offset_int_aware=True))["scenarios"][0]
    assert {c["name"]: c for c in aware["checks"]}["t1.value_error_px"]["verdict"] == "PASS"


# Review fix 1: values are scored at every rendered frame; a value frozen
# between change rows is an error, not invisible.
def test_frozen_value_between_change_rows_fails(criteria):
    good, _, _ = _one(Spec(segs=[Seg(duration=0.5)], jitter=0.0), criteria)
    g = good["segments"][0]
    assert g["value_errors"]["px"]["max"] == pytest.approx(0.0, abs=1e-9)
    assert g["stall_frames"] == 0
    assert good["verdict"] == "PASS"
    bad, _, _ = _one(Spec(segs=[Seg(duration=0.5, freeze=(20, 27))], jitter=0.0), criteria)
    b = bad["segments"][0]
    assert b["value_errors"]["px"]["max"] > 100  # ~13.3 px per frame x 8 frames
    assert b["stall_frames"] == 8
    checks = {c["name"]: c["verdict"] for c in bad["checks"]}
    assert checks["t1.value_error_px"] == "FAIL"
    assert checks["t1.stall_frames"] == "FAIL"
    assert bad["verdict"] == "FAIL"


def test_every_window_frame_is_scored(criteria):
    dump, _ = make_dump(Spec(segs=[Seg(duration=0.2, play_frame=10)], frames=60))
    play = dump["tweens"][0]["play_t"]
    window = [r for r in dump["rows"] if r[0] == "F" and r[2] > play]
    s = analyze_dumps([dump], criteria)["scenarios"][0]
    g = s["segments"][0]
    assert g["frames_scored"] == len(window) == 49
    assert g["frames_scored"] > g["changes"]  # rows stop once the tween ends
    assert g["value_error_source"] == "engine"


# Review fix 2: integer offsets. A perfect engine passes with
# offset_int_aware, a genuinely late start fails, and raw + aware are reported.
@pytest.mark.parametrize("style", ["Linear", "Quad", "Cubic", "Sine", "Back", "Elastic", "Bounce"])
@pytest.mark.parametrize("direction", ["In", "Out", "InOut"])
def test_integer_offsets_perfect_engine_passes(criteria, style, direction):
    crit = dict(criteria, offset_int_aware=True)
    seg = Seg(prop="Size", frm=(0.0, 100.0, 0.0, 100.0), to=(0.0, 300.0, 0.0, 200.0), style=style, direction=direction, duration=0.5)
    s, truth, _ = _one(Spec(segs=[seg], int_offsets=True, frames=70, jitter=0.0005), crit)
    g = s["segments"][0]
    for k in ("start_error", "start_error_aware", "end_error", "end_error_aware"):
        assert k in g, k
    assert g["start_error_aware"] == pytest.approx(truth["t1"]["start_error_aware"], abs=1e-12)
    assert g["end_error_aware"] == pytest.approx(truth["t1"]["end_error_aware"], abs=1e-12)
    assert g["start_error_aware"] == pytest.approx(0.0, abs=1e-12)
    assert g["end_error_aware"] == pytest.approx(0.0, abs=1e-12)
    assert g["offset_rounding"] == "round" and g["offset_rounding_source"] == "tween_probe"
    assert g["value_errors"]["px_int_aware"]["max"] == 0.0
    assert g["stall_frames"] == 0
    assert s["verdict"] == "PASS", [c for c in s["checks"] if c["verdict"] != "PASS"]


@pytest.mark.parametrize("style,direction", [("Linear", "In"), ("Quad", "In"), ("Quad", "Out"), ("Sine", "InOut")])
def test_integer_offsets_late_start_fails(criteria, style, direction):
    crit = dict(criteria, offset_int_aware=True)
    seg = Seg(prop="Size", frm=(0.0, 100.0, 0.0, 100.0), to=(0.0, 300.0, 0.0, 200.0), style=style, direction=direction, duration=0.5, start_shift=2.0 / 60.0)
    s, truth, _ = _one(Spec(segs=[seg], int_offsets=True, frames=70, jitter=0.0005), crit)
    g = s["segments"][0]
    assert g["start_error_aware"] == pytest.approx(truth["t1"]["start_error_aware"], abs=1e-12)
    assert g["start_error_aware"] > 1.5 / 60.0
    checks = {c["name"]: c["verdict"] for c in s["checks"]}
    assert checks["t1.start_error"] == "FAIL"
    assert s["verdict"] == "FAIL"


def test_rows_after_overflow_frame_ignored(criteria):
    dump, _ = make_dump(Spec(max_rows=60))
    of = dump["overflow_frame"]
    # a stray row recorded on the overflow frame must not be scored
    dump["rows"].append(["C", of, dump["rows"][-1][2], 1, 1, [0.0, 9999.0, 0.0, 200.0]])
    s = analyze_dumps([dump], criteria)["scenarios"][0]
    assert s["overflow"]["rows_scored"] < s["overflow"]["rows"]
    errs = s["segments"][0].get("value_errors", {})
    assert not errs or errs["px"]["max"] < 1000


def test_overhead_uses_frame_timer_and_recorder_off_baseline(criteria):
    def timer(n, dt):
        return {"t": [100.0 + i * dt for i in range(n)], "dt": [dt] * n, "n": n, "source": "runner minimal frame timer"}
    base, _ = make_dump(Spec(run="r-0", scenario="overhead.baseline", group="overhead", checks={"overhead": {"tracked": 0, "baseline": "overhead.baseline"}}))
    base["rows"], base["tracks"], base["tweens"], base["recorder"] = [], [], [], "off"
    base["frame_timer"] = timer(300, 1 / 60)
    load, _ = make_dump(Spec(run="r-1", scenario="overhead.props_50", group="overhead", checks={"overhead": {"tracked": 50, "baseline": "overhead.baseline"}}))
    load["frame_timer"] = timer(300, 1 / 55)
    res = analyze_dumps([base, load], criteria)
    by = {s["scenario"]: s for s in res["scenarios"]}
    assert by["overhead.baseline"]["overhead"]["recorder"] == "off"
    o = by["overhead.props_50"]["overhead"]
    assert o["frame_source"] == "frame_timer" and o["baseline_frame_source"] == "frame_timer"
    assert o["delta_vs_baseline_ms"]["median"] == pytest.approx((1 / 55 - 1 / 60) * 1000, abs=1e-6)
    # unlike sources are not compared
    del load["frame_timer"]
    res2 = analyze_dumps([base, load], criteria)
    o2 = {s["scenario"]: s for s in res2["scenarios"]}["overhead.props_50"]["overhead"]
    assert o2["delta_vs_baseline_ms"] is None
    assert any(w["code"] == "FRAME_SOURCE_MISMATCH" for w in res2["_warnings"])


def test_rounding_source_precedence(criteria):
    seg = Seg(prop="Size", frm=(0.0, 100.0, 0.0, 100.0), to=(0.0, 300.0, 0.0, 200.0), style="Quad", direction="In")
    dump, _ = make_dump(Spec(segs=[seg], int_offsets=True))
    g = analyze_dumps([dump], dict(criteria, offset_rounding="floor"))["scenarios"][0]["segments"][0]
    assert (g["offset_rounding"], g["offset_rounding_source"]) == ("floor", "criteria")
    del dump["meta"]["tween_offset_probe"]  # the constructor probe that remains is never used for tween values
    g = analyze_dumps([dump], dict(criteria, offset_rounding_require_probe=False))["scenarios"][0]["segments"][0]
    assert g["offset_rounding_source"] == "inferred"


def test_without_probe_integer_aware_checks_are_no_data(criteria):
    seg = Seg(prop="Size", frm=(0.0, 100.0, 0.0, 100.0), to=(0.0, 300.0, 0.0, 200.0), style="Quad", direction="In")
    dump, _ = make_dump(Spec(segs=[seg], int_offsets=True))
    del dump["meta"]["tween_offset_probe"]  # the constructor probe that remains is never used for tween values
    s = analyze_dumps([dump], criteria)["scenarios"][0]  # defaults: int-aware on, probe required
    g = s["segments"][0]
    assert g["offset_rounding_source"] == "inferred_not_trusted"
    assert "start_error_aware" not in g and "px_int_aware" not in g["value_errors"]
    checks = {c["name"]: c["verdict"] for c in s["checks"]}
    assert checks["t1.start_error"] == "NO_DATA"
    assert checks["t1.value_error_px"] == "NO_DATA"
    assert s["verdict"] != "PASS"
