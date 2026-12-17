"""Cross-language: chunks written by the real Luau recorder/encoder under
Lune are reassembled and analyzed by the Python analyzer."""
import json
import subprocess
from pathlib import Path

import pytest

from conftest import lune_path
from tweentrace_analyzer import analyze_dumps, load_criteria, read_runs

KIT = Path(__file__).resolve().parent.parent.parent

pytestmark = pytest.mark.needs_lune


@pytest.mark.skipif(lune_path() is None, reason="TIG_LUNE does not name a Lune binary")
def test_lune_encoded_dump_is_analyzed():
    target = "out/_interop.txt"
    p = subprocess.run([lune_path(), "run", "tests/emit_sample.luau", target], cwd=KIT, capture_output=True)
    assert p.returncode == 0, p.stderr.decode("utf-8", "replace")
    path = KIT / target
    try:
        runs = read_runs(path)
        dump = runs["lune-interop-1"]
        assert dump["meta"]["label"] == "interop café 日本 🙂\u2028\u00a0\u3000end"
        assert not any(c in path.read_text(encoding="utf-8") for c in "\u2028\u00a0\u3000")
        res = analyze_dumps(runs, load_criteria())
        s = res["scenarios"][0]
        g = s["segments"][0]
        play = dump["tweens"][0]["play_t"]
        frames = [r for r in dump["rows"] if r[0] == "F"]
        # first change is the first frame after play_t; last change at the
        # first frame at or after play_t + duration
        first = min(r[2] for r in frames if r[2] > play)
        last = min(r[2] for r in frames if r[2] >= play + 0.5)
        assert g["start_error"] == pytest.approx(first - play, abs=1e-12)
        assert g["end_error"] == pytest.approx(last - (play + 0.5), abs=1e-12)
        # Lune's UDim2 stores offsets as integers (as the engine does), so the
        # raw error vs the float expectation is below 1 px, and zero once the
        # integer storage is allowed for
        assert g["value_errors"]["px"]["max"] < 1.0
        assert g["value_errors"]["px_int_aware"]["max"] < 1e-9
        # Lune's UDim2, probed by the v2 tween probe (the sample writes its tween values through UDim2.new)
        assert (g["offset_rounding"], g["offset_rounding_source"]) == ("trunc", "tween_probe")
        assert s["offset_probes"]["verified"] is True and s["offset_probes"]["analyzer_classification"]["mode"] == "trunc"
        assert g["frames_scored"] > g["changes"] - 1
        assert all(float(r[5][1]).is_integer() for r in dump["rows"] if r[0] == "C")
        assert s["frames"]["frames"] == 60 and s["frames"]["gap_count"] == 0
    finally:
        if path.exists():
            path.unlink()


@pytest.mark.skipif(lune_path() is None, reason="TIG_LUNE does not name a Lune binary")
def test_lune_control_lines_are_collected(tmp_path):
    """RunnerCore's START/PROGRESS/DONE lines, written by Luau, are what the
    Python collector looks for."""
    import sys
    target = "out/_interop_collect.txt"
    p = subprocess.run([lune_path(), "run", "tests/emit_sample.luau", target], cwd=KIT, capture_output=True)
    assert p.returncode == 0, p.stderr.decode("utf-8", "replace")
    path = KIT / target
    try:
        q = subprocess.run([sys.executable, "-m", "tweentrace_analyzer", "collect", "--log", str(path), "--out", str(tmp_path / "o"), "--timeout", "2", "--json"],
                           cwd=KIT / "analyzer", capture_output=True)
        assert q.returncode == 0, q.stderr.decode("utf-8", "replace")
        env = json.loads(q.stdout)
        assert env["session"]["session"] == "lune-interop" and env["finished"] is True and env["problems"] == []
        assert env["summary"] and env["session"]["done"]["n"] == 1
    finally:
        if path.exists():
            path.unlink()
