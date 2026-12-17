"""criteria.json schema: complete, explained, strict."""
import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest

from tweentrace_analyzer.analyze import CRITERIA_SCHEMA, DEFAULT_CRITERIA_PATH, AnalysisError, load_criteria, validate_criteria

ANALYZER = Path(__file__).resolve().parent.parent


def _default():
    return json.loads(DEFAULT_CRITERIA_PATH.read_text(encoding="utf-8"))


def test_default_file_is_complete_and_explained():
    data = load_criteria()
    for k in CRITERIA_SCHEMA:
        assert k in data, k
        if k == "owner_may_change":  # the list itself, explained in _comment
            continue
        assert isinstance(data.get(f"_why_{k}"), str) and len(data[f"_why_{k}"]) > 20, f"_why_{k}"
    # no nulls in the shipped defaults
    assert all(data[k] is not None for k in CRITERIA_SCHEMA)
    assert set(data["owner_may_change"]) <= set(CRITERIA_SCHEMA)
    assert data["offset_int_aware"] is True and data["offset_rounding"] == "auto" and data["offset_rounding_require_probe"] is True


@pytest.mark.parametrize("mutate,needle", [
    (lambda d: d.__setitem__("value_pixels", 1.0), "unknown criterion"),
    (lambda d: d.__setitem__("value_px", None), "must not be null"),
    (lambda d: d.__setitem__("start_end_within_frames", "1"), "wrong type"),
    (lambda d: d.__setitem__("value_unit", -0.1), "wrong type"),
    (lambda d: d.__setitem__("stall_max_frames", True), "wrong type"),
    (lambda d: d.__setitem__("offset_int_aware", 1), "wrong type"),
    (lambda d: d.__setitem__("offset_rounding", "bankers"), "wrong type"),
    (lambda d: d.__setitem__("overflow_expected_groups", "memory_cap"), "wrong type"),
    (lambda d: d.__setitem__("owner_may_change", ["value_px", "nope"]), "wrong type"),
    (lambda d: d.pop("uiscale_px"), "missing"),
    (lambda d: d.__setitem__("_why_nope", "text"), "unknown criterion"),
    (lambda d: d.__setitem__("_comment", 5), "comment key"),
])
def test_schema_refusals(mutate, needle):
    d = _default()
    mutate(d)
    with pytest.raises(AnalysisError) as e:
        validate_criteria(d)
    assert e.value.reason == "CRITERIA_INVALID"
    assert needle in str(e.value)


def test_owner_only_thresholds_may_be_null():
    d = _default()
    d["overhead_callback_p95_ms"] = None
    d["overhead_frame_p95_delta_ms"] = None
    assert validate_criteria(copy.deepcopy(d))["overhead_callback_p95_ms"] is None


def test_cli_refuses_bad_criteria(tmp_path):
    d = _default()
    d["value_px"] = None
    bad = tmp_path / "criteria.json"
    bad.write_text(json.dumps(d), encoding="utf-8")
    log = tmp_path / "o.txt"
    log.write_text("nothing\n", encoding="utf-8")
    p = subprocess.run([sys.executable, "-m", "tweentrace_analyzer", "analyze", str(log), "--criteria", str(bad), "--json"], cwd=ANALYZER, capture_output=True)
    assert p.returncode == 2
    assert json.loads(p.stdout)["details"]["reason"] == "CRITERIA_INVALID"
