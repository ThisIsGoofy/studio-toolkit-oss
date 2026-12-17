"""DX item 12: test_corrupt_packet_counted[qtrle-mov-0] failed about 1 run in 20.

Root cause (reproduced: 2 of 50 fresh runs, 14 of 300 ffmpeg runs): ffmpeg 9 logs from several threads
through one logger. showinfo prints its "color_range:..." line in several calls; when the decoder thread's
"[dec:qtrle] [error] Error submitting packet to decoder" arrives between two of them, ffmpeg prints it
WITHOUT its "[ctx] [error]" prefix, glued to the showinfo line:
    [Parsed_showinfo_0 @ ..] [info] color_range:pcError submitting packet to decoder: Invalid data ...
so the decode error was never counted and a damaged file scanned as clean. The file and the decoder
were deterministic every time (same bytes, 39 of 40 frames decoded); only the log line moved.

Fix (media_core/video/_ff.py): ffmpeg runs at `verbose` and its own end-of-run statistics line
("Input stream #0:0 (video): 40 packets read ...; 39 frames decoded; 1 decode errors;"), printed by
the main thread after every worker has stopped, is the authoritative count; errors it counted that
no decoder line showed are added. The test's assertions are unchanged.
"""
from __future__ import annotations

import io
import os
import sys
import queue
import threading
from types import SimpleNamespace

import pytest

import video_gen as gen
from video_helpers import run_cli

ADDR = "000002317c4eba80"
SHOWINFO_N = f"[Parsed_showinfo_0 @ {ADDR}] [info] n:  20 pts:  10752 pts_time:0.7 duration: 512 " \
             f"duration_time:0.0333 fmt:rgb24 cl:unspecified sar:0/1 s:320x240 i:P iskey:0 type:? "
GARBLED = f"[Parsed_showinfo_0 @ {ADDR}] [info] color_range:pcError submitting packet to decoder: Invalid data found " \
          f"when processing input"
INTACT = "[vist#0:0/qtrle @ 000001c2675ae100] [dec:qtrle @ 000001c2675a9d80] [error] Error submitting packet to " \
         "decoder: Invalid data found when processing input"


def summary(stream: int, errors: int) -> str:
    return (f"[in#0/mov,mp4,m4a,3gp,3g2,mj2 @ 000002310b82ed00] [verbose]   Input stream #0:{stream} (video): "
            f"40 packets read (37296 bytes); 39 frames decoded; {errors} decode errors; ")


def read_log(lines: list[str], *, stream_index: int = 0, stopping: bool = False):
    """Run the Decoder's stderr reader on a recorded log (no ffmpeg process)."""
    from media_core.video import _ff
    d = _ff.Decoder.__new__(_ff.Decoder)
    d.stats = _ff.DecodeStats()
    d._containers, d._source_size, d._missing_pts = ("mov,mp4,m4a,3gp,3g2,mj2",), None, None
    d._stream_index, d._decoder_line_errors, d._summary_decode_errors = stream_index, 0, None
    d._stopping, d._lock, d._q = stopping, threading.Lock(), queue.Queue()
    d._proc = SimpleNamespace(stderr=io.BytesIO(("\n".join(lines) + "\n").encode("utf-8")))
    d._read_stderr()
    return d.stats


def test_garbled_decoder_error_is_counted_from_ffmpeg_statistics():
    st = read_log([SHOWINFO_N, GARBLED, summary(0, 1)])
    assert st.decode_errors == 1 and st.container_errors == 0
    assert st.damaged
    assert any("end-of-run statistics" in s for s in st.error_samples)


def test_intact_error_line_is_not_counted_twice():
    st = read_log([INTACT, SHOWINFO_N, summary(0, 1)])
    assert st.decode_errors == 1
    assert st.error_samples and "dec:qtrle" in st.error_samples[0]


def test_more_lines_than_the_summary_keeps_the_line_count():
    st = read_log([INTACT, INTACT, INTACT, summary(0, 1)])  # e.g. h264 prints several lines per bad packet
    assert st.decode_errors == 3


def test_summary_of_another_stream_is_ignored():
    st = read_log([GARBLED, summary(1, 4)], stream_index=0)
    assert st.decode_errors == 0
    st = read_log([GARBLED, summary(1, 4)], stream_index=1)
    assert st.decode_errors == 4


def test_no_summary_changes_nothing_and_early_stop_adds_nothing():
    assert read_log([GARBLED]).decode_errors == 0  # an older ffmpeg without the statistics line
    assert read_log([GARBLED, summary(0, 1)], stopping=True).decode_errors == 0  # killed: not about the input


@pytest.mark.needs_ffmpeg
def test_corrupt_qtrle_is_counted_every_time():
    """The original failure, repeated: before the fix about 1 scan in 20 of this file came back clean."""
    clip = gen.cfr_clip("30", 40, gen.standard_scene(30, 40), ext="mov", name="qtrle",
                        codec=["-c:v", "qtrle", "-pix_fmt", "rgb24"])
    bad = gen.corrupt_packet(clip.path, "badpkt", 20, start=0, length=16)
    clean = []
    for i in range(40):
        rc, js, err, _ = run_cli("scan", bad, "--json")
        if rc != 3 or js["result"]["decode_errors"] < 1:
            clean.append((i, rc, js["result"]["decode_errors"] if js and "result" in js else None, err[-200:]))
    assert not clean, f"{len(clean)} of 40 scans missed the damaged packet: {clean[:3]}"


# ------------------------------------------------------------------ DX item 10: generated media outside the repo

def test_generated_media_lives_outside_the_repository(tmp_path, monkeypatch):
    import importlib.util
    import pathlib

    repo = pathlib.Path(__file__).resolve().parents[4]
    monkeypatch.delenv("TIG_MEDIA_TEST_DIR", raising=False)
    tests = pathlib.Path(__file__).resolve().parents[1]
    for name, rel, var in (("video_gen_probe", "video/video_gen.py", "GEN_DIR"),
                           ("audio_gen_probe", "audio/audio_gen.py", "GENERATED")):
        spec = importlib.util.spec_from_file_location(name, tests / rel)
        mod = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, mod)   # dataclasses look their module up here
        spec.loader.exec_module(mod)          # a fresh import: reads the environment now
        where = pathlib.Path(getattr(mod, var)).resolve()
        assert repo not in where.parents, f"{rel} writes into the repository: {where}"
    for p in (tmp_path, pathlib.Path(gen.GEN_DIR)):
        if not os.environ.get("TIG_MEDIA_TEST_DIR"):
            assert repo not in p.resolve().parents, p
