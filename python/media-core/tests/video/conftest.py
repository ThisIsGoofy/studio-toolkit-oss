"""Session fixtures for the video tests: synthetic clips with ground truth (see video_gen.py)."""
from __future__ import annotations

import os
import shutil
from fractions import Fraction

import pytest

import video_gen as gen

RATES = gen.RATES


@pytest.fixture(scope="session", autouse=True)
def _remove_generated_media():
    """Generated media lives outside the repository (see video_gen.py); remove this run's folder at the end
    unless TIG_MEDIA_TEST_DIR named a folder to keep."""
    yield
    if os.environ.get("TIG_MEDIA_TEST_DIR"):
        return
    shutil.rmtree(gen.GEN_DIR, ignore_errors=True)
    try:
        os.rmdir(gen.TEMP_RUN_DIR)  # the other kind (audio/video) may still be using it
    except OSError:
        pass


@pytest.fixture(scope="session")
def vfr_clip(ffmpeg, ffprobe):
    if not (ffmpeg and ffprobe):
        pytest.skip("ffmpeg/ffprobe not available")
    n = 150
    scene = gen.Scene([(20, 12), (70, 12), (120, 12)])
    return gen.vfr_clip(n, scene)


@pytest.fixture(scope="session")
def cfr_clips(ffmpeg, ffprobe):
    if not (ffmpeg and ffprobe):
        pytest.skip("ffmpeg/ffprobe not available")
    out = {}
    for r in RATES:
        rate = float(Fraction(r))
        n = int(rate * 3.2) + 1
        out[r] = gen.cfr_clip(r, n, gen.standard_scene(rate, n))
    return out


@pytest.fixture(scope="session")
def clip30(cfr_clips):
    return cfr_clips["30"]


@pytest.fixture(scope="session")
def static_clip(ffmpeg, ffprobe):
    if not (ffmpeg and ffprobe):
        pytest.skip("ffmpeg/ffprobe not available")
    return gen.cfr_clip("30", 60, gen.Scene([], static=True), name="static")


@pytest.fixture(scope="session")
def faststart_clip(ffmpeg, ffprobe):
    if not (ffmpeg and ffprobe):
        pytest.skip("ffmpeg/ffprobe not available")
    return gen.cfr_clip("30", 90, gen.standard_scene(30, 90), extra=["-movflags", "+faststart"], name="faststart")


@pytest.fixture(scope="session")
def moov_at_end_clip(ffmpeg, ffprobe):
    if not (ffmpeg and ffprobe):
        pytest.skip("ffmpeg/ffprobe not available")
    return gen.cfr_clip("30", 90, gen.standard_scene(30, 90), name="moovend")
