"""DX item 10: the tests' generated media and temporary folders live outside the repository (one
folder per run in the system temp directory, removed when the run ends)."""
from __future__ import annotations

import tempfile
from pathlib import Path

import conftest

REPO = Path(__file__).resolve().parents[3]


def outside(p: Path) -> bool:
    r = Path(p).resolve()
    return r != REPO and REPO not in r.parents


def test_generated_folder_is_outside_the_repository(tmp_path):
    assert outside(conftest.GEN), conftest.GEN
    assert outside(tmp_path), tmp_path
    assert Path(conftest.GEN).resolve().is_relative_to(Path(tempfile.gettempdir()).resolve())


def test_perf_measurement_writes_where_it_is_told(tmp_path):
    text = (conftest.HERE / "perf" / "measure_qc.py").read_text(encoding="utf-8")
    assert 'os.environ.get("VIDEO_MCP_PERF_DIR")' in text
    tools = (conftest.HERE / "test_tools.py").read_text(encoding="utf-8")
    assert '"VIDEO_MCP_PERF_DIR": str(tmp_path)' in tools
