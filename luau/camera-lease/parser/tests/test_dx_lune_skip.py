"""DX item 8: with TIG_LUNE unset, the CameraLease Lune suite skips its place-builder tests with a
printed reason (counted as skipped, exit 0 when nothing else failed) instead of failing them.
Needs a Lune binary to run the suite at all: TIG_LUNE in THIS process names it; the suite itself is
started without TIG_LUNE."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

PKG = Path(__file__).resolve().parents[2]
LUNE = os.environ.get("TIG_LUNE")
pytestmark = pytest.mark.skipif(not (LUNE and Path(LUNE).is_file()), reason="TIG_LUNE does not name a Lune binary")


def run_suite(with_lune: bool) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    if not with_lune:
        env.pop("TIG_LUNE", None)
    return subprocess.run([LUNE, "run", "tests/run_all.luau"], cwd=PKG, env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=600)


def summary(out: str) -> tuple[int, int, int]:
    m = re.search(r"^(\d+) passed, (\d+) failed, (\d+) skipped$", out, re.M)
    assert m, out[-2000:]
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def test_without_tig_lune_place_tests_skip_with_reason():
    r = run_suite(with_lune=False)
    passed, failed, skipped = summary(r.stdout)
    assert r.returncode == 0, r.stdout[-2000:]
    assert failed == 0 and skipped >= 1 and passed >= 1
    lines = [ln for ln in r.stdout.splitlines() if ln.startswith("SKIPPED ")]
    assert len(lines) == skipped
    assert all(ln.startswith("SKIPPED test_place.") and "TIG_LUNE is not set" in ln for ln in lines), lines
    assert "FAILED" not in r.stdout


def test_with_tig_lune_nothing_is_skipped():
    r = run_suite(with_lune=True)
    passed, failed, skipped = summary(r.stdout)
    assert r.returncode == 0 and failed == 0 and skipped == 0, r.stdout[-2000:]
