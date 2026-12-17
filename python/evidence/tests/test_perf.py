"""Memory stays bounded while hashing large artifacts (slow)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import base_record, write_record

CHILD = Path(__file__).resolve().parent / "perf" / "_child.py"


def _verify_peak(tmp_path: Path, mb: int) -> dict:
    root = tmp_path / f"root{mb}"
    root.mkdir()
    block = os.urandom(1024 * 1024)
    import hashlib
    h = hashlib.sha256()
    with open(root / "big.bin", "wb") as fh:
        for _ in range(mb):
            fh.write(block)
            h.update(block)
    rec = base_record(artifacts=[{"path": "big.bin", "sha256": h.hexdigest(), "size": mb * 1024 * 1024}])
    path = write_record(tmp_path / f"r{mb}.json", rec)
    cp = subprocess.run([sys.executable, str(CHILD), "verify", "--json", str(path), "--root", str(root)],
                        capture_output=True, text=True, encoding="utf-8", timeout=600)
    line = [ln for ln in cp.stderr.splitlines() if ln.startswith("MEASURE ")][-1]
    info = json.loads(line[len("MEASURE "):])
    assert info["exit_code"] == 3, cp.stdout
    assert json.loads(cp.stdout)["result"]["identity_verified"] is True
    (root / "big.bin").unlink()
    return info


@pytest.mark.slow
def test_verify_memory_does_not_grow_with_artifact_size(tmp_path):
    small = _verify_peak(tmp_path, 8)
    large = _verify_peak(tmp_path, 128)
    if small["peak_rss_bytes"] is None or large["peak_rss_bytes"] is None:
        pytest.skip("peak memory is not measurable on this platform")
    growth = large["peak_rss_bytes"] - small["peak_rss_bytes"]
    assert growth < 16 * 1024 * 1024, (small, large)
    assert large["peak_rss_bytes"] < 200 * 1024 * 1024, large
