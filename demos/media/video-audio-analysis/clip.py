"""The synthetic 'trailer' and its ground truth (all times in container seconds).

Video: 640x360, 30 fps, 9 s, lossless FFV1. Audio: 48 kHz mono PCM, sound-effect beeps only.
"""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

from demos.common.env import run_ffmpeg

W, H, FPS, DUR, SR = 640, 360, 30, 9.0, 48000
FLASH_BOX = (540, 260, 80, 80)  # x, y, w, h of the corner "flash" light
FLASH_FRAMES = [15, 45, 75, 105, 225, 255]  # each flash lasts 2 frames
AV_OFFSET = 0.060  # planted: every beep starts 60 ms after its flash (audio late)
BEEP_LEN, BEEP_HZ, FADE = 0.120, 1000.0, 0.002
LOUD_AMP = 0.5  # -6.02 dBFS sine
SECTION_GAIN_DB = -24.0  # the quiet section's beeps are 24 dB below the loud ones
QUIET_SECTION = (0.0, 2.0)  # [start, end) seconds, cut out sample-exactly for loudness
LOUD_SECTION = (7.0, 9.0)


def ft(n: int) -> float:
    """Time of frame n as the Matroska muxer stores it (1/1000 time base, rounded to the ms)."""
    return round(n * 1000 / FPS) / 1000


def truth() -> dict:
    flashes = [{"start": ft(n), "end": ft(n + 2)} for n in FLASH_FRAMES]
    beeps = []
    for n in FLASH_FRAMES:
        t = n / FPS + AV_OFFSET
        loud = t >= LOUD_SECTION[0]
        beeps.append({"start": round(t * SR) / SR, "level": "loud" if loud else "quiet"})
    return {
        "frames": int(round(DUR * FPS)),
        "segments": [
            {"label": "pattern A (moving)", "start": 0.0, "end": 2.0, "kind": "content"},
            {"label": "pattern B (moving)", "start": 2.0, "end": 4.0, "kind": "content"},
            {"label": "black gap", "start": 4.0, "end": 5.0, "kind": "black"},
            {"label": "frozen picture", "start": 5.0, "end": ft(211), "kind": "frozen"},
            {"label": "moving again", "start": ft(211), "end": 9.0, "kind": "content"},
        ],
        # Hard cuts: the first frame of the new shot. 7.0 is not a cut: the picture resumes.
        "cuts": [ft(60), ft(120), ft(150)],
        # C-T3 style: first and last frame of the segment.
        "black": [{"start": ft(120), "end": ft(149)}],
        # A black gap is also a frozen picture; the still frame is held from 5.0 to 7.0 inclusive
        # (the frame at 7.0 is the first frame of the resumed motion and is identical to the still).
        "frozen": [{"start": ft(120), "end": ft(149)}, {"start": ft(150), "end": ft(210)}],
        "flashes": flashes,
        "beeps": beeps,
        "av_offset": AV_OFFSET,
        "section_gain_db": SECTION_GAIN_DB,
        "loud_sample_peak_dbfs": float(20 * np.log10(LOUD_AMP)),
    }


def audio() -> np.ndarray:
    x = np.zeros(int(round(DUR * SR)), np.float64)
    n = int(round(BEEP_LEN * SR))
    t = np.arange(n) / SR
    env = np.ones(n)
    k = int(round(FADE * SR))
    ramp = 0.5 - 0.5 * np.cos(np.pi * np.arange(k) / k)
    env[:k] = ramp
    env[-k:] = ramp[::-1]
    tone = np.sin(2 * np.pi * BEEP_HZ * t) * env
    for b in truth()["beeps"]:
        amp = LOUD_AMP if b["level"] == "loud" else LOUD_AMP * 10 ** (SECTION_GAIN_DB / 20)
        i = int(round(b["start"] * SR))
        x[i:i + n] += amp * tone
    return x


def write_wav(path: Path, x: np.ndarray) -> None:
    pcm = np.clip(np.round(x * 32767), -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


def build(out: Path) -> Path:
    wav = out / "beeps.wav"
    write_wav(wav, audio())
    s = f"s={W}x{H}:r={FPS}"
    x, y, w, h = FLASH_BOX
    on = "+".join(f"between(n,{n},{n + 1})" for n in FLASH_FRAMES)
    graph = (
        f"testsrc2={s}:d=2[a];"
        f"testsrc2={s}:d=2,negate,hue=h=90[b];"
        f"color=c=black:{s}:d=1[c];"
        f"testsrc2={s}:d=2,split[e1][e2];"
        f"[e1]trim=end_frame=1,tpad=stop_mode=clone:stop=59,setpts=N/({FPS}*TB)[d];"
        f"[a][b][c][d][e2]concat=n=5:v=1:a=0,format=yuv444p,"
        f"drawbox=x={x}:y={y}:w={w}:h={h}:color=black:t=fill,"
        f"drawbox=x={x}:y={y}:w={w}:h={h}:color=white:t=fill:enable='{on}'[v]"
    )
    clip = out / "trailer.mkv"
    run_ffmpeg(["-filter_complex", graph, "-i", str(wav), "-map", "[v]", "-map", "0:a",
                "-c:v", "ffv1", "-c:a", "pcm_s16le", "-t", str(DUR), str(clip)])
    return clip
