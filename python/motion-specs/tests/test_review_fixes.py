"""Regression tests for the independent review of Stream I (2026-12-16)."""
from __future__ import annotations

import copy
import math

import pytest

from conftest import EXAMPLE, write_json
from gen_dump import Faults, GenConfig, gen_ease, simulate

TOL = {"start_ms": 20, "end_ms": 20, "value_px": 1, "value_unit": 0.01}


def _spec(prop, frm, to, dur, style, direction, tol=TOL, delay=0.0):
    return {"schema": "tig.motion-spec/v0", "name": "rev", "motions": {"m": {"steps": [
        {"property": prop, "from": frm, "to": to, "duration": dur, "delay": delay,
         "ease": {"style": style, "direction": direction}}], "tolerance": tol}}}


def _run(cli, tmp_path, spec_doc, dump, *extra, tag="x"):
    sp = write_json(tmp_path / f"{tag}.motion.json", spec_doc)
    dp = write_json(tmp_path / f"{tag}.dump.json", dump)
    r = cli("conform", sp, "--motion", "m", "--dump", dp, "--json", *extra)
    return r, r.json


def _check(step, name):
    return next(c for c in step["checks"] if c["name"] == name)


# ---------------------------------------------------------------- fix 1: wrong duration

@pytest.mark.parametrize("style", ["Exponential", "Quad", "Sine"])
@pytest.mark.parametrize("direction", ["Out", "In"])
@pytest.mark.parametrize("factor", [0.75, 1.25])
@pytest.mark.parametrize("rounded", [False, True])
def test_wrong_duration_fails(cli, tmp_path, style, direction, factor, rounded):
    frm, to = {"udim2": [0, 0, 0, 0]}, {"udim2": [0, 40, 0, 40]}
    good = _spec("Size", frm, to, 0.24, style, direction)
    played = _spec("Size", frm, to, 0.24 * factor, style, direction)
    dump = simulate(played, "m", GenConfig(initial={"Size": [0.0] * 4}), Faults(round_offsets=rounded))
    r, obj = _run(cli, tmp_path, good, dump)
    res = obj["result"]
    st = res["steps"][0]
    assert res["verdict"] == "FAIL", st
    end = _check(st, "end_error")
    assert end["verdict"] == "FAIL", st
    want = 0.24 * (factor - 1)
    if not rounded:
        # the measured end is the played one, within a frame
        assert abs(st["end_error"] - want) <= 1 / 60 + 1e-9, st["end_error"]
    else:
        # whole pixels: the last visible step can come before the curve's end
        # (sub-pixel tails), but the error keeps its sign and exceeds end_ms
        assert st["end_error"] * want > 0 and abs(st["end_error"]) > 0.020


@pytest.mark.parametrize("style,direction", [("Exponential", "Out"), ("Quad", "Out"), ("Sine", "In")])
@pytest.mark.parametrize("rounded", [False, True])
def test_right_duration_still_passes(cli, tmp_path, style, direction, rounded):
    sp = _spec("Size", {"udim2": [0, 0, 0, 0]}, {"udim2": [0, 40, 0, 40]}, 0.24, style, direction)
    dump = simulate(sp, "m", GenConfig(initial={"Size": [0.0] * 4}), Faults(round_offsets=rounded))
    r, obj = _run(cli, tmp_path, sp, dump)
    st = obj["result"]["steps"][0]
    assert obj["result"]["verdict"] == "PASS", st
    assert st["start_error"] == 0.0 and st["end_error"] == 0.0


def test_instant_jump_fails(cli, tmp_path):
    sp = _spec("BackgroundTransparency", 1, 0, 0.24, "Quad", "Out")
    jump = _spec("BackgroundTransparency", 1, 0, 0.001, "Linear", "In")
    dump = simulate(jump, "m", GenConfig(initial={"BackgroundTransparency": [0.0]}))
    obj = _run(cli, tmp_path, sp, dump)[1]
    assert obj["result"]["verdict"] == "FAIL"
    assert _check(obj["result"]["steps"][0], "end_error")["verdict"] == "FAIL"


# ---------------------------------------------------------------- fix 2: no inferred rounding

@pytest.mark.parametrize("style,direction,to,late", [("Linear", "In", 3, 0.05), ("Sine", "InOut", 10, 0.03), ("Quad", "In", 10, 0.05)])
def test_declared_rounding_late_start_fails(cli, tmp_path, style, direction, to, late):
    sp = _spec("Size", {"udim2": [0, 0, 0, 0]}, {"udim2": [0, to, 0, to]}, 0.24, style, direction)
    dump = simulate(sp, "m", GenConfig(initial={"Size": [0.0] * 4}), Faults(late=late, round_offsets=True))
    obj = _run(cli, tmp_path, sp, dump)[1]
    st = obj["result"]["steps"][0]
    assert st["offset_rounding"] == "round" and st["offset_rounding_source"] == "probe"
    assert obj["result"]["verdict"] == "FAIL"
    # timing is resolved to frames (60 fps here): each error is within one
    # frame of the injected lateness, and the end check fails
    assert abs(st["start_error"] - late) <= 1 / 60 + 1e-9
    assert abs(st["end_error"] - late) <= 1 / 60 + 1e-9
    assert _check(st, "end_error")["verdict"] == "FAIL"
    if late - 1 / 60 > 0.020:
        assert _check(st, "start_error")["verdict"] == "FAIL"


def test_undeclared_rounding_never_passes(cli, tmp_path):
    sp = _spec("Size", {"udim2": [0, 0, 0, 0]}, {"udim2": [0, 3, 0, 3]}, 0.24, "Linear", "In")
    # a perfect whole-pixel trace with no declared rule: timing cannot be judged
    dump = simulate(sp, "m", GenConfig(initial={"Size": [0.0] * 4}), Faults(round_offsets=True, declare_rounding=False))
    obj = _run(cli, tmp_path, sp, dump, tag="a")[1]
    st = obj["result"]["steps"][0]
    assert obj["result"]["verdict"] == "NO_DATA"
    assert _check(st, "start_error")["reason"] == "OFFSET_ROUNDING_UNDECLARED"
    assert st["offset_rounding_source"] == "undeclared"
    # 50 ms late: inside what some rule could explain for a 3 px move -> still not a PASS
    dump = simulate(sp, "m", GenConfig(initial={"Size": [0.0] * 4}), Faults(late=0.05, round_offsets=True, declare_rounding=False))
    assert _run(cli, tmp_path, sp, dump, tag="b")[1]["result"]["verdict"] != "PASS"
    # 150 ms late: wrong under every rule -> FAIL
    dump = simulate(sp, "m", GenConfig(initial={"Size": [0.0] * 4}), Faults(late=0.15, round_offsets=True, declare_rounding=False))
    obj = _run(cli, tmp_path, sp, dump, tag="c")[1]
    assert obj["result"]["verdict"] == "FAIL"
    # declared on the command line: judged exactly
    dump = simulate(sp, "m", GenConfig(initial={"Size": [0.0] * 4}), Faults(round_offsets=True, declare_rounding=False))
    obj = _run(cli, tmp_path, sp, dump, "--offset-rounding", "round", tag="d")[1]
    assert obj["result"]["verdict"] == "PASS" and obj["params"]["offset_rounding_source"] == "cli"
    # the wrong rule declared: not hidden
    obj = _run(cli, tmp_path, sp, dump, "--offset-rounding", "floor", tag="e")[1]
    assert obj["result"]["verdict"] == "FAIL"


def test_example_button_press_late_rounded_fails(cli, tmp_path, example_doc):
    for late in (0.03, 0.05):
        dump = simulate(example_doc, "button.press", GenConfig(initial={"Size": [0.0, 120.0, 0.0, 40.0]}), Faults(late=late, round_offsets=True))
        dp = write_json(tmp_path / f"bp{late}.json", dump)
        res = cli("conform", EXAMPLE, "--motion", "button.press", "--dump", dp, "--json").json["result"]
        assert res["verdict"] == "FAIL", (late, res["steps"])
        assert _check(res["steps"][1], "end_error")["verdict"] == "FAIL"


# ---------------------------------------------------------------- fix 6: every token resolved

def test_unused_and_relative_tokens_checked(cli, tmp_path):
    base = _spec("Rotation", 0, 10, 0.2, "Quad", "Out", {"start_ms": 20, "end_ms": 20, "value_deg": 1})
    v1 = copy.deepcopy(base)
    v1["tokens"] = {"nudge": {"by": "missing.token"}}
    r = cli("validate", write_json(tmp_path / "v1.motion.json", v1), "--json")
    assert r.code == 2
    assert {(e["code"], e["path"]) for e in r.json["details"]["errors"]} == {("UNKNOWN_TOKEN", "/tokens/nudge/by")}
    v3 = copy.deepcopy(base)
    v3["tokens"] = {"a": {"by": "b"}, "b": {"by": "a"}, "c": {"by": "e"}, "e": {"style": "Quad", "direction": "Out"},
                    "x": {"by": "y"}, "y": "z", "z": {"by": {"udim2": [0, 1, 0, 1]}}, "unused.alias": "nowhere"}
    r = cli("validate", write_json(tmp_path / "v3.motion.json", v3), "--json")
    got = {(e["code"], e["path"]) for e in r.json["details"]["errors"]}
    assert ("TOKEN_CYCLE", "/tokens/a") in got
    assert ("TYPE_MISMATCH", "/tokens/c/by") in got
    assert ("BY_NESTED", "/tokens/x/by") in got
    assert ("UNKNOWN_TOKEN", "/tokens/unused.alias") in got
    assert sum(1 for c, _ in got if c == "TOKEN_CYCLE") == 1


# ---------------------------------------------------------------- fix 7: --fail-on-fail

def test_fail_on_fail(cli, tmp_path):
    sp = _spec("BackgroundTransparency", 1, 0, 0.24, "Quad", "Out")
    bad = simulate(sp, "m", GenConfig(initial={"BackgroundTransparency": [0.0]}), Faults(late=0.08))
    r, obj = _run(cli, tmp_path, sp, bad, tag="bad")
    assert r.code == 0 and obj["status"] == "ok" and obj["result"]["verdict"] == "FAIL"
    r, obj = _run(cli, tmp_path, sp, bad, "--fail-on-fail", tag="bad2")
    assert r.code == 7 and obj["status"] == "failed" and obj["result"]["verdict"] == "FAIL"
    good = simulate(sp, "m", GenConfig(initial={"BackgroundTransparency": [0.0]}))
    r, obj = _run(cli, tmp_path, sp, good, "--fail-on-fail", tag="good")
    assert r.code == 0 and obj["status"] == "ok" and obj["result"]["verdict"] == "PASS"


# ---------------------------------------------------------------- fix 8: unjudged steps

def test_unjudged_steps_make_the_verdict_incomplete(cli, tmp_path, example_doc):
    d = simulate(example_doc, "panel.open", GenConfig(initial={"Size": [0.0] * 4, "BackgroundTransparency": [0.0]}))
    dp = write_json(tmp_path / "e6.json", d)
    r = cli("conform", EXAMPLE, "--motion", "panel.open", "--dump", dp, "--json")
    res = r.json["result"]
    assert res["verdict"] == "INCOMPLETE"
    assert [s["index"] for s in res["steps"]] == [0, 1, 2]
    assert [s["verdict"] for s in res["steps"]] == ["PASS", "PASS", "NOT_JUDGED"]
    assert res["not_judged"] == [2]
    h = cli("conform", EXAMPLE, "--motion", "panel.open", "--dump", dp)
    assert h.out.startswith("INCOMPLETE") and "not judged" in h.out
    # the children run judges step 2 and lists the self steps as not judged
    dc = simulate(example_doc, "panel.open", GenConfig(initial={"BackgroundTransparency": [0.0]}, children=True, child_index=1))
    res = cli("conform", EXAMPLE, "--motion", "panel.open", "--dump", write_json(tmp_path / "kids.json", dc), "--child-index", "1", "--json").json["result"]
    assert [s["verdict"] for s in res["steps"]] == ["NOT_JUDGED", "NOT_JUDGED", "PASS"]
    assert res["verdict"] == "INCOMPLETE"
    # a FAIL in a judged step is still a FAIL
    late = simulate(example_doc, "panel.open", GenConfig(initial={"Size": [0.0] * 4, "BackgroundTransparency": [0.0]}), Faults(late=0.08))
    res = cli("conform", EXAMPLE, "--motion", "panel.open", "--dump", write_json(tmp_path / "late.json", late), "--json").json["result"]
    assert res["verdict"] == "FAIL"


# ---------------------------------------------------------------- fix 9: easing reference points

# Values at alpha 0.25 / 0.5 / 0.75, worked out by hand from the commonly
# published easing formulas (easings.net / Penner; Back s = 1.70158, Elastic
# period 0.3, Bounce 7.5625 / 2.75). They are typed in, not computed by any
# code under test. Roblox does not publish its formulas: these are INFERRED
# to match the engine until a Studio run measures TweenService:GetValue.
REFERENCE = {
    ("Linear", "In"): (0.25, 0.5, 0.75),
    ("Quad", "In"): (0.0625, 0.25, 0.5625),
    ("Quad", "Out"): (0.4375, 0.75, 0.9375),
    ("Quad", "InOut"): (0.125, 0.5, 0.875),
    ("Cubic", "In"): (0.015625, 0.125, 0.421875),
    ("Cubic", "Out"): (0.578125, 0.875, 0.984375),
    ("Quart", "In"): (0.00390625, 0.0625, 0.31640625),
    ("Quint", "In"): (0.0009765625, 0.03125, 0.2373046875),
    ("Sine", "In"): (0.0761205, 0.2928932, 0.6173166),
    ("Sine", "Out"): (0.3826834, 0.7071068, 0.9238795),
    ("Circular", "In"): (0.0317542, 0.1339746, 0.3385622),
    ("Exponential", "In"): (0.0055243, 0.03125, 0.1767767),
    ("Back", "Out"): (None, 1.0876975, None),
    ("Bounce", "Out"): (None, 0.765625, None),
    ("Elastic", "Out"): (None, 1.015625, None),
}


@pytest.mark.parametrize("key", sorted(REFERENCE))
def test_easing_reference_points(key):
    from motion_specs.analyzer_bridge import load_analyzer
    from motion_specs.easing import make_ease

    ease = make_ease(load_analyzer().ease)
    style, direction = key
    for alpha, want in zip((0.25, 0.5, 0.75), REFERENCE[key]):
        if want is None:
            continue
        assert math.isclose(ease(alpha, style, direction), want, abs_tol=5e-7), (key, alpha)
        # the independent test generator agrees with the same table
        assert math.isclose(gen_ease(alpha, style, direction), want, abs_tol=5e-7), (key, alpha, "generator")
    assert ease(0.0, style, direction) == 0.0 or abs(ease(0.0, style, direction)) < 1e-9
    assert math.isclose(ease(1.0, style, direction), 1.0, abs_tol=1e-9)


def test_unresolvable_whole_pixel_end_is_never_a_pass(cli, tmp_path):
    # Exponential Out over 10 whole pixels: the last pixel step comes long
    # before the nominal end, so a 40 ms shorter duration can draw the same
    # pixels. That must not PASS (the reviewer's e1 case).
    good = _spec("Size", {"udim2": [0, 0, 0, 0]}, {"udim2": [0, 10, 0, 10]}, 0.24, "Exponential", "Out")
    for played_d in (0.18, 0.2, 0.3, 0.36):
        played = _spec("Size", {"udim2": [0, 0, 0, 0]}, {"udim2": [0, 10, 0, 10]}, played_d, "Exponential", "Out")
        dump = simulate(played, "m", GenConfig(initial={"Size": [0.0] * 4}), Faults(round_offsets=True))
        st = _run(cli, tmp_path, good, dump, tag=f"u{played_d}")[1]["result"]["steps"][0]
        assert st["verdict"] != "PASS", (played_d, st)
        c = _check(st, "end_error")
        assert c["verdict"] == "FAIL" or c.get("reason") == "END_NOT_RESOLVED", (played_d, c)
