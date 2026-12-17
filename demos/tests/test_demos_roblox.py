"""Runs every Roblox demo (demos/roblox/<demo>/run.py) and asserts it exits 0.

Each demo regenerates its out/ folder from nothing and checks its own expected outcome, so exit 0
means every check passed. Demos that need Lune are skipped (with the reason) when Lune is not found
(TIG_LUNE, else `lune` on PATH); studio-skills also needs bash and ffmpeg for its dry runs.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DEMOS = ROOT / "demos" / "roblox"
NEEDS_LUNE = {"inspection", "camera-conflict", "studio-skills"}
ALL = ["inspection", "camera-conflict", "motion-conformance", "asset-validation", "studio-skills"]


def _lune() -> str | None:
    c = os.environ.get("TIG_LUNE") or shutil.which("lune")
    return c if c and Path(c).is_file() else None


@pytest.mark.parametrize("demo", ALL)
def test_demo_runs_and_checks_pass(demo: str) -> None:
    if demo in NEEDS_LUNE and not _lune():
        pytest.skip("Lune not found: set TIG_LUNE to the Lune 0.10.5 binary")
    r = subprocess.run([sys.executable, str(DEMOS / demo / "run.py")], cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=900)
    if r.returncode == 77:
        pytest.skip(r.stdout.strip().splitlines()[-1] if r.stdout.strip() else "demo skipped")
    assert r.returncode == 0, f"{demo} exit {r.returncode}\n{r.stdout[-4000:]}\n{r.stderr[-2000:]}"
    out = DEMOS / demo / "out"
    status = json.loads((out / "demo-status.json").read_text(encoding="utf-8"))
    assert status["passed"] and status["checks"], status
    html = (out / "index.html").read_text(encoding="utf-8")
    assert "<svg" in html and "not Roblox engine measurements" in html
    # offline page: nothing loaded from the network (links to documentation are allowed)
    for bad in ("<script src", "<link ", "@import", "src=\"http"):
        assert bad not in html, f"{demo}: page loads something external ({bad})"


@pytest.mark.parametrize("demo", ALL)
def test_committed_preview_is_small_and_has_no_machine_paths(demo: str) -> None:
    p = DEMOS / demo / "preview.svg"
    assert p.is_file(), f"{demo}: preview.svg missing (run the demo with --update-preview)"
    data = p.read_bytes()
    assert len(data) < 300_000
    text = data.decode("utf-8")
    for marker in (":\\", ":/Users", "/home/", "/Users/"):
        assert marker not in text, f"{demo}: preview contains a machine path ({marker})"
