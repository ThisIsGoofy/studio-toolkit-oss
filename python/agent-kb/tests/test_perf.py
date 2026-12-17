"""5,000-note scale test (slow). The timing table lives in docs/measurements/knowledge-tools.md."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent / "perf"))
import measure_kb  # noqa: E402


@pytest.mark.slow
def test_lint_and_bench_5000_notes(tmp_path, run_cli):
    n = 5000
    kb, qf = measure_kb.generate(tmp_path / "big", n, 100)
    t0 = time.perf_counter()
    r = run_cli("lint", kb, "--today", "2026-12-16", "--json")
    lint_s = time.perf_counter() - t0
    assert r.code == 3
    counts = r.obj["result"]["counts"]
    # Ground truth from the generator: a broken link on every 97th note, an old review date on every 50th.
    assert counts == {"BROKEN_LINK": len(range(0, n, 97)), "STALE": len(range(0, n, 50))}
    assert r.obj["result"]["notes"] == n + 1
    t0 = time.perf_counter()
    r = run_cli("bench", kb, "--queries", qf, "--json")
    bench_s = time.perf_counter() - t0
    assert r.code == 0 and r.obj["result"]["scored_queries"] == 100
    assert r.obj["result"]["notes_indexed"] == n + 1
    # Generous ceilings, to catch a regression of the size of the oversized-read bug (5.4 s lint).
    assert lint_s < 4.0, lint_s
    assert bench_s < 15.0, bench_s
    again = run_cli("bench", kb, "--queries", qf, "--json")
    assert json.loads(again.out)["result"] == r.obj["result"]
