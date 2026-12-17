"""Shared fixtures. Generated media lives in one folder per test run in the system temp directory
(outside the repository, removed when the run ends; TIG_KEEP_TEST_FILES=1 keeps it); the generators
in gen.py are the source of truth, each returning its ground truth."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
PKG = HERE.parent
SRC = PKG / "src"
MC_SRC = PKG.parent / "media-core" / "src"
# this run's generated files: in the system temp directory, never inside the repository
GEN = Path(tempfile.gettempdir()) / f"tig-video-mcp-tests-{os.getpid()}"


def pytest_configure(config):
    # keep every temporary file inside this run's GEN folder (outside the repository); it may not
    # exist yet: create it (with parents) before pytest uses it
    GEN.mkdir(parents=True, exist_ok=True)
    if not config.option.basetemp:
        config.option.basetemp = str(GEN / "tmp")


def pytest_unconfigure(config):
    if GEN.is_dir() and GEN.name.startswith("tig-video-mcp-tests-") and not os.environ.get("TIG_KEEP_TEST_FILES"):
        shutil.rmtree(GEN, ignore_errors=True)


def ffmpeg_path() -> str | None:
    p = os.environ.get("TIG_FFMPEG") or shutil.which("ffmpeg")
    return p if p and os.path.isfile(p) else None


def ffprobe_path() -> str | None:
    p = os.environ.get("TIG_FFPROBE") or shutil.which("ffprobe")
    return p if p and os.path.isfile(p) else None


def child_env(extra: dict | None = None) -> dict:
    env = dict(os.environ)
    paths = [str(SRC)]
    if MC_SRC.is_dir():
        env["VIDEO_MCP_MEDIA_CORE_PATH"] = str(MC_SRC)
    if env.get("PYTHONPATH"):
        paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(paths)
    env["PYTHONIOENCODING"] = "utf-8"
    if extra:
        env.update(extra)
    return env


def media_core_cmd(*args: str) -> list[str]:
    return [sys.executable, "-m", "media_core", *args]


def media_core_env() -> dict:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(MC_SRC) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _media_core_commands() -> str:
    try:
        r = subprocess.run(media_core_cmd("--help"), env=media_core_env(), capture_output=True, timeout=60)
        return r.stdout.decode("utf-8", errors="replace")
    except Exception:
        return ""


_MC_HELP = None


def media_core_has(cmd: str) -> bool:
    global _MC_HELP
    if _MC_HELP is None:
        _MC_HELP = _media_core_commands()
    return f" {cmd} " in _MC_HELP or f"\n    {cmd}" in _MC_HELP


def pytest_collection_modifyitems(config, items):
    skip_ff = pytest.mark.skip(reason="ffmpeg/ffprobe not found (TIG_FFMPEG/TIG_FFPROBE or PATH)")
    have = ffmpeg_path() and ffprobe_path()
    for item in items:
        if "needs_ffmpeg" in item.keywords and not have:
            item.add_marker(skip_ff)


def require_audio_commands():
    missing = [c for c in ("loudness", "true-peak", "av-offset") if not media_core_has(c)]
    if missing:
        pytest.skip(f"media-core audio commands not available on this branch: {missing}")


@pytest.fixture(scope="session")
def media(tmp_path_factory):
    """All generated clips (session-wide) with their ground truth."""
    import gen
    ff = ffmpeg_path()
    if not ff or not ffprobe_path():
        pytest.skip("ffmpeg/ffprobe not found")
    root = tmp_path_factory.mktemp("media")
    return gen.make_all(ff, root)
