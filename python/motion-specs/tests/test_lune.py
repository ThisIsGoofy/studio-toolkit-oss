"""Lune tests and the offline end-to-end run (TIG_LUNE names the Lune binary)."""
from __future__ import annotations

import copy
import subprocess

import pytest

from conftest import EXAMPLE, LUAU_PKG, lune_path, write_json

pytestmark = pytest.mark.needs_lune


@pytest.fixture
def lune():
    p = lune_path()
    if not p:
        pytest.skip("TIG_LUNE is not set to the Lune binary")
    return p


def _lune(lune, *args):
    return subprocess.run([lune, "run", *args], cwd=LUAU_PKG, capture_output=True, text=True, encoding="utf-8", timeout=300)


def test_lune_unit_tests(lune):
    p = _lune(lune, "tests/run_all.luau")
    assert p.returncode == 0, p.stdout + p.stderr
    for name in ("play_creates_expected_tweeninfo", "stagger_order", "by_values_resolved_at_play", "cancel_stops_all_steps", "marks_trace"):
        assert f"PASSED test_motion.{name}" in p.stdout


@pytest.mark.parametrize("fault,verdict", [("none", "PASS"), ("late", "FAIL")])
def test_end_to_end_compiled_tokens_recorded_and_judged(cli, lune, tmp_path, fault, verdict):
    """compile -> Motion.luau plays the compiled data on a simulated engine while
    the real TweenTrace recorder samples -> TTRACE lines -> conform."""
    assert cli("compile", EXAMPLE, "--out", tmp_path).code == 0
    p = _lune(lune, "tests/e2e_trace.luau", str(tmp_path / "MotionTokens.luau"), fault)
    assert p.returncode == 0, p.stderr
    log = tmp_path / "output.txt"
    log.write_text(p.stdout, encoding="utf-8")
    for run, motion, extra in [("e2e-panel", "panel.open", []), ("e2e-button", "button.press", []),
                               ("e2e-toast", "toast.in", []), ("e2e-list", "list.items_in", ["--child-index", "1"])]:
        r = cli("conform", EXAMPLE, "--motion", motion, "--dump", log, "--run", run, "--json", *extra)
        assert r.code in (0, 5) and r.json is not None, r.out + r.err
        res = r.json["result"]
        want = "INCOMPLETE" if (verdict == "PASS" and motion == "panel.open") else verdict
        if verdict == "PASS" and motion == "button.press":
            # Lune truncates UDim2 offsets (probed in e2e_trace.luau and declared):
            # a 4 px Back Out restore cannot show its duration in whole pixels
            want = "NO_DATA"
            assert {c.get("reason") for s in res["steps"] for c in s["checks"] if c["verdict"] != "PASS"} == {"END_NOT_RESOLVED"}
        assert res["verdict"] == want, (motion, res["steps"])
        assert all(s.get("offset_rounding") in (None, "trunc") for s in res["steps"])
        assert res["device_class"] == "desktop-studio"
        if fault == "late":
            assert any(c["name"] == "start_error" and c["verdict"] == "FAIL" for s in res["steps"] for c in s["checks"])



def test_end_to_end_scheduled_chained_step_starts_within_a_frame(cli, lune, tmp_path):
    """The same run with the engine adapter's scheduler on: Motion starts
    button.press step 2 (chained on Size) when its time comes and step 1 has
    ended, not at play() with a DelayTime. Its start is frame-quantized: at
    most one frame (60 fps here) late, inside start_ms. Its end follows the
    same shift and is reported, not judged here (see luau/motion-specs/README.md).
    Motions with no chained step are judged exactly as without the scheduler."""
    assert cli("compile", EXAMPLE, "--out", tmp_path).code == 0
    p = _lune(lune, "tests/e2e_trace.luau", str(tmp_path / "MotionTokens.luau"), "none", "on")
    assert p.returncode == 0, p.stderr
    log = tmp_path / "output.txt"
    log.write_text(p.stdout, encoding="utf-8")
    for run, motion, extra, want in [("e2e-panel", "panel.open", [], "INCOMPLETE"), ("e2e-toast", "toast.in", [], "PASS"),
                                     ("e2e-list", "list.items_in", ["--child-index", "1"], "PASS")]:
        r = cli("conform", EXAMPLE, "--motion", motion, "--dump", log, "--run", run, "--json", *extra)
        assert r.json is not None, r.out + r.err
        assert r.json["result"]["verdict"] == want, (motion, r.json["result"]["steps"])
    r = cli("conform", EXAMPLE, "--motion", "button.press", "--dump", log, "--run", "e2e-button", "--json")
    assert r.json is not None, r.out + r.err
    s1, s2 = r.json["result"]["steps"]
    assert s1["verdict"] == "PASS" and s1["start_error"] == 0.0
    assert {c["name"]: c["verdict"] for c in s2["checks"]}["start_error"] == "PASS"
    assert 0.0 < s2["start_error"] <= 1 / 60 + 1e-9, s2
    assert s2["value_errors_aligned"]["px"]["max"] == 0.0
    assert s2["final_value"] == [0.0, 120.0, 0.0, 40.0]

def test_compiled_unicode_module_loads_in_lune(cli, lune, tmp_path, example_doc):
    doc = copy.deepcopy(example_doc)
    doc["motions"]["панель.открыть"] = doc["motions"].pop("panel.open")
    doc["motions"]["ボタン.押す"] = doc["motions"].pop("button.press")
    spec = write_json(tmp_path / "u.motion.json", doc)
    assert cli("compile", spec, "--out", tmp_path).code == 0
    script = tmp_path / "load.luau"
    script.write_text(
        'local fs = require("@lune/fs")\nlocal luau = require("@lune/luau")\nlocal process = require("@lune/process")\n'
        'local t = luau.load(fs.readFile(process.args[1]))()\n'
        'local names = {}\nfor k in t.motions do table.insert(names, k) end\ntable.sort(names)\n'
        'print(t.schema .. "|" .. table.concat(names, ",") .. "|" .. t.motions["ボタン.押す"].steps[2].delay)\n',
        encoding="utf-8",
    )
    p = subprocess.run([lune, "run", str(script), str(tmp_path / "MotionTokens.luau")], capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert p.returncode == 0, p.stderr
    assert "tig.motion-tokens/v0|" in p.stdout
    assert "панель.открыть" in p.stdout and "ボタン.押す" in p.stdout and p.stdout.strip().endswith("|0.08")
