"""Network audit: in a partial clone, git fetches objects it does not have from `origin` on demand (a network
connection when origin is remote). The repository tools must never trigger that lazy fetch.

Everything is local: the source repository is a folder (file:// URL), and after cloning, origin is pointed
at a folder that does not exist, so even a regression only produces a failed local fetch. GIT_TRACE shows
whether a fetch was started."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1]
GIT = shutil.which("git")
pytestmark = pytest.mark.skipif(GIT is None, reason="git not found")


def _git(cwd: Path, *args: str) -> str:
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
    return subprocess.run([GIT, *args], cwd=cwd, env=env, capture_output=True, check=True, timeout=60).stdout.decode()


@pytest.fixture
def partial_clone(tmp_path: Path) -> Path:
    src = tmp_path / "src"
    src.mkdir()
    _git(src, "init", "-q")
    _git(src, "config", "uploadpack.allowFilter", "true")
    _git(src, "config", "uploadpack.allowAnySHA1InWant", "true")
    (src / "top.txt").write_text("top\n", encoding="utf-8")
    (src / "deep").mkdir()
    (src / "deep" / "inner.py").write_text("x = 1\n", encoding="utf-8")
    _git(src, "add", "-A")
    _git(src, "commit", "-qm", "one")
    url = "file://" + src.as_posix() if src.as_posix().startswith("/") else "file:///" + src.as_posix()
    _git(tmp_path, "clone", "-q", "--filter=blob:none", "--sparse", url, "clone")
    clone = tmp_path / "clone"
    missing = _git(clone, "rev-list", "--objects", "--missing=print", "HEAD")
    assert "?" in missing, "the partial clone should be missing deep/inner.py's blob"
    _git(clone, "remote", "set-url", "origin", (tmp_path / "gone").as_posix())  # never reachable
    return clone


def _trace_run(clone: Path, tmp_path: Path, argv: list[str]) -> tuple[subprocess.CompletedProcess, str]:
    trace = tmp_path / "trace.txt"
    env = {k: v for k, v in os.environ.items() if k not in ("TIG_DENYLIST", "GIT_NO_LAZY_FETCH")}
    env["GIT_TRACE"] = str(trace)
    p = subprocess.run([sys.executable, *argv], cwd=clone, env=env, capture_output=True, timeout=120)
    return p, trace.read_text(encoding="utf-8", errors="replace") if trace.exists() else ""


def test_scan_staged_all_never_lazy_fetches(partial_clone: Path, tmp_path: Path):
    p, trace = _trace_run(partial_clone, tmp_path, [str(TOOLS / "scan_staged.py"), "--all", "--no-denylist"])
    assert " fetch " not in trace and "upload-pack" not in trace, trace[-2000:]
    out = p.stdout.decode("utf-8", "replace")
    assert "unreadable" in out and "inner.py" in out  # the missing blob is reported, not fetched


def test_check_provenance_never_lazy_fetches(partial_clone: Path, tmp_path: Path):
    _, trace = _trace_run(partial_clone, tmp_path, [str(TOOLS / "check_provenance.py")])
    assert " fetch " not in trace and "upload-pack" not in trace, trace[-2000:]
