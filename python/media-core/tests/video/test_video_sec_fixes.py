"""Security review sec-a defect 6: `frames --every` is bounded by a hard answer cap enforced while frames are
selected (`--max-outputs`), not only by the container's (forgeable) duration."""
from __future__ import annotations

import struct
import subprocess

import pytest

from video_helpers import run_cli

pytestmark = pytest.mark.needs_ffmpeg


def _lying_mkv(ffmpeg, tmp_path, seconds=4, claimed_s=0.05):
    """A real `seconds`-long Matroska clip whose Segment Duration is patched to claim `claimed_s`."""
    real = tmp_path / "real.mkv"
    subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                    "-i", f"testsrc2=s=64x48:r=25:d={seconds}", "-c:v", "ffv1", "-y", str(real)],
                   check=True, capture_output=True, timeout=120)
    b = bytearray(real.read_bytes())
    i = b.find(b"\x44\x89\x88")  # EBML Duration element, 8-byte float, in TimecodeScale units (1 ms)
    assert i > 0
    b[i + 3:i + 11] = struct.pack(">d", claimed_s * 1000.0)
    lie = tmp_path / "lie.mkv"
    lie.write_bytes(bytes(b))
    return lie


def test_frames_max_outputs_is_enforced_regardless_of_duration(ffmpeg, ffprobe, tmp_path):
    lie = _lying_mkv(ffmpeg, tmp_path)
    rc, js, _, _ = run_cli("probe", str(lie), "--json")
    assert rc in (0, 3) and js["result"]["format"]["duration"] < 0.1, "the container must claim ~0.05 s"
    out = tmp_path / "out"
    rc, js, err, _ = run_cli("frames", str(lie), "--every", "0.04", "--out", str(out), "--max-outputs", "10",
                             "--json")
    assert rc == 6, err
    assert js["schema"] == "tig.error/v0" and js["code"] == "RESOURCE_LIMIT"
    partial = js["details"]["partial_result"]
    assert partial["written"] == 10
    assert len(list(out.glob("frame_*.png"))) == 10


def test_frames_max_outputs_exact_count_is_not_a_limit(ffmpeg, ffprobe, tmp_path):
    lie = _lying_mkv(ffmpeg, tmp_path, seconds=1)  # 25 frames: every 0.04 s answers exactly 25 times
    out = tmp_path / "out"
    rc, js, err, _ = run_cli("frames", str(lie), "--every", "0.04", "--out", str(out), "--max-outputs", "25",
                             "--json")
    assert rc in (0, 3), err
    assert js["result"]["written"] == 25


def test_frames_max_outputs_argument_checked(ffmpeg, ffprobe, tmp_path):
    lie = _lying_mkv(ffmpeg, tmp_path, seconds=1)
    rc, js, _, _ = run_cli("frames", str(lie), "--every", "0.04", "--out", str(tmp_path / "o"), "--max-outputs",
                           "0", "--json")
    assert rc == 2 and js["code"] == "ARGUMENT_INVALID"
