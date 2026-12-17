"""Runs each media/evidence/knowledge demo as a subprocess and asserts exit 0 (all ground-truth checks pass).

Run from the repository root:  python -m pytest demos/tests/test_demos_media.py -q
The media demos need ffmpeg/ffprobe (TIG_FFMPEG / TIG_FFPROBE or PATH) and numpy; they are marked slow.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

DEMOS = Path(__file__).resolve().parents[1]


def _have(tool: str) -> bool:
    v = os.environ.get("TIG_" + tool.upper())
    return bool((v and Path(v).is_file()) or shutil.which(tool))


needs_ffmpeg = pytest.mark.skipif(not (_have("ffmpeg") and _have("ffprobe")), reason="ffmpeg/ffprobe not found")


def _run(rel: str) -> subprocess.CompletedProcess:
    p = subprocess.run([sys.executable, str(DEMOS / rel / "run.py")], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=900)
    assert p.returncode == 0, f"{rel} exit {p.returncode}\n{p.stdout}\n{p.stderr}"
    assert (DEMOS / rel / "out" / "index.html").is_file()
    return p


@pytest.mark.slow
@needs_ffmpeg
def test_reference_animation_demo():
    _run("media/reference-animation")


@pytest.mark.slow
@needs_ffmpeg
def test_video_audio_analysis_demo():
    _run("media/video-audio-analysis")


def test_agent_verification_demo():
    _run("evidence/agent-verification")


def test_retrieval_benchmark_demo():
    _run("knowledge/retrieval-benchmark")


@pytest.mark.parametrize("rel", ["media/reference-animation", "media/video-audio-analysis",
                                 "evidence/agent-verification", "knowledge/retrieval-benchmark"])
def test_report_is_offline(rel):
    """The committed sources never reference a network resource (http/https URLs in src/href)."""
    for f in (DEMOS / rel).glob("*.py"):
        text = f.read_text(encoding="utf-8")
        assert 'src="http' not in text and 'href="http' not in text, f
