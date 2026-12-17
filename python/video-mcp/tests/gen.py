"""Synthetic fixtures made with ffmpeg lavfi, each with its ground truth (times are by construction).

All boundaries fall on frame boundaries (30 fps) and audio sample boundaries (48 kHz), so the truth
is exact and independent of the code under test.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

FPS = 30
SR = 48000
SIZE = "160x120"


def _run(ff: str, args: list[str]) -> None:
    r = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-y", *args], capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.decode("utf-8", errors="replace"))


def _segments_video(parts: list[tuple[str, float]]) -> tuple[list[str], str]:
    """lavfi inputs + a concat filter for [(source, seconds)]."""
    inputs: list[str] = []
    for src, d in parts:
        if src == "moving":
            inputs += ["-f", "lavfi", "-i", f"testsrc2=s={SIZE}:r={FPS}:d={d}"]
        else:
            inputs += ["-f", "lavfi", "-i", f"color=c={src}:s={SIZE}:r={FPS}:d={d}"]
    labels = "".join(f"[{i}:v]" for i in range(len(parts)))
    return inputs, f"{labels}concat=n={len(parts)}:v=1:a=0,format=yuv420p[v]"


def cuts_clip(ff: str, out: Path, offset: float = 0.5) -> dict:
    """Four shots; cuts at 1, 2, 3 s plus a container start offset (times are container times)."""
    parts = [("moving", 1), ("white", 1), ("moving", 1), ("blue", 1)]
    inputs, fc = _segments_video(parts)
    _run(ff, [*inputs, "-filter_complex", fc, "-map", "[v]", "-c:v", "libx264", "-crf", "18",
              "-output_ts_offset", str(offset), str(out)])
    return {"path": out, "cuts": [offset + 1.0, offset + 2.0, offset + 3.0], "frame": 1 / FPS, "offset": offset}


def segments_clip(ff: str, out: Path) -> dict:
    """Video: moving 0-1, black 1-2, moving 2-3, still grey 3-4.5, moving 4.5-5.5.
    Audio: tone 0-2, digital silence 2-3.2, tone 3.2-5.5 (PCM, so edges are sample-exact)."""
    parts = [("moving", 1), ("black", 1), ("moving", 1), ("gray", 1.5), ("moving", 1)]
    inputs, fc = _segments_video(parts)
    n = len(parts)
    audio = ("aevalsrc='if(lt(t,2)+gte(t,3.2),0.3*sin(2*PI*440*t),0)'"
             f":s={SR}:d=5.5:c=mono")
    _run(ff, [*inputs, "-f", "lavfi", "-i", audio, "-filter_complex", fc, "-map", "[v]", "-map", f"{n}:a",
              "-c:v", "libx264", "-crf", "18", "-c:a", "pcm_s16le", str(out)])
    return {
        "path": out,
        "black": [(1.0, 2.0)],                    # (start, end_exclusive)
        "frozen": [(1.0, 2.0), (3.0, 4.5)],       # the black shot is frozen too
        "silence": [(2.0, 3.2)],
        "frame": 1 / FPS,
        "last_t": 5.5 - 1 / FPS,
    }


def av_clip(ff: str, out: Path, offset_s: float = 0.040) -> dict:
    """Black picture with a white box flashing at 1.0 s and 2.5 s; beeps start offset_s later."""
    flashes = [1.0, 2.5]
    box = "+".join(f"between(t,{v},{v + 0.2})" for v in flashes)
    beep = "+".join(f"between(t,{v + offset_s},{v + offset_s + 0.1})" for v in flashes)
    _run(ff, ["-f", "lavfi", "-i", f"color=c=black:s={SIZE}:r={FPS}:d=4",
              "-f", "lavfi", "-i", f"aevalsrc='if({beep},0.5*sin(2*PI*1000*t),0)':s={SR}:d=4:c=mono",
              "-vf", f"drawbox=x=40:y=30:w=80:h=60:color=white:t=fill:enable='{box}',format=yuv420p",
              "-c:v", "libx264", "-crf", "10", "-c:a", "pcm_s16le", str(out)])
    return {"path": out, "flashes": flashes, "offset": offset_s, "region": [0.25, 0.25, 0.75, 0.75]}


def noaudio_clip(ff: str, out: Path) -> dict:
    _run(ff, ["-f", "lavfi", "-i", f"testsrc2=s={SIZE}:r={FPS}:d=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out)])
    return {"path": out}


def tone_clip(ff: str, out: Path) -> dict:
    """Moving picture with a steady 1 kHz tone for its whole length (nothing black, frozen or silent)."""
    _run(ff, ["-f", "lavfi", "-i", f"testsrc2=s={SIZE}:r={FPS}:d=4",
              "-f", "lavfi", "-i", f"sine=f=1000:sample_rate={SR}:d=4",
              "-af", "volume=0.25", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le",
              "-shortest", str(out)])
    return {"path": out}


def long_clip(ff: str, out: Path, seconds: int = 60) -> dict:
    """1080p60 H.264 with a tone, for the qc measurement."""
    _run(ff, ["-f", "lavfi", "-i", f"testsrc2=size=1920x1080:rate=60:duration={seconds}",
              "-f", "lavfi", "-i", f"sine=f=440:sample_rate=48000:duration={seconds}",
              "-c:v", "libx264", "-preset", "ultrafast", "-crf", "28", "-pix_fmt", "yuv420p",
              "-c:a", "aac", "-b:a", "128k", "-shortest", str(out)])
    return {"path": out, "seconds": seconds}


def make_all(ff: str, root: Path) -> dict:
    root.mkdir(parents=True, exist_ok=True)
    return {
        "root": root,
        "cuts": cuts_clip(ff, root / "cuts.mp4"),
        "segments": segments_clip(ff, root / "segments.mkv"),
        "av": av_clip(ff, root / "av.mkv"),
        "noaudio": noaudio_clip(ff, root / "noaudio.mp4"),
        "tone": tone_clip(ff, root / "tone.mkv"),
    }


# ------------------------------------------------------------------ damaged / unusual inputs (review fixes)
def reschange_clip(ff: str, out: Path, work: Path) -> dict:
    """MPEG-TS whose picture size changes half-way (160x120 then 320x240), stream-copied together."""
    work.mkdir(parents=True, exist_ok=True)
    tone = f"aevalsrc='0.2818*sin(2*PI*997*t)':s={SR}:d=2:c=mono"
    parts = []
    for size, name in (("160x120", "h1.ts"), ("320x240", "h2.ts")):
        p = work / name
        _run(ff, ["-f", "lavfi", "-i", f"testsrc2=s={size}:r={FPS}:d=2", "-f", "lavfi", "-i", tone,
                  "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", str(p)])
        parts.append(p)
    lst = work / "list.txt"
    lst.write_text("".join(f"file '{p.name}'\n" for p in parts))
    _run(ff, ["-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(out)])
    return {"path": out}


def raw_h264(ff: str, out: Path) -> dict:
    """Annex-B elementary stream: no container timestamps."""
    _run(ff, ["-f", "lavfi", "-i", f"testsrc2=s={SIZE}:r={FPS}:d=3", "-c:v", "libx264", "-pix_fmt", "yuv420p",
              "-bsf:v", "h264_mp4toannexb", "-f", "h264", str(out)])
    return {"path": out}


def audio_noise_clip(ff: str, out: Path, work: Path) -> dict:
    """AAC audio whose packets were corrupted with the `noise` bitstream filter."""
    work.mkdir(parents=True, exist_ok=True)
    clean = work / "clean.mkv"
    _run(ff, ["-f", "lavfi", "-i", f"testsrc2=s={SIZE}:r={FPS}:d=6",
              "-f", "lavfi", "-i", f"aevalsrc='0.2818*sin(2*PI*997*t)':s={SR}:d=6:c=mono",
              "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", str(clean)])
    _run(ff, ["-i", str(clean), "-c", "copy", "-bsf:a", "noise=amount=200", str(out)])
    return {"path": out}


def black_to_end_clip(ff: str, out: Path) -> dict:
    """1 s moving picture then 3 s black to the very end; tone for 1 s then silence."""
    v = (f"testsrc2=s={SIZE}:r={FPS}:d=1[a];color=c=black:s={SIZE}:r={FPS}:d=3[b];"
         "[a][b]concat=n=2:v=1:a=0,format=yuv420p")
    _run(ff, ["-f", "lavfi", "-i", v, "-f", "lavfi", "-i",
              f"aevalsrc='if(lt(t,1),0.2818*sin(2*PI*997*t),0)':s={SR}:d=4:c=mono",
              "-c:v", "libx264", "-c:a", "aac", str(out)])
    return {"path": out, "black_start": 1.0, "last_t": 4.0 - 1 / FPS, "black_frames": 90}


def make_damaged(ff: str, root: Path) -> dict:
    root.mkdir(parents=True, exist_ok=True)
    work = root / "_work"
    return {
        "root": root,
        "reschange": reschange_clip(ff, root / "H_reschange.ts", work / "res"),
        "raw": raw_h264(ff, root / "H_raw.h264"),
        "audnoise": audio_noise_clip(ff, root / "G_audnoise.mkv", work / "noise"),
        "blackend": black_to_end_clip(ff, root / "F_endblack.mp4"),
    }
