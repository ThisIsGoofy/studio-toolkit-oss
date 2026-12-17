"""Session cleanup for the audio tests: their generated WAV files live outside the repository."""
from __future__ import annotations

import os
import shutil

import pytest

import audio_gen


@pytest.fixture(scope="session", autouse=True)
def _remove_generated_media():
    """Generated media lives outside the repository (see audio_gen.py); remove this run's folder at the end
    unless TIG_MEDIA_TEST_DIR named a folder to keep."""
    yield
    if os.environ.get("TIG_MEDIA_TEST_DIR"):
        return
    shutil.rmtree(audio_gen.GENERATED, ignore_errors=True)
    try:
        os.rmdir(audio_gen.TEMP_RUN_DIR)  # the other kind (audio/video) may still be using it
    except OSError:
        pass
