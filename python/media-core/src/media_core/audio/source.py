"""Audio sources: a WAV file read directly, or any other container decoded by ffmpeg to float32 on a pipe.

Both expose `info` (AudioInfo), `warnings` (list of Warning_) and `blocks(block_frames, max_frames)`,
which yields float64 arrays of shape (frames, channels). Times follow CONTRACTS C-T2:
`t = info.start_time + n / info.sample_rate`.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
from collections import deque
from dataclasses import dataclass
from typing import Iterator

from .._contracts import MediaError, Warning_, find_tool
from . import wav as W

WAV_EXTENSIONS = (".wav", ".wave")

# Default channel positions when nothing says otherwise (WAVE_FORMAT_EXTENSIBLE bit order of the common layouts).
DEFAULT_LAYOUTS = {
    1: ("FC",), 2: ("FL", "FR"), 3: ("FL", "FR", "FC"), 4: ("FL", "FR", "BL", "BR"),
    5: ("FL", "FR", "FC", "BL", "BR"), 6: ("FL", "FR", "FC", "LFE", "BL", "BR"),
    7: ("FL", "FR", "FC", "LFE", "BC", "SL", "SR"), 8: ("FL", "FR", "FC", "LFE", "BL", "BR", "SL", "SR"),
}

# ffmpeg channel layout names -> positions (native order), for the layouts ffprobe commonly reports.
FFMPEG_LAYOUTS = {
    "mono": ("FC",), "stereo": ("FL", "FR"), "2.1": ("FL", "FR", "LFE"), "3.0": ("FL", "FR", "FC"),
    "3.0(back)": ("FL", "FR", "BC"), "4.0": ("FL", "FR", "FC", "BC"), "quad": ("FL", "FR", "BL", "BR"),
    "quad(side)": ("FL", "FR", "SL", "SR"), "3.1": ("FL", "FR", "FC", "LFE"),
    "5.0": ("FL", "FR", "FC", "BL", "BR"), "5.0(side)": ("FL", "FR", "FC", "SL", "SR"),
    "4.1": ("FL", "FR", "FC", "LFE", "BC"), "5.1": ("FL", "FR", "FC", "LFE", "BL", "BR"),
    "5.1(side)": ("FL", "FR", "FC", "LFE", "SL", "SR"), "6.0": ("FL", "FR", "FC", "BC", "SL", "SR"),
    "6.1": ("FL", "FR", "FC", "LFE", "BC", "SL", "SR"), "7.0": ("FL", "FR", "FC", "BL", "BR", "SL", "SR"),
    "7.1": ("FL", "FR", "FC", "LFE", "BL", "BR", "SL", "SR"),
}

_LOG_PREFIX = re.compile(r"^(?:\s*\[[^\]]*\]\s*)+")


def strip_log_prefixes(line: str) -> str:
    """Remove any number of leading '[ctx @ 0xaddr]' / '[tag]' prefixes from an ffmpeg log line."""
    return _LOG_PREFIX.sub("", line).strip()


@dataclass
class AudioInfo:
    container: str
    codec: str
    sample_format: str
    sample_rate: int
    channels: int
    frames: int | None
    start_time: float
    positions: tuple | None       # channel positions when known from the file
    channel_mask: int | None
    channel_layout: str | None
    bits_per_sample: int | None
    valid_bits: int | None
    format_tag: int | None

    def as_dict(self) -> dict:
        dur = None if self.frames is None else self.frames / self.sample_rate
        return {"container": self.container, "codec": self.codec, "sample_format": self.sample_format,
                "sample_rate": self.sample_rate, "channels": self.channels, "frames": self.frames,
                "duration": dur, "start_time": self.start_time,
                "channel_positions": list(self.positions) if self.positions else None,
                "channel_mask": self.channel_mask, "channel_layout": self.channel_layout,
                "bits_per_sample": self.bits_per_sample, "valid_bits": self.valid_bits,
                "format_tag": self.format_tag}


class WavSource:
    def __init__(self, path: str):
        self.wi = W.parse_wav(path)
        wi = self.wi
        positions = None
        if wi.channel_mask:
            # reserved mask bits (beyond the defined speaker positions) give no usable position
            bits = [W.SPEAKER_BITS[i] if i < len(W.SPEAKER_BITS) else "UNKNOWN" for i in range(32)
                    if wi.channel_mask >> i & 1]
            positions = tuple(bits[:wi.channels]) + ("UNKNOWN",) * max(0, wi.channels - len(bits))
        self.info = AudioInfo(container="wav", codec=W.FORMAT_NAMES.get(wi.sub_format, "?"),
                              sample_format=wi.sample_kind, sample_rate=wi.sample_rate, channels=wi.channels,
                              frames=wi.frames, start_time=0.0, positions=positions, channel_mask=wi.channel_mask,
                              channel_layout=None, bits_per_sample=wi.bits_per_sample, valid_bits=wi.valid_bits,
                              format_tag=wi.format_tag)
        self.warnings = wi.warnings  # shared list: the reader appends late truncation warnings
        self.frames_read = 0
        self.capped = False

    def blocks(self, block_frames: int, max_frames: int | None = None) -> Iterator:
        self.capped = max_frames is not None and self.wi.frames > max_frames
        self.frames_read = 0
        for x in W.WavReader(self.wi).blocks(block_frames, max_frames):
            self.frames_read += len(x)
            yield x


def _num(v, cast=float):
    try:
        r = cast(v)
    except (TypeError, ValueError):
        return None
    return r


class FfmpegSource:
    """Decode the first audio stream with ffmpeg to f32le on a pipe. Input paths are passed as `file:` URLs so
    ffmpeg never treats them as protocols, options or patterns."""

    def __init__(self, path: str, ffmpeg: str | None = None, ffprobe: str | None = None):
        self.ffprobe = find_tool("ffprobe", ffprobe)
        self.ffmpeg = find_tool("ffmpeg", ffmpeg)
        self.url = "file:" + os.path.abspath(path)
        self.path = path
        self.warnings: list = []
        self.frames_read = 0
        self.capped = False
        self._probe()

    def _probe(self) -> None:
        cmd = [self.ffprobe, "-v", "error", "-hide_banner", "-select_streams", "a:0",
               "-show_entries", "stream=index,codec_name,sample_rate,channels,channel_layout,start_time,duration,"
                                "sample_fmt,bits_per_raw_sample:format=format_name,start_time",
               "-of", "json", "-i", self.url]
        try:
            p = subprocess.run(cmd, capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
        except OSError as e:
            raise MediaError("DEPENDENCY_MISSING", f"cannot run ffprobe: {e}", tool="ffprobe") from None
        except subprocess.TimeoutExpired:
            raise MediaError("INPUT_UNREADABLE", f"ffprobe timed out on {self.path}") from None
        err = [strip_log_prefixes(ln) for ln in p.stderr.decode("utf-8", "replace").splitlines() if ln.strip()]
        if p.returncode != 0:
            reason = err[-1] if err else f"ffprobe exit code {p.returncode}"
            raise MediaError("INPUT_UNSUPPORTED", f"unrecognised or unreadable media: {self.path}: {reason}",
                             format="unknown")
        try:
            d = json.loads(p.stdout.decode("utf-8", "replace") or "{}")
        except ValueError:
            raise MediaError("INPUT_UNSUPPORTED", f"ffprobe returned unreadable output for {self.path}") from None
        streams = d.get("streams") or []
        fmt = d.get("format") or {}
        if not streams:
            raise MediaError("INPUT_NO_STREAM", f"no audio stream in {self.path}", container=fmt.get("format_name"))
        s = streams[0]
        rate = _num(s.get("sample_rate"), int)
        ch = _num(s.get("channels"), int)
        if not rate or not ch:
            raise MediaError("INPUT_UNSUPPORTED", f"audio stream without sample rate/channels in {self.path}")
        if not (W.MIN_RATE <= rate <= W.MAX_RATE):
            raise MediaError("INPUT_UNSUPPORTED", f"sample rate {rate} Hz outside {W.MIN_RATE}-{W.MAX_RATE} Hz: "
                                                  f"{self.path}", format=s.get("codec_name"))
        if ch > W.MAX_CHANNELS:
            raise MediaError("INPUT_UNSUPPORTED", f"{ch} channels: at most {W.MAX_CHANNELS} are supported: "
                                                  f"{self.path}", format=s.get("codec_name"))
        st = _num(s.get("start_time"))
        if st is None:
            st = _num(fmt.get("start_time"))
        layout = s.get("channel_layout") or None
        positions = FFMPEG_LAYOUTS.get(layout) if layout else None
        if positions is not None and len(positions) != ch:
            positions = None
        self.expected_duration = _num(s.get("duration"))
        self.info = AudioInfo(container=str(fmt.get("format_name") or "unknown"),
                              codec=str(s.get("codec_name") or "unknown"), sample_format="f32 (decoded)",
                              sample_rate=rate, channels=ch, frames=None, start_time=st if st is not None else 0.0,
                              positions=positions, channel_mask=None, channel_layout=layout,
                              bits_per_sample=_num(s.get("bits_per_raw_sample"), int), valid_bits=None,
                              format_tag=None)

    def blocks(self, block_frames: int, max_frames: int | None = None) -> Iterator:
        import numpy as np

        ch = self.info.channels
        frame_bytes = 4 * ch
        self.frames_read = 0
        cmd = [self.ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", self.url,
               "-map", "0:a:0", "-vn", "-sn", "-dn", "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1"]
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError as e:
            raise MediaError("DEPENDENCY_MISSING", f"cannot run ffmpeg: {e}", tool="ffmpeg") from None
        err_lines: deque = deque(maxlen=20)
        err_count = [0]

        def drain():
            for raw in proc.stderr:  # type: ignore[union-attr]
                ln = raw.decode("utf-8", "replace").strip()
                if ln:
                    err_count[0] += 1
                    err_lines.append(strip_log_prefixes(ln))

        th = threading.Thread(target=drain, daemon=True)
        th.start()
        capped = False
        eof = False
        leftover = 0
        try:
            while True:
                want = block_frames
                if max_frames is not None:
                    want = min(want, max_frames - self.frames_read)
                    if want <= 0:
                        if proc.stdout.read(frame_bytes):  # type: ignore[union-attr]
                            capped = True  # more audio exists beyond the cap
                        else:
                            eof = True
                        break
                need = want * frame_bytes
                buf = bytearray()
                while len(buf) < need:  # a pipe read may return short: keep reading until EOF
                    chunk = proc.stdout.read(need - len(buf))  # type: ignore[union-attr]
                    if not chunk:
                        break
                    buf += chunk
                n = len(buf) // frame_bytes
                if n:
                    x = np.frombuffer(bytes(buf[:n * frame_bytes]), dtype="<f4").astype(np.float64).reshape(n, ch)
                    self.frames_read += n
                    yield x
                if len(buf) < need:
                    leftover = len(buf) - n * frame_bytes
                    eof = True
                    break
        finally:
            if proc.poll() is None:
                if eof:  # normal end of stream: ffmpeg exits by itself
                    try:
                        proc.wait(timeout=60)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                else:  # cap reached, error, or the consumer stopped early: stop ffmpeg
                    proc.kill()
                    proc.wait()
            try:
                proc.stdout.close()  # type: ignore[union-attr]
            except OSError:
                pass
            th.join(timeout=10)
        rc = proc.returncode
        if capped:
            self.capped = True
            return
        msg = err_lines[-1] if err_lines else ""
        if rc != 0:
            if self.frames_read == 0:
                raise MediaError("INPUT_UNSUPPORTED", f"ffmpeg could not decode audio from {self.path}: "
                                                      f"{msg or f'exit code {rc}'}", format=self.info.codec)
            self.warnings.append(Warning_("DECODE_ERRORS", f"ffmpeg stopped with exit code {rc} after "
                                                           f"{self.frames_read} frames: {msg}", count=err_count[0] or 1))
        elif err_count[0]:
            self.warnings.append(Warning_("DECODE_ERRORS", f"ffmpeg reported errors while decoding: {msg}",
                                          count=err_count[0]))
        if leftover:
            self.warnings.append(Warning_("TRUNCATED", f"decoded stream ended with a partial frame ({leftover} bytes)"))
        exp = self.expected_duration
        got = self.frames_read / self.info.sample_rate
        if rc == 0 and exp is not None and exp > 0 and got < 0.9 * exp - 0.05:
            self.warnings.append(Warning_("TRUNCATED", f"decoded {got:.4f} s of audio but the stream declares "
                                                       f"{exp:.4f} s"))


def open_source(path: str, ffmpeg: str | None = None, ffprobe: str | None = None):
    """Files that start like RIFF/WAVE are read directly; anything else goes through ffmpeg.

    A file named .wav/.wave that is not RIFF/WAVE (an MP3 or FLAC renamed, say) is decoded by ffmpeg with an
    EXTENSION_MISMATCH warning. If ffmpeg cannot read it, or ffmpeg is not installed, it fails as
    INPUT_UNSUPPORTED (exit 2, "not a RIFF/WAVE file"): the file claimed to be a WAV, so ffmpeg is only a fallback.
    """
    family = W.sniff(path)
    if family is not None:
        return WavSource(path)
    if not path.lower().endswith(WAV_EXTENSIONS):
        return FfmpegSource(path, ffmpeg, ffprobe)
    try:
        src = FfmpegSource(path, ffmpeg, ffprobe)
    except MediaError as e:
        if e.code in ("DEPENDENCY_MISSING", "INPUT_UNSUPPORTED", "INPUT_NO_STREAM"):
            raise MediaError("INPUT_UNSUPPORTED", f"not a RIFF/WAVE file and ffmpeg could not decode it either "
                                                  f"({e.message}): {path}", format="unknown",
                             fallback_error=e.code) from None
        raise
    src.warnings.append(Warning_("EXTENSION_MISMATCH", f"{os.path.basename(path)} has a WAV extension but is not "
                                                       f"RIFF/WAVE; decoded by ffmpeg as {src.info.container} / "
                                                       f"{src.info.codec}"))
    return src
