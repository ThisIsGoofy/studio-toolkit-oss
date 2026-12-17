"""Start-offset truncation (an internal stream report, not published, "Fix: start-offset truncation").

Intact Matroska, MP4 and MPEG-TS files written with `-output_ts_offset` 0 and 3 s must not be TRUNCATED; the
same files cut short (bytes removed from the end, so frames are missing while the header still declares the
full duration where the container has one) must be. Fixtures are made with ffmpeg under tests/video/_generated.
"""
from __future__ import annotations

import os
import pathlib
import subprocess

import pytest

import video_gen as gen
from video_helpers import run_cli

pytestmark = pytest.mark.needs_ffmpeg

GEN = pathlib.Path(gen.GEN_DIR) / "start-offset"
RATE, SECONDS = 30, 4
N_FRAMES = RATE * SECONDS
CASES = [(ext, off, vfr) for ext in ("mkv", "mp4", "ts") for off in ("0", "3") for vfr in (False, True)]


def _kept(n: int) -> bool:
    """Frames kept by the VFR select below (every frame whose index mod 3 is not 1)."""
    return n % 3 != 1


def _make(ext: str, off: str, vfr: bool) -> tuple[str, int]:
    """An intact clip with audio, written with the given output timestamp offset. Returns (path, frames)."""
    GEN.mkdir(parents=True, exist_ok=True)
    path = GEN / f"offset{off}-{'vfr' if vfr else 'cfr'}.{ext}"
    if not path.exists():
        vf = ["-vf", "select='not(eq(mod(n\\,3)\\,1))'", "-fps_mode", "vfr"] if vfr else []
        audio = "pcm_s16le" if ext == "mkv" else "aac"   # the reported file used PCM in Matroska
        extra = ["-movflags", "+faststart"] if ext == "mp4" else []  # index first, so a cut file still opens
        tmp = path.with_name(path.stem + ".part" + path.suffix)
        subprocess.run([gen.ffmpeg_bin(), "-hide_banner", "-loglevel", "error", "-y",
                        "-f", "lavfi", "-i", f"testsrc2=s=160x120:r={RATE}:d={SECONDS}",
                        "-f", "lavfi", "-i", f"sine=frequency=440:duration={SECONDS}", *vf,
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
                        "-c:a", audio, "-output_ts_offset", off, *extra, str(tmp)], check=True)
        os.replace(tmp, path)
    frames = sum(1 for n in range(N_FRAMES) if _kept(n)) if vfr else N_FRAMES
    return str(path), frames


def _cut(path: str, fraction: float) -> str:
    """A copy with the end of the file removed (frames missing at the end; header kept)."""
    out = pathlib.Path(path).with_name(pathlib.Path(path).stem + f".cut{int(fraction * 100)}"
                                       + pathlib.Path(path).suffix)
    if not out.exists():
        data = pathlib.Path(path).read_bytes()
        out.write_bytes(data[: int(len(data) * fraction)])
    return str(out)


@pytest.mark.parametrize("ext,off,vfr", CASES)
def test_intact_with_offset_not_truncated(ext, off, vfr):
    path, frames = _make(ext, off, vfr)
    rc, js, err, _ = run_cli("scan", path, "--json")
    r = js["result"]
    codes = [w["code"] for w in js["warnings"]]
    assert rc == 0 and js["status"] == "ok", (codes, r, err)
    assert r["truncated"] is False and "TRUNCATED" not in codes
    assert r["frames"] == frames and r["decode_errors"] == 0
    assert r["first_t"] >= float(off) - 1e-6, "timestamps are the file's own (offset kept)"


@pytest.mark.parametrize("fraction", [0.6, 0.9])
@pytest.mark.parametrize("ext,off,vfr", CASES)
def test_cut_short_with_offset_truncated(ext, off, vfr, fraction):
    path, frames = _make(ext, off, vfr)
    cut = _cut(path, fraction)
    rc, js, err, _ = run_cli("scan", cut, "--json")
    assert rc == 3, err
    r = js["result"]
    codes = {w["code"] for w in js["warnings"]}
    assert js["status"] == "partial", js["warnings"]
    assert 0 < r["frames"] < frames
    if ext == "ts" and "TRUNCATED" not in codes:
        # MPEG-TS has no length in its header. With some ffmpeg 9.1 builds (Windows CI, 2026-12-17) the cut
        # is reported as decoder damage instead of truncation: still partial, never "ok" (KNOWN_LIMITATIONS).
        assert "DECODE_ERRORS" in codes, js["warnings"]
        return
    assert r["truncated"] is True and "TRUNCATED" in codes, js["warnings"]


def test_reported_case_offset_mkv_is_info_only():
    """The reported shape: Matroska, VFR, PCM audio, 3 s offset. Its DURATION tag is an end time, so the
    clip is complete; the ambiguity is reported as information, not as damage."""
    path, frames = _make("mkv", "3", True)
    pr = _api().probe(path)
    vs = next(s for s in pr["streams"] if s["index"] == pr["video_stream"])
    assert vs["duration_source"] == "tag" and vs["start_time"] > 0
    rc, js, err, _ = run_cli("scan", path, "--json")
    assert rc == 0 and js["status"] == "ok" and js["result"]["truncated"] is False
    amb = [w for w in js["warnings"] if w["code"] == "DURATION_AMBIGUOUS"]
    assert len(amb) == 1 and "end time" in amb[0]["message"]


def test_probe_reports_ts_packet_size():
    path, _ = _make("ts", "3", False)
    pr = _api().probe(path)
    assert pr["format"]["ts_packet_size"] == 188
    assert pr["format"]["size"] % 188 == 0, "an intact ffmpeg TS ends on a packet boundary"
    assert _api().probe(_make("mp4", "3", False)[0])["format"]["ts_packet_size"] is None


def _api():
    from media_core.video import api
    return api


# ------------------------------------------------------------------------- the ambiguous reading, unit level
def _stats(first: float, last: float, kept: int):
    from media_core.video import _ff
    return _ff.DecodeStats(frames=kept, kept=kept, first_t=first, last_t=last, returncode=0)


def _verdict(container: str, source: str, start: float, dur: float, first: float, last: float, kept: int):
    from media_core.video.core import finish_decode
    vs = {"index": 0, "start_time": start, "duration": dur, "duration_source": source}
    pr = {"format": {"name": container, "start_time": start, "duration": dur}, "streams": [vs]}
    warnings: list = []
    integ = finish_decode(_stats(first, last, kept), vs, warnings, pr)
    return integ["truncated"], [w.code for w in warnings]


def test_ambiguous_reading_falls_back_to_length_when_frames_pass_the_end_time():
    # A Matroska writer that stored a length (7 s from start 3 s, end 10 s), cut to frames 3..8 s. The
    # end-time reading (7 s) is contradicted by frames decoded past it, so only the length remains: truncated.
    interval = 1 / 30
    kept = int(round((8.0 - 3.0) / interval)) + 1
    truncated, codes = _verdict("matroska,webm", "tag", 3.0, 7.0, 3.0, 8.0, kept)
    assert truncated is True and "TRUNCATED" in codes and "DURATION_AMBIGUOUS" not in codes


def test_stream_duration_is_a_length():
    # MP4/TS style: a stream duration with start 3 s is a length; frames ending at the duration value are
    # missing the last 3 s.
    interval = 1 / 30
    kept = int(round((4.0 - interval - 3.0) / interval)) + 1
    truncated, codes = _verdict("mov,mp4,m4a,3gp,3g2,mj2", "stream", 3.0, 4.0, 3.0, 4.0 - interval, kept)
    assert truncated is True and "DURATION_AMBIGUOUS" not in codes


def test_zero_start_is_never_ambiguous():
    interval = 1 / 30
    kept = int(round((4.0 - interval) / interval)) + 1
    truncated, codes = _verdict("matroska,webm", "tag", 0.0, 4.0, 0.0, 4.0 - interval, kept)
    assert truncated is False and codes == []
