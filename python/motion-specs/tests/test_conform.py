"""Conformance against synthetic dumps from the independent generator (gen_dump.py)."""
from __future__ import annotations

import copy
import json

import pytest

from conftest import EXAMPLE, write_json
from gen_dump import Faults, GenConfig, simulate, to_chunk_lines

PANEL0 = {"Size": [0.0, 0.0, 0.0, 0.0], "BackgroundTransparency": [0.0]}


def _dump(tmp_path, doc, motion, cfg, faults=None, name="dump.json"):
    d = simulate(doc, motion, cfg, faults)
    return write_json(tmp_path / name, d), d


def _conform(cli, spec, motion, dump, *extra):
    r = cli("conform", spec, "--motion", motion, "--dump", dump, "--json", *extra)
    return r, (r.json if r.out.strip() else None)


def _check(step, name):
    return next(c for c in step["checks"] if c["name"] == name)


@pytest.mark.parametrize("motion,initial,kw", [
    ("panel.open", {"Size": [1, 0, 1, 0], "BackgroundTransparency": [0.0]}, {}),
    ("panel.close", {"Size": [0.5, 0, 0.4, 0], "BackgroundTransparency": [0.0]}, {}),
    ("toast.in", {"Position": [0.5, 0, 1, 80], "BackgroundTransparency": [1.0]}, {}),
    ("toast.out", {"Position": [0.5, 0, 1, -24], "BackgroundTransparency": [0.0]}, {}),
    ("button.press", {"Size": [0, 120, 0, 40]}, {}),
    ("list.items_in", {"Position": [0, 30, 0, 100], "BackgroundTransparency": [0.0]}, {"children": True, "child_index": 3}),
])
@pytest.mark.parametrize("jitter,rounded", [(0.0, False), (0.25, True)])
def test_conform_perfect_trace_passes(cli, tmp_path, example_doc, motion, initial, kw, jitter, rounded):
    cfg = GenConfig(initial={k: list(map(float, v)) for k, v in initial.items()}, jitter=jitter, seed=7, **kw)
    dump, _ = _dump(tmp_path, example_doc, motion, cfg, Faults(round_offsets=rounded))
    extra = ["--child-index", "3"] if kw.get("children") else []
    r, obj = _conform(cli, EXAMPLE, motion, dump, *extra)
    assert r.code == 0, r.out + r.err
    res = obj["result"]
    # panel.open has a children step: judged in another run, so never a PASS here
    want = "INCOMPLETE" if motion == "panel.open" else "PASS"
    # button.press restores by 4 px with Back Out in 0.12 s: in whole pixels
    # every duration from about -4 ms to +64 ms draws the same pixels on these
    # frames, so its end cannot be verified (NO_DATA, never a PASS)
    unresolved = rounded and motion == "button.press"
    if unresolved:
        want = "NO_DATA"
    assert res["verdict"] == want, json.dumps(res["steps"], indent=1)[:4000]
    assert res["not_judged"] == ([2] if motion == "panel.open" else [])
    assert obj["status"] == ("empty" if want == "NO_DATA" else "ok")
    for st in [s for s in res["steps"] if s["verdict"] != "NOT_JUDGED"]:
        if unresolved and st["index"] == 1:
            assert [(c["name"], c.get("reason")) for c in st["checks"] if c["verdict"] != "PASS"] == [("end_error", "END_NOT_RESOLVED")]
            continue
        assert st["verdict"] == "PASS"
        assert st["checks"], "a PASS needs checks"
        assert st["frames_scored"] > 0
        if not rounded:
            # same frames, same threshold: an exact trace scores exactly 0
            assert st["start_error"] == 0.0
            assert st["end_error"] in (0.0, None)
            assert st["end_error"] is not None or "end_judged_by" in st
        else:
            assert abs(st["start_error"]) <= 1.5 / 60
    assert res["device_class"] == "desktop-studio"


def test_conform_perfect_trace_via_log_chunks(cli, tmp_path, example_doc):
    d = simulate(example_doc, "panel.open", GenConfig(initial=copy.deepcopy(PANEL0), jitter=0.1))
    other = simulate(example_doc, "toast.in", GenConfig(initial={"Position": [0.5, 0, 1, 80], "BackgroundTransparency": [1.0]}, run="r2"))
    lines = ["12:00:00.000  -- Studio log noise --"]
    lines += to_chunk_lines(d, prefix="12:00:01.000  ") + to_chunk_lines(other, prefix="12:00:02.000  ")
    log = tmp_path / "Output.txt"
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    r, obj = _conform(cli, EXAMPLE, "panel.open", log)
    assert r.code == 0, r.out + r.err
    assert obj["result"]["verdict"] == "INCOMPLETE" and all(s["verdict"] == "PASS" for s in obj["result"]["steps"][:2])
    assert obj["params"]["run"] == "r1"  # the only run that played panel.open


def test_conform_late_start_and_wrong_easing_fail(cli, tmp_path, example_doc):
    cfg = GenConfig(initial=copy.deepcopy(PANEL0))
    late = 0.05
    dump, _ = _dump(tmp_path, example_doc, "panel.open", cfg, Faults(late=late), "late.json")
    r, obj = _conform(cli, EXAMPLE, "panel.open", dump)
    assert r.code == 0
    res = obj["result"]
    assert res["verdict"] == "FAIL"
    for st in [s for s in res["steps"] if s["verdict"] != "NOT_JUDGED"]:
        c = _check(st, "start_error")
        assert c["verdict"] == "FAIL"
        # recovered to within one frame of the injected lateness
        assert abs(c["measured"] - late) <= 1 / 60 + 1e-9, c
        assert abs(st["start_error_raw"] - late) <= 1 / 60 + 1e-9
    # whole-pixel offsets do not hide a late start (toast.in moves Position offsets)
    tcfg = GenConfig(initial={"Position": [0.5, 0, 1, 80], "BackgroundTransparency": [1.0]})
    dump, _ = _dump(tmp_path, example_doc, "toast.in", tcfg, Faults(late=0.05, round_offsets=True), "late-rounded.json")
    res = _conform(cli, EXAMPLE, "toast.in", dump)[1]["result"]
    pos = res["steps"][0]
    assert pos["offset_rounding"] == "round" and pos["offset_rounding_source"] == "probe"
    assert _check(pos, "start_error")["verdict"] == "FAIL" and res["verdict"] == "FAIL"
    assert _check(pos, "end_error")["verdict"] == "FAIL" and abs(pos["end_error"] - 0.05) <= 1 / 60 + 1e-9
    # a late start inside the tolerance passes (start_ms 20)
    dump, _ = _dump(tmp_path, example_doc, "panel.open", cfg, Faults(late=0.004), "slightly-late.json")
    assert _conform(cli, EXAMPLE, "panel.open", dump)[1]["result"]["verdict"] == "INCOMPLETE"  # all judged steps PASS

    # wrong easing: Linear instead of Quad Out, timing exact
    dump, _ = _dump(tmp_path, example_doc, "panel.open", cfg, Faults(ease_override=("Linear", "In")), "linear.json")
    res = _conform(cli, EXAMPLE, "panel.open", dump)[1]["result"]
    assert res["verdict"] == "FAIL"
    size = res["steps"][0]
    assert _check(size, "value_error_unit")["verdict"] == "FAIL"
    assert size["value_errors_aligned"]["unit"]["max"] > 0.05   # Quad Out vs Linear on 0.5 scale: max 0.125
    # the wrong direction (In instead of Out) fails too
    dump, _ = _dump(tmp_path, example_doc, "panel.open", cfg, Faults(ease_override=("Quad", "In")), "quadin.json")
    assert _conform(cli, EXAMPLE, "panel.open", dump)[1]["result"]["verdict"] == "FAIL"


def test_conform_never_moved_and_stall_fail(cli, tmp_path, example_doc):
    cfg = GenConfig(initial=copy.deepcopy(PANEL0))
    dump, _ = _dump(tmp_path, example_doc, "panel.open", cfg, Faults(never=True), "never.json")
    res = _conform(cli, EXAMPLE, "panel.open", dump)[1]["result"]
    assert res["verdict"] == "FAIL"
    assert _check(res["steps"][0], "start_error")["reason"] == "NEVER_MOVED"
    # frozen half way: a stall and a missed arrival
    dump, _ = _dump(tmp_path, example_doc, "panel.open", cfg, Faults(freeze_after=0.1), "freeze.json")
    res = _conform(cli, EXAMPLE, "panel.open", dump)[1]["result"]
    st = res["steps"][0]
    assert res["verdict"] == "FAIL"
    assert st["stall_frames"] >= 5
    assert _check(st, "end_error")["reason"] == "NEVER_ARRIVED"
    # button.press has a stall_frames limit: a stall is judged there
    dump, _ = _dump(tmp_path, example_doc, "button.press", GenConfig(initial={"Size": [0, 120, 0, 40]}), Faults(freeze_after=0.05), "bp.json")
    res = _conform(cli, EXAMPLE, "button.press", dump)[1]["result"]
    assert any(c["name"] == "stall_frames" and c["verdict"] == "FAIL" for s in res["steps"] for c in s["checks"])


def test_conform_no_data(cli, tmp_path, example_doc):
    cfg = GenConfig(initial=copy.deepcopy(PANEL0))
    d = simulate(example_doc, "panel.open", cfg)
    # 1. no marker for this motion
    d1 = copy.deepcopy(d)
    d1["rows"] = [r for r in d1["rows"] if r[0] != "M"]
    p = write_json(tmp_path / "nomark.json", d1)
    r, obj = _conform(cli, EXAMPLE, "panel.open", p)
    assert r.code == 0 and obj["status"] == "empty"
    assert obj["result"]["verdict"] == "NO_DATA" and obj["result"]["reason"] == "MARK_NOT_FOUND"
    r, _ = _conform(cli, EXAMPLE, "panel.open", p, "--fail-empty")
    assert r.code == 5
    # 2. the property was not tracked
    d2 = copy.deepcopy(d)
    d2["tracks"][0]["props"] = ["Size", "Rotation"]
    d2["tracks"][0]["kinds"] = ["udim2", "number"]
    d2["rows"] = [r for r in d2["rows"] if not (r[0] == "C" and r[4] == 2)]
    res = _conform(cli, EXAMPLE, "panel.open", write_json(tmp_path / "untracked.json", d2))[1]["result"]
    assert res["verdict"] == "NO_DATA"
    assert res["steps"][1]["reason"] == "PROPERTY_NOT_TRACKED"
    # 3. recording stopped before the motion ended: never PASS
    d3 = copy.deepcopy(d)
    t0 = next(r[2] for r in d3["rows"] if r[0] == "M")
    d3["rows"] = [r for r in d3["rows"] if r[2] <= t0 + 0.1]
    res = _conform(cli, EXAMPLE, "panel.open", write_json(tmp_path / "short.json", d3))[1]["result"]
    assert res["verdict"] == "NO_DATA"
    assert all(s["verdict"] != "PASS" for s in res["steps"])
    # 4. an empty recording
    d4 = copy.deepcopy(d)
    d4["rows"] = []
    res = _conform(cli, EXAMPLE, "panel.open", write_json(tmp_path / "empty.json", d4))[1]["result"]
    assert res["verdict"] == "NO_DATA"


def test_conform_overflow(cli, tmp_path, example_doc):
    cfg = GenConfig(initial=copy.deepcopy(PANEL0))
    full = simulate(example_doc, "panel.open", cfg)
    t0_index = next(i for i, r in enumerate(full["rows"]) if r[0] == "M")
    cfg.max_rows = t0_index + 12  # overflow a few frames into the motion
    p, d = _dump(tmp_path, example_doc, "panel.open", cfg, name="overflow.json")
    assert d["overflow"] is True and len(d["rows"]) == cfg.max_rows
    r, obj = _conform(cli, EXAMPLE, "panel.open", p)
    assert r.code == 3, r.out
    assert obj["status"] == "partial"
    assert obj["result"]["verdict"] != "PASS"
    assert "OVERFLOW" in {w["code"] for w in obj["warnings"]}
    # overflow long after the motion: the motion is judged, input still flagged
    cfg.max_rows = len(full["rows"]) - 3
    p, d = _dump(tmp_path, example_doc, "panel.open", cfg, name="late-overflow.json")
    r, obj = _conform(cli, EXAMPLE, "panel.open", p)
    assert obj["result"]["verdict"] == "INCOMPLETE"
    assert "OVERFLOW" in {w["code"] for w in obj["warnings"]}


def test_conform_device_class(cli, tmp_path, example_doc):
    # another device class is echoed as recorded
    p, _ = _dump(tmp_path, example_doc, "panel.open", GenConfig(initial=copy.deepcopy(PANEL0), device_class="emulator"), name="emu.json")
    obj = _conform(cli, EXAMPLE, "panel.open", p)[1]
    assert obj["result"]["device_class"] == "emulator"
    p, _ = _dump(tmp_path, example_doc, "panel.open", GenConfig(initial=copy.deepcopy(PANEL0), device_class="physical", is_studio=False), name="phys.json")
    assert _conform(cli, EXAMPLE, "panel.open", p)[1]["result"]["device_class"] == "physical"
    # a label the dump's own meta contradicts is refused
    p, _ = _dump(tmp_path, example_doc, "panel.open", GenConfig(initial=copy.deepcopy(PANEL0), device_class="physical", is_studio=True), name="liar.json")
    r, obj = _conform(cli, EXAMPLE, "panel.open", p)
    assert r.code == 2 and obj["details"]["reason"] == "DEVICE_LABEL_CONTRADICTED"
    # missing device class: refused like the analyzer does
    d = simulate(example_doc, "panel.open", GenConfig(initial=copy.deepcopy(PANEL0)))
    del d["meta"]["device_class"]
    r, obj = _conform(cli, EXAMPLE, "panel.open", write_json(tmp_path / "nolabel.json", d))
    assert r.code == 2 and obj["details"]["reason"] == "DEVICE_CLASS_MISSING"
    # two runs of different classes in one log: never merged, --run picks one
    a = simulate(example_doc, "panel.open", GenConfig(initial=copy.deepcopy(PANEL0), run="desk"))
    b = simulate(example_doc, "panel.open", GenConfig(initial=copy.deepcopy(PANEL0), run="emu", device_class="emulator"))
    log = tmp_path / "mixed.log"
    log.write_text("\n".join(to_chunk_lines(a) + to_chunk_lines(b)), encoding="utf-8")
    r, obj = _conform(cli, EXAMPLE, "panel.open", log)
    assert r.code == 2 and obj["details"]["reason"] == "MIXED_DEVICE_CLASSES"
    r, obj = _conform(cli, EXAMPLE, "panel.open", log, "--run", "emu")
    assert r.code == 0 and obj["result"]["device_class"] == "emulator" and obj["result"]["run"] == "emu"
    r, obj = _conform(cli, EXAMPLE, "panel.open", log, "--run", "nope")
    assert r.code == 2


def test_conform_bad_dumps(cli, tmp_path, example_doc):
    d = simulate(example_doc, "panel.open", GenConfig(initial=copy.deepcopy(PANEL0)))
    lines = to_chunk_lines(d)
    # a missing chunk is refused (never a partial parse)
    p = tmp_path / "missing-chunk.log"
    p.write_text("\n".join(lines[:1] + lines[2:]), encoding="utf-8")
    r, obj = _conform(cli, EXAMPLE, "panel.open", p)
    assert r.code == 2 and obj["details"]["reason"] == "MISSING_CHUNKS"
    # duplicate keys inside a dump
    text = json.dumps(d).replace('"run": "r1"', '"run": "r1", "run": "r2"', 1)
    p = tmp_path / "dupkey.json"
    p.write_text(text, encoding="utf-8")
    assert _conform(cli, EXAMPLE, "panel.open", p)[0].code == 2
    # malformed rows, wrong schema, nothing at all
    for i, bad in enumerate([
        {**d, "rows": [["F", "x", 1.0, 0.016]]},
        {**d, "rows": "nope"},
        {**d, "schema": "something-else/v0"},
        {**d, "tracks": [{"id": 1, "name": "T", "props": ["Size"], "kinds": []}]},
    ]):
        r, obj = _conform(cli, EXAMPLE, "panel.open", write_json(tmp_path / f"bad{i}.json", bad))
        assert r.code == 2 and obj["code"] == "INPUT_UNSUPPORTED", (i, r.out)
    p = tmp_path / "nothing.log"
    p.write_text("no trace here\n", encoding="utf-8")
    assert _conform(cli, EXAMPLE, "panel.open", p)[0].code == 2
    # unknown motion, unknown object, ambiguous object
    p = write_json(tmp_path / "ok.json", d)
    assert _conform(cli, EXAMPLE, "no.such.motion", p)[0].code == 2
    assert _conform(cli, EXAMPLE, "panel.open", p, "--object", "Nope")[0].code == 2
    two = simulate(example_doc, "panel.open", GenConfig(initial=copy.deepcopy(PANEL0), extra_objects=["Other"]))
    p2 = write_json(tmp_path / "two.json", two)
    r, obj = _conform(cli, EXAMPLE, "panel.open", p2)
    assert r.code == 2 and "--object" in obj["message"]
    r, obj = _conform(cli, EXAMPLE, "panel.open", p2, "--object", "Target")
    assert obj["result"]["verdict"] == "INCOMPLETE" and obj["result"]["steps"][0]["verdict"] == "PASS"


def test_conform_non_finite_and_gone(cli, tmp_path, example_doc):
    d = simulate(example_doc, "panel.open", GenConfig(initial=copy.deepcopy(PANEL0)))
    t0 = next(r[2] for r in d["rows"] if r[0] == "M")
    for r in d["rows"]:
        if r[0] == "C" and r[4] == 2 and r[2] > t0 + 0.08:
            r[5] = "NaN"
            break
    obj = _conform(cli, EXAMPLE, "panel.open", write_json(tmp_path / "nan.json", d))[1]
    assert obj["result"]["verdict"] == "FAIL"
    assert "NON_FINITE_VALUE" in {w["code"] for w in obj["warnings"]}
    # the object destroyed during the motion: no PASS from frames after it was gone
    p, _ = _dump(tmp_path, example_doc, "panel.open", GenConfig(initial=copy.deepcopy(PANEL0), gone_at=100.15), name="gone.json")
    obj = _conform(cli, EXAMPLE, "panel.open", p)[1]
    assert obj["result"]["verdict"] in ("NO_DATA", "FAIL")
    assert "OBJECT_GONE" in {w["code"] for w in obj["warnings"]}


def test_conform_occurrences(cli, tmp_path, example_doc):
    p, _ = _dump(tmp_path, example_doc, "button.press", GenConfig(initial={"Size": [0, 120, 0, 40]}, plays=3, play_gap=0.5), name="three.json")
    for occ in ("1", "2", "3"):
        r, obj = _conform(cli, EXAMPLE, "button.press", p, "--occurrence", occ)
        assert obj["result"]["verdict"] == "PASS", (occ, obj["result"])
        assert obj["result"]["marks_found"] == 3
    r, obj = _conform(cli, EXAMPLE, "button.press", p, "--occurrence", "4")
    assert obj["result"]["verdict"] == "NO_DATA"


def test_conform_needs_tolerance(cli, tmp_path, example_doc):
    doc = copy.deepcopy(example_doc)
    del doc["motions"]["panel.open"]["tolerance"]
    spec = write_json(tmp_path / "notol.motion.json", doc)
    p, _ = _dump(tmp_path, example_doc, "panel.open", GenConfig(initial=copy.deepcopy(PANEL0)))
    r, obj = _conform(cli, spec, "panel.open", p)
    assert r.code == 2 and "tolerance" in obj["message"]


@pytest.mark.parametrize("style", ["Linear", "Quad", "Quart", "Quint", "Exponential", "Circular", "Cubic", "Sine", "Bounce", "Back", "Elastic"])
@pytest.mark.parametrize("direction", ["In", "Out", "InOut"])
def test_conform_every_style(cli, tmp_path, style, direction):
    if style == "Elastic" and direction == "InOut":
        pytest.skip("Elastic InOut: published variants differ (INFERRED constants); not a conformance claim")
    doc = {
        "schema": "tig.motion-spec/v0", "name": "styles",
        "motions": {"spin": {"steps": [{"property": "Rotation", "from": 0, "to": 90, "duration": 0.5,
                                        "ease": {"style": style, "direction": direction}}],
                             "tolerance": {"start_ms": 20, "end_ms": 20, "value_deg": 0.01}}},
    }
    spec = write_json(tmp_path / "s.motion.json", doc)
    p, _ = _dump(tmp_path, doc, "spin", GenConfig(initial={"Rotation": [0.0]}, jitter=0.2))
    obj = _conform(cli, spec, "spin", p)[1]
    assert obj["result"]["verdict"] == "PASS", obj["result"]["steps"]
