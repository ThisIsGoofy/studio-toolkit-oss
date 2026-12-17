from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
EXAMPLE = PKG / "examples" / "studio-ui.motion.json"
LUAU_PKG = PKG.parent.parent / "luau" / "motion-specs"

# The example from specs/motion-specs.md §2, as written there.
SPEC_EXAMPLE = {
    "schema": "tig.motion-spec/v0",
    "name": "studio-ui",
    "tokens": {
        "duration.fast": 0.12, "duration.base": 0.24,
        "ease.out": {"style": "Quad", "direction": "Out"},
    },
    "motions": {
        "panel.open": {
            "steps": [
                {"property": "Size", "from": {"udim2": [0, 0, 0, 0]}, "to": {"udim2": [0.5, 0, 0.4, 0]},
                 "duration": "duration.base", "ease": "ease.out", "delay": 0},
                {"property": "BackgroundTransparency", "from": 1, "to": 0, "duration": "duration.fast",
                 "ease": "ease.out", "delay": 0.04},
            ],
            "stagger": {"children": 0.03},
            "tolerance": {"start_ms": 20, "end_ms": 20, "value_px": 1, "value_unit": 0.01},
        }
    },
}


class CliResult:
    def __init__(self, code: int, out: str, err: str):
        self.code = code
        self.out = out
        self.err = err

    @property
    def json(self) -> dict:
        lines = [l for l in self.out.splitlines() if l.strip()]
        assert len(lines) == 1, f"expected exactly one JSON line on stdout, got {len(lines)}: {self.out[:500]}"
        return json.loads(lines[0])


def run_cli(*argv: str) -> CliResult:
    from motion_specs.cli import main

    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main([str(a) for a in argv])
    return CliResult(code, out.getvalue(), err.getvalue())


def run_subprocess(*argv: str, env: dict | None = None, cwd: Path | None = None) -> subprocess.CompletedProcess:
    e = dict(os.environ)
    e["PYTHONPATH"] = str(PKG / "src") + os.pathsep + e.get("PYTHONPATH", "")
    e["PYTHONIOENCODING"] = "utf-8"
    if env:
        e.update(env)
    return subprocess.run([sys.executable, *argv], capture_output=True, text=True, encoding="utf-8", env=e, cwd=cwd, timeout=300)


def write_json(path: Path, doc) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


@pytest.fixture
def cli():
    return run_cli


@pytest.fixture
def example_doc() -> dict:
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def lune_path() -> str | None:
    p = os.environ.get("TIG_LUNE")
    return p if p and Path(p).is_file() else None
