"""Measure wall time and peak RSS of every audio command (docs/measurements/media-core-audio.md).

Run from python/media-core:  python tests/audio/measure_audio.py  (TIG_FFMPEG / TIG_FFPROBE for the ffmpeg rows)

Inputs (generated, cached under tests/audio/_generated/audio/long): 1- and 10-minute 48 kHz stereo float32 WAV, and
the 10-minute file re-encoded to FLAC in Matroska (decoded through ffmpeg). Peak RSS comes from
tests/common/measure.py: on Windows the largest process in the job tree, which includes the ffmpeg/ffprobe children
on the ffmpeg rows.
"""
from __future__ import annotations

import os
import platform
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE), os.path.join(os.path.dirname(HERE), "..", "src")]
os.environ.setdefault("TIG_MEDIA_TEST_DIR", os.path.join(HERE, "_generated"))  # a cache kept between runs (git-ignored)

import audio_gen as G  # noqa: E402
from common.measure import cli, cli_env, run_measured  # noqa: E402
from test_audio import MEASURED, long_wav  # noqa: E402


def main() -> int:
    one, ten = long_wav(1), long_wav(10)
    inputs = [("WAV f32 1 min", one), ("WAV f32 10 min", ten)]
    ff = os.environ.get("TIG_FFMPEG")
    if ff:
        mkv = os.path.join(G.generated_dir("long"), "long_10min_48k_flac_st.mkv")
        if not os.path.exists(mkv):
            subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-y", "-i", ten, "-c:a", "flac",
                            "-sample_fmt", "s32", mkv], check=True)
        inputs.append(("FLAC/MKV 10 min (ffmpeg)", mkv))
    print(f"platform: {platform.platform()}; python {platform.python_version()}")
    print("| input | command | exit | wall s | peak RSS MB |")
    print("|---|---|---|---|---|")
    for label, path in inputs:
        for c, extra in MEASURED:
            m = run_measured(cli(c, path, "--json", *extra), env=cli_env())
            rss = "n/a" if m.peak_rss_bytes is None else f"{m.peak_rss_bytes / 1e6:.1f}"
            print(f"| {label} | {c} | {m.returncode} | {m.wall_s:.2f} | {rss} |", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
