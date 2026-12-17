"""ffprobe / ffmpeg subprocess layer for the video commands (Stream A).

Everything here talks to the external binaries with argument lists (never a shell). Frame timestamps come from
ffmpeg's `showinfo` filter, which prints each frame's own PTS and the filter-input time base; pixel data comes
from the same ffmpeg process as raw frames on stdout. Both are in output order, one showinfo line per frame,
so frame n on stdout is paired with showinfo entry n.

Timing rules (CONTRACTS section 1, spec section 4):
- `-copyts` keeps the demuxer's timestamps (no re-zeroing, no discontinuity "correction" by the CLI);
- `-fps_mode passthrough` passes every decoded frame through at its own time (no duplication or dropping);
- `-noautorotate` keeps the decoded (coded) frame orientation; rotation metadata is only reported by probe.
"""
from __future__ import annotations

import json
import queue
import re
import subprocess
import threading
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Iterator

import numpy as np

from .._contracts import MediaError, find_tool

# Lines written by `-loglevel +level+verbose`: any number of "[context @ address] " prefixes (ffmpeg 9 prints e.g.
# "[vist#0:0/vp9 @ ..] [dec:vp9 @ ..] [error] ..."), then the "[level] " tag, then the message.
_LINE_RE = re.compile(r"^(?P<ctxs>(?:\[[^\[\]]*? @ (?:0x)?[0-9A-Fa-f]+\] )*)\[(?P<lvl>[a-z]+)\] (?P<msg>.*)$")
_CTX_RE = re.compile(r"\[([^\[\]]*?) @ (?:0x)?[0-9A-Fa-f]+\]")
# Our own output side (filters, encoder, muxer): never input damage.
_OUTPUT_CTX = ("out#", "vost#", "enc:", "mux", "Parsed_", "vf#", "AVFilterGraph", "graph", "fc#", "swscaler",
               "auto_scale", "auto_scaler", "sws")
_MUXER_MSG_RE = re.compile(r"to muxer|non monotonically increasing dts|Non-monotonic DTS|muxing|Error writing",
                           re.IGNORECASE)
_RECONF_RE = re.compile(r"Reconfiguring filter graph because video parameters changed.*?(\d+)x(\d+)")
_SHOWINFO_N = re.compile(r"\bn:\s*(\d+)\s+pts:\s*(\S+)")
_SHOWINFO_S = re.compile(r"\bs:(\d+)x(\d+)")
_SHOWINFO_TB = re.compile(r"config in time_base:\s*(\d+)/(\d+)")
_SEVERE = {"panic", "fatal", "error"}
# Warning-level messages that describe damage (English, localisation-free ffmpeg messages).
_DAMAGE_RE = re.compile(
    r"corrupt|invalid|error|conceal|missing|truncat|partial file|damaged|overread|non-existing|out of range|"
    r"broken|incomplete|illegal|bad |decode_slice|no frame|unexpected|not enough|exceeds|reference|mmco|"
    r"cabac|\bcbp\b|desync|top block|left block|end of file|\beof\b",
    re.IGNORECASE,
)
_EOF_RE = re.compile(r"partial file|truncat|end of file|\beof\b|incomplete|premature", re.IGNORECASE)
_LOW_SCORE_RE = re.compile(r"detected only with low score", re.IGNORECASE)
# ffmpeg's own per-stream count, printed at `verbose` level by the main thread after every worker thread has
# finished ("Input stream #0:0 (video): 40 packets read (...); 39 frames decoded; 1 decode errors;").
# It is the authoritative decoder error count: a decoder thread's error LINE can lose its "[ctx] [error]"
# prefix when ffmpeg's logger interleaves it into another thread's multi-part line (showinfo prints its
# "color_range:..." line in several calls), e.g. "[Parsed_showinfo_0 @ ..] [info] color_range:pcError
# submitting packet to decoder: ...". Lines are still counted; the summary only adds what they missed.
_DECODE_STATS_RE = re.compile(r"Input stream #\d+:(?P<idx>\d+) \([^)]*\):.*?\b(?P<n>\d+) decode errors")


def tool_paths(ffmpeg: str | None = None, ffprobe: str | None = None, need_ffmpeg: bool = True) -> tuple[str | None, str]:
    """Locate the binaries (exit 4 via MediaError when missing). ffmpeg first, so a missing ffmpeg is reported."""
    ff = find_tool("ffmpeg", ffmpeg) if need_ffmpeg else None
    fp = find_tool("ffprobe", ffprobe)
    return ff, fp


def _num(v) -> float | None:
    if v is None or v == "N/A" or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _int(v) -> int | None:
    if v is None or v == "N/A" or v == "":
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _frac(v) -> Fraction | None:
    if not v or v in ("N/A", "0/0"):
        return None
    try:
        f = Fraction(v)
    except (ValueError, ZeroDivisionError):
        return None
    return f if f > 0 else None


def _last_lines(text: str, n: int = 3) -> str:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return " | ".join(lines[-n:])


def literal_input(path: str) -> str:
    """The input URL for ffmpeg/ffprobe that names exactly this file: the `file:` protocol, so a name such as
    `concat:x` or `pipe:1` is never read as another protocol."""
    return "file:" + path


def run_ffprobe(path: str, ffprobe: str, input_options: list | None = None) -> dict:
    """Return ffprobe's format+streams JSON, or raise MediaError (exit 2) with ffprobe's reason in details."""
    cmd = [ffprobe, "-hide_banner", "-v", "warning", *(input_options or []), "-print_format", "json",
           "-show_format", "-show_streams", "-i", literal_input(path)]
    try:
        p = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, timeout=120)
    except OSError as e:
        raise MediaError("DEPENDENCY_MISSING", f"cannot run ffprobe: {e}", tool="ffprobe") from None
    except subprocess.TimeoutExpired:
        raise MediaError("INPUT_UNREADABLE", f"ffprobe timed out on {path}", path=path) from None
    err = p.stderr.decode("utf-8", "replace").replace(f"{literal_input(path)}: ", "").replace(f"{path}: ", "")
    if p.returncode != 0:
        reason = _last_lines(err) or f"ffprobe exit code {p.returncode}"
        code = "INPUT_UNREADABLE"
        if re.search(r"Invalid data found when processing input|unknown format|could not find codec", err, re.I) \
                and not re.search(r"moov atom not found|partial file", err, re.I):
            code = "INPUT_UNSUPPORTED"
        raise MediaError(code, f"cannot open video: {path}: {reason}", path=path, reason=reason, tool="ffprobe")
    if _LOW_SCORE_RE.search(err):
        reason = _last_lines(err)
        raise MediaError("INPUT_UNSUPPORTED", f"not a recognised media file: {path}: {reason}", path=path,
                         reason=reason, tool="ffprobe")
    try:
        data = json.loads(p.stdout.decode("utf-8", "replace") or "{}")
    except json.JSONDecodeError as e:
        raise MediaError("INPUT_UNREADABLE", f"cannot parse ffprobe output for {path}: {e}", path=path) from None
    if not data.get("format"):
        raise MediaError("INPUT_UNSUPPORTED", f"not a recognised media file: {path}", path=path,
                         reason=_last_lines(err))
    return data


def _rotation(s: dict) -> float | None:
    for sd in s.get("side_data_list") or []:
        if "rotation" in sd:
            return _num(sd.get("rotation"))
    return _num((s.get("tags") or {}).get("rotate"))


# The image2 demuxer expands printf patterns (`shot%d.png`) into file sequences; `-pattern_type none` makes it
# open the named file literally. Other demuxers reject that option, so it is only added for image2.
_LITERAL_IMAGE = ["-pattern_type", "none"]


def ts_packet_size(path: str) -> int | None:
    """Packet size of an MPEG transport stream (188, M2TS 192 with its 4-byte prefix, or 204), found from the
    0x47 sync bytes of the first packets; None when the head of the file does not show a clean packet grid."""
    try:
        with open(path, "rb") as f:
            head = f.read(204 * 6)
    except OSError:
        return None
    for size, sync in ((188, 0), (192, 4), (204, 0)):
        n = (len(head) - sync) // size
        if n >= 2 and all(head[sync + k * size] == 0x47 for k in range(min(n, 5))):
            return size
    return None


def probe_dict(path: str, ffprobe: str) -> dict:
    """The `probe` result (spec 3.1) built from ffprobe's JSON, for exactly the file at `path`."""
    opts: list = []
    try:
        data = run_ffprobe(path, ffprobe)
    except MediaError:
        if "%" not in path:
            raise
        opts = list(_LITERAL_IMAGE)
        data = run_ffprobe(path, ffprobe, opts)
    if not opts and ((data.get("format") or {}).get("format_name") or "") == "image2":
        opts = list(_LITERAL_IMAGE)
        data = run_ffprobe(path, ffprobe, opts)
    fmt = data.get("format") or {}
    streams = []
    vfr_reasons: list[str] = []
    video_index = None
    for s in data.get("streams") or []:
        typ = s.get("codec_type") or "unknown"
        disp = s.get("disposition") or {}
        attached = bool(disp.get("attached_pic"))
        r = _frac(s.get("r_frame_rate"))
        a = _frac(s.get("avg_frame_rate"))
        nb = _int(s.get("nb_frames"))
        dur = _num(s.get("duration"))
        dur_src = "stream" if dur is not None else None
        if dur is None:  # Matroska/WebM: per-stream DURATION tag "HH:MM:SS.nnnnnnnnn"
            m = re.fullmatch(r"(\d+):(\d+):(\d+(?:\.\d+)?)", str((s.get("tags") or {}).get("DURATION", "")).strip())
            if m:
                dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
                dur_src = "tag"
        st = {
            "index": s.get("index"), "type": typ, "codec": s.get("codec_name"),
            "codec_long_name": s.get("codec_long_name"),
            "time_base": s.get("time_base"), "start_time": _num(s.get("start_time")),
            "start_pts": _int(s.get("start_pts")), "duration": dur, "duration_source": dur_src,
            "r_frame_rate": s.get("r_frame_rate"), "avg_frame_rate": s.get("avg_frame_rate"),
            "declared_frames": nb,
        }
        if typ == "video":
            st.update({"width": s.get("width"), "height": s.get("height"), "pix_fmt": s.get("pix_fmt"),
                       "rotation": _rotation(s), "attached_pic": attached})
            if not attached and video_index is None:
                video_index = s.get("index")
                if r is not None and a is not None and r != a:
                    vfr_reasons.append(f"r_frame_rate {s.get('r_frame_rate')} != avg_frame_rate {s.get('avg_frame_rate')}")
                if nb is not None and dur is not None and a is not None:
                    expect = dur * float(a)
                    if abs(expect - nb) > 2:
                        vfr_reasons.append(f"declared frames {nb} != duration x avg_frame_rate ({expect:.2f})")
        elif typ == "audio":
            st.update({"sample_rate": _int(s.get("sample_rate")), "channels": s.get("channels"),
                       "channel_layout": s.get("channel_layout")})
        streams.append(st)
    has_video = video_index is not None
    return {
        "format": {"name": fmt.get("format_name"), "long_name": fmt.get("format_long_name"),
                   "duration": _num(fmt.get("duration")), "start_time": _num(fmt.get("start_time")),
                   "size": _int(fmt.get("size")), "bit_rate": _int(fmt.get("bit_rate")),
                   "nb_streams": fmt.get("nb_streams"),
                   "ts_packet_size": ts_packet_size(path) if fmt.get("format_name") == "mpegts" else None},
        "duration": _num(fmt.get("duration")),
        "streams": streams,
        "has_video": has_video,
        "has_audio": any(s["type"] == "audio" for s in streams),
        "video_stream": video_index,
        "vfr_suspected": bool(vfr_reasons),
        "vfr_reasons": vfr_reasons,
        "rotation_applied": False,
        "input_options": opts,
    }


def video_stream(pr: dict) -> dict:
    """The stream record of the first real video stream, or MediaError INPUT_NO_STREAM."""
    if not pr.get("has_video"):
        raise MediaError("INPUT_NO_STREAM", "no video stream in input", streams=[s["type"] for s in pr["streams"]])
    for s in pr["streams"]:
        if s["index"] == pr["video_stream"]:
            return s
    raise MediaError("INPUT_NO_STREAM", "no video stream in input")


@dataclass
class RawFrame:
    index: int            # position in ffmpeg's output order (after filtering), counting every decoded frame
    t: float | None       # pts * time_base, seconds (None when the frame has no PTS)
    pts: int | None
    time_base: str | None
    data: np.ndarray | None  # (h, w) gray or (h, w, 3) rgb; None in scan mode
    discontinuous: bool   # PTS <= previous kept PTS, or no PTS: excluded from timing results (C-T6)


@dataclass
class DecodeStats:
    frames: int = 0                 # every frame ffmpeg output
    kept: int = 0                   # frames with a usable, increasing PTS
    discontinuities: int = 0
    discontinuity_list: list = field(default_factory=list)  # first 1000: {index, t, prev_t}
    no_pts: int = 0
    decode_errors: int = 0           # input damage: decoder + demuxer (container) messages
    container_errors: int = 0        # sub-count of decode_errors reported by the demuxer
    eof_error: bool = False
    error_samples: list = field(default_factory=list)  # first 20 damage lines
    decode_samples: list = field(default_factory=list)
    container_samples: list = field(default_factory=list)
    limit_reached: bool = False
    returncode: int | None = None
    time_base: str | None = None
    first_t: float | None = None
    last_t: float | None = None
    stderr_tail: list = field(default_factory=list)
    pipeline_errors: int = 0         # errors from our own filter/encoder/muxer side (not input damage)
    pipeline_samples: list = field(default_factory=list)
    resolution_changes: list = field(default_factory=list)  # new decoded sizes [w, h] after the first
    pipe_problem: str | None = None  # unexpected EOF or size mismatch on the frame pipe

    @property
    def damaged(self) -> bool:
        return bool(self.decode_errors or self.container_errors or self.discontinuities or self.no_pts
                    or self.pipeline_errors or self.resolution_changes or self.pipe_problem)


class Decoder:
    """Stream decoded frames from ffmpeg with their own PTS. Use as an iterator; call close() when done early.

    pix_fmt: "gray", "rgb24" or None (scan: decode only, no pixels).
    crop: (x, y, w, h) in decoded pixels, applied before scaling. width: scale to this width (aspect kept).
    max_frames: stop after this many output frames if more exist (stats.limit_reached).
    At most a few frame buffers are alive at once: the one being returned and the one being read.
    """

    def __init__(self, path: str, ffmpeg: str, stream_index: int, *, pix_fmt: str | None = "gray",
                 crop: tuple[int, int, int, int] | None = None, width: int | None = None,
                 max_frames: int | None = None, container_names: tuple[str, ...] = (),
                 source_size: tuple[int, int] | None = None, input_options: list | None = None,
                 missing_pts: bytearray | None = None):
        self.path, self.pix_fmt, self.max_frames = path, pix_fmt, max_frames
        self.stats = DecodeStats()
        self._containers = tuple(n for n in container_names if n)
        self._source_size = source_size
        self._missing_pts = missing_pts
        self._stream_index = stream_index
        self._decoder_line_errors = 0          # decode errors counted from decoder-side log lines
        self._summary_decode_errors: int | None = None  # ffmpeg's end-of-run count for our stream
        filters = []
        if source_size and pix_fmt:
            # Pin every frame to the first (probed) decoded size. If the stream changes resolution, ffmpeg
            # rebuilds the filter graph; this scale keeps the pipe at one frame size (pixels rescaled, reported
            # as RESOLUTION_CHANGED) and is a pass-through while the size is unchanged.
            filters.append(f"scale={source_size[0]}:{source_size[1]}:flags=bicubic")
        if crop is not None:
            x, y, w, h = crop
            filters.append(f"crop={w}:{h}:{x}:{y}:exact=1")
        if pix_fmt:
            filters.append(f"format={pix_fmt}")
        if width:
            filters.append(f"scale={int(width)}:-1:flags=area")
            if pix_fmt:
                filters.append(f"format={pix_fmt}")
        filters.append("showinfo=checksum=0")
        # After showinfo has recorded each frame's own PTS, the output packets are renumbered 0,1,2,... by the
        # `setts` bitstream filter, so the raw/null muxer always sees increasing timestamps even for repeated or
        # backwards PTS, and across filter-graph rebuilds. This affects only the pipe, never reported times.
        # verbose (not info): ffmpeg then prints its per-stream decode error count at the end (see
        # _DECODE_STATS_RE); only error/warning lines are classified, so the extra verbose lines change nothing else
        cmd = [ffmpeg, "-hide_banner", "-nostdin", "-nostats", "-loglevel", "+level+verbose",
               "-max_error_rate", "1", "-copyts", "-noautorotate", *(input_options or []),
               "-i", literal_input(path),
               "-map", f"0:{stream_index}", "-vf", ",".join(filters), "-fps_mode", "passthrough",
               "-bsf:v", "setts=pts=N:dts=N"]
        if pix_fmt:
            cmd += ["-f", "rawvideo", "-pix_fmt", pix_fmt, "pipe:1"]
        else:
            cmd += ["-f", "null", "-"]
        self._bpp = {"gray": 1, "rgb24": 3, None: 0}[pix_fmt]
        try:
            self._proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL,
                                          stdout=subprocess.PIPE if pix_fmt else subprocess.DEVNULL,
                                          stderr=subprocess.PIPE, bufsize=1 << 20)
        except OSError as e:
            raise MediaError("DEPENDENCY_MISSING", f"cannot run ffmpeg: {e}", tool="ffmpeg") from None
        self._q: queue.Queue = queue.Queue()
        self._stopping = False
        self._closed = False
        self._eof = False
        self._lock = threading.Lock()
        self._reader = threading.Thread(target=self._read_stderr, daemon=True)
        self._reader.start()

    # -- stderr -------------------------------------------------------------------------------------------
    def _classify(self, ctxs: list, lvl: str, msg: str) -> None:
        if self._stopping:
            return
        severe = lvl in _SEVERE
        if not severe and not (lvl == "warning" and _DAMAGE_RE.search(msg)):
            return
        st = self.stats
        label = "".join(f"[{c}] " for c in ctxs) or "[-] "
        sample = f"{label}[{lvl}] {msg}"[:300]
        decoder_side = any(c.startswith(("dec:", "vist#")) for c in ctxs)
        container_side = not decoder_side and any(c.startswith("in#") or c in self._containers for c in ctxs)
        output_side = not decoder_side and not container_side and (
            _MUXER_MSG_RE.search(msg) is not None or any(c.startswith(_OUTPUT_CTX) for c in ctxs))
        with self._lock:
            if output_side:
                if severe:
                    st.pipeline_errors += 1
                    if len(st.pipeline_samples) < 5:
                        st.pipeline_samples.append(sample)
                return
            st.decode_errors += 1
            if decoder_side:
                self._decoder_line_errors += 1
            if container_side:
                st.container_errors += 1
                if _EOF_RE.search(msg):
                    st.eof_error = True
            if len(st.error_samples) < 20:
                st.error_samples.append(sample)
            samples = st.container_samples if container_side else st.decode_samples
            if len(samples) < 5:
                samples.append(sample)

    def _read_stderr(self) -> None:
        tb: tuple[int, int] | None = None
        tail: list[str] = []
        try:
            for raw in self._proc.stderr:  # type: ignore[union-attr]
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                m = _LINE_RE.match(line)
                if not m:
                    continue
                ctxs = _CTX_RE.findall(m.group("ctxs"))
                lvl, msg = m.group("lvl"), m.group("msg")
                md = _DECODE_STATS_RE.search(msg) if lvl == "verbose" else None
                if md:
                    if int(md.group("idx")) == self._stream_index:
                        self._summary_decode_errors = int(md.group("n"))
                    continue
                ctx = ctxs[-1] if ctxs else None
                if ctx and ctx.startswith("Parsed_showinfo"):
                    mt = _SHOWINFO_TB.search(msg)
                    if mt:
                        tb = (int(mt.group(1)), int(mt.group(2)))
                        continue
                    mn = _SHOWINFO_N.search(msg)
                    if mn:
                        ms = _SHOWINFO_S.search(msg)
                        pts_s = mn.group(2)
                        try:
                            pts = int(pts_s)
                        except ValueError:
                            pts = None
                        size = (int(ms.group(1)), int(ms.group(2))) if ms else None
                        self._q.put((int(mn.group(1)), pts, tb, size))
                    continue
                mr = _RECONF_RE.search(msg)
                if mr and self._source_size and not self._stopping:
                    size = [int(mr.group(1)), int(mr.group(2))]
                    prev = self.stats.resolution_changes[-1] if self.stats.resolution_changes \
                        else list(self._source_size)
                    if size != prev:
                        self.stats.resolution_changes.append(size)
                if lvl in _SEVERE or lvl == "warning":
                    tail.append(line[:300])
                    del tail[:-10]
                self._classify(ctxs, lvl, msg)
        except (OSError, ValueError):
            pass
        finally:
            self.stats.stderr_tail = tail
            self._reconcile_decode_errors()
            self._q.put(None)

    def _reconcile_decode_errors(self) -> None:
        """Add the decoder errors ffmpeg counted but whose log line was garbled (see _DECODE_STATS_RE)."""
        n = self._summary_decode_errors
        if n is None or self._stopping:
            return
        missed = n - self._decoder_line_errors
        if missed <= 0:
            return
        st = self.stats
        sample = (f"[-] [error] {missed} decode error(s) counted by ffmpeg's end-of-run statistics whose log line "
                  f"was interleaved with another thread's output")
        with self._lock:
            st.decode_errors += missed
            self._decoder_line_errors += missed
            if len(st.error_samples) < 20:
                st.error_samples.append(sample)
            if len(st.decode_samples) < 5:
                st.decode_samples.append(sample)

    # -- frames -------------------------------------------------------------------------------------------
    def _read_exact(self, n: int) -> bytearray | None:
        buf = bytearray(n)
        view = memoryview(buf)
        got = 0
        out = self._proc.stdout
        while got < n:
            k = out.readinto(view[got:])  # type: ignore[union-attr]
            if not k:
                return None
            got += k
        return buf

    def __iter__(self) -> Iterator[RawFrame]:
        st = self.stats
        prev_pts: int | None = None
        expect_size = None
        try:
            while True:
                item = self._q.get()
                if item is None:
                    self._eof = True
                    if self._bpp and self._proc.stdout.read(1):  # type: ignore[union-attr]
                        st.pipe_problem = "ffmpeg wrote more frame data than it reported frames"
                    break
                n, pts, tb, size = item
                if self.max_frames is not None and st.frames >= self.max_frames:
                    st.limit_reached = True
                    break
                data = None
                if self._bpp:
                    if size is None:
                        raise MediaError("INTERNAL", "ffmpeg showinfo line without frame size")
                    if expect_size is None:
                        expect_size = size
                    elif size != expect_size:
                        st.pipe_problem = f"frame size changed on the pipe: {expect_size} -> {size}"
                        break
                    w, h = size
                    buf = self._read_exact(w * h * self._bpp)
                    if buf is None:
                        st.pipe_problem = f"unexpected end of frame data at frame {st.frames}"
                        break
                    arr = np.frombuffer(buf, dtype=np.uint8)
                    data = arr.reshape(h, w) if self._bpp == 1 else arr.reshape(h, w, 3)
                if self._missing_pts is not None and st.frames < len(self._missing_pts) \
                        and self._missing_pts[st.frames]:
                    pts = None  # the source frame has no PTS: ffmpeg's estimate is not presented as real
                tb_s = f"{tb[0]}/{tb[1]}" if tb else None
                if st.time_base is None:
                    st.time_base = tb_s
                t = float(Fraction(pts * tb[0], tb[1])) if (pts is not None and tb) else None
                disc = False
                if t is None:
                    st.no_pts += 1
                    disc = True
                elif prev_pts is not None and pts <= prev_pts:
                    disc = True
                    st.discontinuities += 1
                    if len(st.discontinuity_list) < 1000:
                        st.discontinuity_list.append({"index": st.frames, "t": t, "prev_t": st.last_t})
                else:
                    prev_pts = pts
                    st.kept += 1
                    if st.first_t is None:
                        st.first_t = t
                    st.last_t = t
                fr = RawFrame(st.frames, t, pts, tb_s, data, disc)
                st.frames += 1
                yield fr
        finally:
            self.close()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        p = self._proc
        if self._eof:
            # ffmpeg closed stderr: it is finishing on its own, so wait for its real exit code
            try:
                p.wait(timeout=60)
            except subprocess.TimeoutExpired:
                pass
        if p.poll() is None:
            # stopped early (limit or caller): the remaining stderr is about the kill, not the input
            self._stopping = True
            try:
                p.kill()
            except OSError:
                pass
        try:
            if p.stdout:
                p.stdout.close()
        except OSError:
            pass
        p.wait()
        self._reader.join(timeout=30)
        self.stats.returncode = None if self._stopping else p.returncode


def missing_pts_flags(path: str, ffprobe: str, stream_index: int, input_options: list | None = None) -> bytearray:
    """Per decoded frame (presentation order), 1 when ffprobe reports no PTS for it (pts=N/A), else 0.
    A separate ffprobe pass, used only when the stream declares no start time (elementary streams)."""
    cmd = [ffprobe, "-v", "error", *(input_options or []), "-select_streams", str(stream_index),
           "-show_entries", "frame=pts", "-of", "csv=p=0", "-i", literal_input(path)]
    flags = bytearray()
    try:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError as e:
        raise MediaError("DEPENDENCY_MISSING", f"cannot run ffprobe: {e}", tool="ffprobe") from None
    for raw in p.stdout:  # type: ignore[union-attr]
        v = raw.decode("ascii", "replace").strip().rstrip(",").strip()
        if v:
            flags.append(0 if re.fullmatch(r"-?\d+", v) else 1)
    p.wait()
    return flags


def container_names(pr: dict) -> tuple[str, ...]:
    name = (pr.get("format") or {}).get("name") or ""
    return (name,) + tuple(name.split(","))
