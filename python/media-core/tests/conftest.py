"""Shared test configuration (owner: Lead). Streams add fixtures only in tests/video or tests/audio."""
import os
import shutil

import pytest


def _tool(name):
    return os.environ.get(f"TIG_{name.upper()}") or shutil.which(name)


FFMPEG, FFPROBE = _tool("ffmpeg"), _tool("ffprobe")


def pytest_collection_modifyitems(config, items):
    skip = pytest.mark.skip(reason="ffmpeg/ffprobe not available (set TIG_FFMPEG/TIG_FFPROBE)")
    for it in items:
        if "needs_ffmpeg" in it.keywords and not (FFMPEG and FFPROBE):
            it.add_marker(skip)


@pytest.fixture(scope="session")
def ffmpeg():
    return FFMPEG


@pytest.fixture(scope="session")
def ffprobe():
    return FFPROBE
