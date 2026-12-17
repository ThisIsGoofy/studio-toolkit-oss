"""Synthetic WAV fixtures with ground truth (test-side writer, independent of the reader under test).

`quantize(x, kind)` returns (raw little-endian bytes, the float values a correct reader must return).
`write_wav(...)` writes PCM / float / WAVE_FORMAT_EXTENSIBLE files and can inject damage (extra chunks,
odd-sized chunks, wrong sizes, wrong block_align, other format tags).
"""
from __future__ import annotations

import os
import struct
import tempfile

import numpy as np

KINDS = ("u8", "s16", "s24", "s32", "f32", "f64")
BITS = {"u8": 8, "s16": 16, "s24": 24, "s32": 32, "f32": 32, "f64": 64}
GUID_TAIL = bytes([0x00, 0x00, 0x10, 0x00, 0x80, 0x00, 0x00, 0xAA, 0x00, 0x38, 0x9B, 0x71])

HERE = os.path.dirname(os.path.abspath(__file__))
# Generated media goes outside the repository: under TIG_MEDIA_TEST_DIR when it is set (kept, e.g. to
# reuse fixtures between runs; the measure_*.py scripts set it to the git-ignored tests/<kind>/_generated),
# else in one folder per process in the system temp directory, which the test session removes when it
# ends (tests/audio/conftest.py, tests/video/conftest.py).
TEMP_RUN_DIR = os.path.join(tempfile.gettempdir(), f"tig-media-core-tests-{os.getpid()}")
GENERATED = os.path.join(os.environ.get("TIG_MEDIA_TEST_DIR") or TEMP_RUN_DIR, "audio")


def generated_dir(*parts: str) -> str:
    d = os.path.join(GENERATED, *parts)
    os.makedirs(d, exist_ok=True)
    return d


def lsb(kind: str) -> float:
    return {"u8": 1 / 128, "s16": 1 / 32768, "s24": 1 / 8388608, "s32": 1 / 2147483648}.get(kind, 0.0)


def quantize(x: np.ndarray, kind: str) -> tuple[bytes, np.ndarray]:
    x = np.asarray(x, dtype=np.float64)
    if kind == "u8":
        q = np.clip(np.round(x * 128.0) + 128, 0, 255).astype(np.uint8)
        return q.tobytes(), (q.astype(np.float64) - 128.0) / 128.0
    if kind == "s16":
        q = np.clip(np.round(x * 32768.0), -32768, 32767).astype("<i2")
        return q.tobytes(), q.astype(np.float64) / 32768.0
    if kind == "s24":
        q = np.clip(np.round(x * 8388608.0), -8388608, 8388607).astype(np.int64)
        u = (q & 0xFFFFFF).astype(np.uint32)
        b = np.stack([(u & 0xFF), (u >> 8) & 0xFF, (u >> 16) & 0xFF], axis=-1).astype(np.uint8)
        return b.tobytes(), q.astype(np.float64) / 8388608.0
    if kind == "s32":
        q = np.clip(np.round(x * 2147483648.0), -2147483648, 2147483647).astype("<i4")
        return q.tobytes(), q.astype(np.float64) / 2147483648.0
    if kind == "f32":
        q = x.astype("<f4")
        return q.tobytes(), q.astype(np.float64)
    if kind == "f64":
        q = x.astype("<f8")
        return q.tobytes(), q.astype(np.float64)
    raise ValueError(kind)


def chunk(cid: bytes, body: bytes, pad: bool = True) -> bytes:
    out = cid + struct.pack("<I", len(body)) + body
    if pad and len(body) % 2:
        out += b"\x00"
    return out


def fmt_body(kind: str, channels: int, fs: int, extensible: bool = False, mask: int | None = None,
             tag: int | None = None, block_align: int | None = None, bits: int | None = None,
             valid_bits: int | None = None, sub_tag: int | None = None) -> bytes:
    bits = BITS[kind] if bits is None else bits
    ba = channels * ((BITS[kind] + 7) // 8) if block_align is None else block_align
    base_tag = 3 if kind in ("f32", "f64") else 1
    if extensible:
        wtag = 0xFFFE if tag is None else tag
        sub = base_tag if sub_tag is None else sub_tag
        guid = struct.pack("<I", sub) + GUID_TAIL
        vb = bits if valid_bits is None else valid_bits
        return struct.pack("<HHIIHHHHI", wtag, channels, fs, fs * ba, ba, bits, 22, vb,
                           0 if mask is None else mask) + guid
    wtag = base_tag if tag is None else tag
    body = struct.pack("<HHIIHH", wtag, channels, fs, fs * ba, ba, bits)
    if wtag != 1:
        body += struct.pack("<H", 0)
    return body


def write_wav(path: str, x: np.ndarray, fs: int, kind: str = "s16", *, extensible: bool = False,
              mask: int | None = None, before_fmt: list[bytes] = (), after_fmt: list[bytes] = (),
              after_data: list[bytes] = (), declared_data: int | None = None, fmt: bytes | None = None,
              riff_id: bytes = b"RIFF", omit_fmt: bool = False, data_raw: bytes | None = None) -> np.ndarray:
    """Write x (frames, channels) and return the values a correct reader returns (frames, channels)."""
    x = np.asarray(x, dtype=np.float64)
    if x.ndim == 1:
        x = x[:, None]
    channels = x.shape[1]
    raw, truth = quantize(x, kind)
    if data_raw is not None:
        raw = data_raw
    fmtc = b"" if omit_fmt else chunk(b"fmt ", fmt if fmt is not None else
                                      fmt_body(kind, channels, fs, extensible=extensible, mask=mask))
    datab = struct.pack("<I", len(raw) if declared_data is None else declared_data)
    data = b"data" + datab + raw + (b"\x00" if len(raw) % 2 else b"")
    body = b"WAVE" + b"".join(before_fmt) + fmtc + b"".join(after_fmt) + data + b"".join(after_data)
    with open(path, "wb") as f:
        f.write(riff_id + struct.pack("<I", len(body) & 0xFFFFFFFF) + body)
    return truth.reshape(-1, channels)


def write_wav_stream(path: str, fs: int, channels: int, kind: str, frames: int, block_fn, block: int = 1 << 16):
    """Write a long WAV block by block; block_fn(start, n) -> float array (n, channels)."""
    nbytes = frames * channels * (BITS[kind] // 8)
    with open(path, "wb") as f:
        fb = fmt_body(kind, channels, fs)
        f.write(b"RIFF" + struct.pack("<I", 4 + len(chunk(b"fmt ", fb)) + 8 + nbytes) + b"WAVE")
        f.write(chunk(b"fmt ", fb))
        f.write(b"data" + struct.pack("<I", nbytes))
        for s in range(0, frames, block):
            n = min(block, frames - s)
            raw, _ = quantize(block_fn(s, n), kind)
            f.write(raw)


# ------------------------------------------------------------------------------------------- signals

def tone(fs: int, seconds: float, freq: float, amp: float, phase: float = 0.0) -> np.ndarray:
    n = np.arange(int(round(seconds * fs)))
    return amp * np.sin(2 * np.pi * freq * n / fs + phase)


def db_amp(db: float) -> float:
    return 10.0 ** (db / 20.0)


def noise(n: int, rms: float, seed: int) -> np.ndarray:
    return np.random.default_rng(seed).standard_normal(n) * rms


# ------------------------------------------------------------------------------------------- A/V clip

def beep_track(fs: int, seconds: float, onsets_s, beep_s: float = 0.08, freq: float = 1000.0,
               amp_db: float = -6.0, channels: int = 2, noise_db: float = -70.0, seed: int = 7):
    """Low noise floor with 1 kHz beeps starting (phase 0) at the given times. Returns (signal, onset samples)."""
    n = int(round(seconds * fs))
    x = noise(n, db_amp(noise_db), seed)
    idx = []
    for t in onsets_s:
        s = int(round(t * fs))
        m = min(int(round(beep_s * fs)), n - s)
        k = np.arange(m)
        x[s:s + m] += db_amp(amp_db) * np.sin(2 * np.pi * freq * k / fs)
        idx.append(s)
    return np.repeat(x[:, None], channels, axis=1), idx


def make_av_clip(ffmpeg: str, out_path: str, wav_path: str, seconds: float, flash_frames, fps: int = 30,
                 acodec: str = "alac") -> None:
    """Black 160x120 video at `fps` with full-white flash frames at `flash_frames`, muxed with wav_path."""
    import subprocess

    expr = "+".join(f"eq(n\\,{f})" for f in flash_frames)
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
           "-f", "lavfi", "-i", f"color=c=black:s=160x120:r={fps}:d={seconds}",
           "-i", wav_path,
           "-vf", f"drawbox=x=0:y=0:w=iw:h=ih:color=white:t=fill:enable='{expr}'",
           "-map", "0:v:0", "-map", "1:a:0", "-c:v", "mpeg4", "-q:v", "5", "-c:a", acodec, out_path]
    p = subprocess.run(cmd, capture_output=True, timeout=300)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode("utf-8", "replace")[-2000:])
