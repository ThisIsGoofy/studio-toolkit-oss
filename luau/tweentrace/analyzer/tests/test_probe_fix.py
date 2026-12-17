"""Stream tt-probe: the two measurement-tool defects found by the second real
desktop Studio run (session 6b2301951212, Studio 0.751, frame_step kit).

Fixture: fixtures/desktop-6b2301951212-reduced.txt, ONE of its 44 runs
(6b2301951212-014, easing.cubic_inout; 86 chunk lines copied unchanged from
the second desktop run's chunks file, sha256 f77b1988...5f96).
That run showed every symptom: tween probe "unknown", value_error_px and
layout_error_px 1.0 under the constructor probe's trunc, start_error -0.0184,
end_error -0.0504 and stall_frames 23.

D1: the v1 tween probe never saw its tween move (8 of 8 reads were 0), so it
said "unknown" and the analyzer silently used the constructor probe (trunc).
Now the constructor probe is never used for tween values; without a usable
tween probe the rule is inferred, flagged, and the integer-aware checks are
NO_DATA (criteria offset_rounding_require_probe), never PASS.

D2: stall_frames counted the frames after the tween had ended, where recorded
and expected values both sat at the final value (the expected last step landed
one frame after the recorded one under the wrong rule).
"""
from __future__ import annotations

import copy
import hashlib
from pathlib import Path

import pytest

from tweentrace_analyzer import load_criteria
from tweentrace_analyzer.analyze import analyze_dumps
from tweentrace_analyzer.transport import read_runs

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "desktop-6b2301951212-reduced.txt"


@pytest.fixture(scope="module")
def rerun():
    return read_runs(FIXTURE)


def _one(runs, criteria):
    s = analyze_dumps(copy.deepcopy(runs), criteria)["scenarios"][0]
    return s, s["segments"][0], {c["name"]: c for c in s["checks"]}


def test_fixture_is_the_real_rerun(rerun):
    assert hashlib.sha256(FIXTURE.read_bytes()).hexdigest() == "7dd20d588ea5ddeeeff08a9e695467f0b8a6d9fbaa55d4f684a6bc0af4931913"
    assert sorted(rerun) == ["6b2301951212-014"]
    d = rerun["6b2301951212-014"]
    assert d["meta"]["scenario"] == "easing.cubic_inout" and d["meta"]["is_studio"] is True
    assert d["expected_time_base"] == "frame_step"
    # what the v1 probe actually read: 0 every time, while the exact value was
    # 0.46..1.76 px away from 0 (D1)
    tp = d["meta"]["tween_offset_probe"]
    assert tp["mode"] == "unknown" and len(tp["pairs"]) == 8
    assert all(p[1] == 0 for p in tp["pairs"])
    assert d["meta"]["offset_probe"]["mode"] == "trunc"


def test_d1_constructor_probe_is_not_used_when_the_tween_probe_failed(rerun):
    s, g, checks = _one(rerun, load_criteria())
    probes = s["offset_probes"]
    assert probes["used"] is None and probes["constructor"] == "trunc"
    assert probes["legacy"] == {"format": "v1_pairs", "reads": 8, "reads_moved": 0, "reads_expected_to_move": 6}
    assert "never moved" in probes["reason"]
    # the rule is still reported, inferred from the frames and flagged as such
    assert g["offset_rounding_source"] == "inferred_not_trusted"
    assert g["offset_rounding"] == "round" and g["offset_rounding_match"] == 1.0
    # integer-aware checks: no data, never a PASS (before the fix: FAIL 1.0 from trunc)
    for name in ("t1.value_error_px", "t1.layout_error_px", "t1.start_error", "t1.end_error"):
        assert checks[name]["verdict"] == "NO_DATA", (name, checks[name])
    assert "px_int_aware" not in g["value_errors"]
    assert g["value_errors"]["px"]["max"] < 0.51  # the raw error is still reported
    assert s["verdict"] == "INCOMPLETE"


def test_d2_no_stall_after_the_final_value(rerun):
    # the original quantisation (trunc) reproduced with a criteria COPY: the
    # stall of 23 frames after the end is gone; the one-frame shifts of the
    # first and last expected steps that trunc causes still FAIL
    c = dict(load_criteria(), offset_rounding="trunc")
    s, g, checks = _one(rerun, c)
    assert g["stall_frames"] == 0  # before the fix: 23
    assert checks["t1.stall_frames"]["verdict"] == "PASS"
    assert checks["t1.start_error"]["verdict"] == "FAIL" and checks["t1.start_error"]["measured"] == pytest.approx(-0.0184, abs=5e-4)
    assert checks["t1.end_error"]["verdict"] == "FAIL" and checks["t1.end_error"]["measured"] == pytest.approx(-0.0504, abs=5e-4)
    assert checks["t1.value_error_px"]["verdict"] == "FAIL"


def test_d2_start_end_failures_come_from_the_rounding_rule(rerun):
    # with round-to-nearest (what the frames show, 100 % match) the same data
    # has no start, end, stall or value failure: those FAILs were the tool's
    # rule, not the engine. Diagnostic copy of the criteria only.
    c = dict(load_criteria(), offset_rounding="round")
    s, g, checks = _one(rerun, c)
    for name in ("t1.start_error", "t1.end_error", "t1.value_error_px", "t1.layout_error_px", "t1.stall_frames"):
        assert checks[name]["verdict"] == "PASS", (name, checks[name])
        assert checks[name]["measured"] == 0.0
    assert s["verdict"] == "PASS"
