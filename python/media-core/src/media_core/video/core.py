"""Video measurements: scan, motion events, frame selection and contact sheets (spec sections 3-6).

Each `run_*` function returns a `Run` (result dict, warnings, status). Reaching a cap raises MediaError
RESOURCE_LIMIT whose details carry the partial result (`details.partial_result`), because the frozen CLI
prints an error object for exit 6.
"""
from __future__ import annotations

import math
import os
import re
from collections import Counter
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Callable, Iterator

import numpy as np

from .._contracts import MediaError, Warning_, check_input_file, parse_region
from . import _ff
from .font import draw_text, format_time, text_size
from .png import write_png


@dataclass
class Run:
    result: dict
    warnings: list = field(default_factory=list)
    status: str = "ok"


# ---------------------------------------------------------------------------------------------------- helpers
def open_input(path: str, ffmpeg: str | None, ffprobe: str | None, need_ffmpeg: bool = True):
    """Validate the path, locate tools, probe. Returns (ffmpeg, ffprobe, probe_dict)."""
    check_input_file(path)
    ff, fp = _ff.tool_paths(ffmpeg, ffprobe, need_ffmpeg=need_ffmpeg)
    pr = _ff.probe_dict(path, fp)
    return ff, fp, pr


def make_decoder(path: str, ff: str, fp: str, pr: dict, vs: dict, **kw) -> _ff.Decoder:
    """A Decoder for the probed video stream: literal input, frames pinned to the first decoded size, and
    source frames without a PTS flagged (only checked when the stream declares no start time, as elementary
    streams such as raw .h264 do: ffmpeg would otherwise present estimated timestamps)."""
    missing = None
    if vs.get("start_time") is None:
        flags = _ff.missing_pts_flags(path, fp, vs["index"], pr.get("input_options"))
        missing = flags if any(flags) else None
    w, h = vs.get("width"), vs.get("height")
    size = (int(w), int(h)) if w and h else None
    return _ff.Decoder(path, ff, vs["index"], container_names=_ff.container_names(pr), source_size=size,
                       input_options=pr.get("input_options"), missing_pts=missing, **kw)


def region_pixels(region, width: int, height: int) -> tuple[int, int, int, int]:
    """Fractional region -> pixel box [x0, y0, x1, y1) on the decoded frame: floor for x0/y0, ceil for x1/y1,
    at least 1x1. A 1e-9 tolerance absorbs binary rounding (0.7 * 320 = 224.00000000000003 -> 224)."""
    if isinstance(region, str):
        region = parse_region(region)
    else:
        try:
            region = parse_region(",".join(repr(float(v)) for v in region))
        except TypeError:
            raise MediaError("ARGUMENT_INVALID", f"region must be 4 fractions: {region!r}") from None
    fx0, fy0, fx1, fy1 = region
    eps = 1e-9
    x0 = min(max(math.floor(fx0 * width + eps), 0), width)
    y0 = min(max(math.floor(fy0 * height + eps), 0), height)
    x1 = min(max(math.ceil(fx1 * width - eps), 0), width)
    y1 = min(max(math.ceil(fy1 * height - eps), 0), height)
    if x1 - x0 < 1:
        x0, x1 = (x0, x0 + 1) if x0 < width else (width - 1, width)
    if y1 - y0 < 1:
        y0, y1 = (y0, y0 + 1) if y0 < height else (height - 1, height)
    return x0, y0, x1, y1


def _declared(vs: dict) -> tuple[int | None, float | None]:
    return vs.get("declared_frames"), vs.get("duration")


def _tb_seconds(tb: str | None) -> float:
    if not tb:
        return 0.0
    try:
        return float(Fraction(tb))
    except (ValueError, ZeroDivisionError):
        return 0.0


@dataclass
class DeclaredEnd:
    """How the stream's declared duration maps to an end timestamp.

    `relative` is start + duration (the duration is a length measured from start_time); `absolute` is the
    duration itself read as an end timestamp on the container timeline (None when that reading is impossible
    or is not a candidate). `reading` names the reading chosen from the probe facts: "length", "end" or
    "ambiguous" (both are plausible; the truncation check then uses the earlier, more lenient end)."""
    start: float
    duration: float
    source: str          # "stream" (ffprobe stream duration), "tag" (Matroska DURATION tag) or "format"
    container: str
    relative: float
    absolute: float | None
    reading: str


def _declared_end(vs: dict, pr: dict | None) -> DeclaredEnd | None:
    """Declared end of the video stream, from ffprobe facts only (container, where the duration came from,
    whether the stream has its own duration). Stream values first; container values only when the file has
    a single stream, since a container's duration may come from a longer audio track.

    What ffmpeg 9 reports (measured with -output_ts_offset, see an internal stream report, not published):
    - a stream duration (MP4/MOV from the track and its edit list, MPEG-TS from the PTS span) is a length:
      the end is start_time + duration;
    - Matroska has no stream duration; its per-stream DURATION tag and the Segment duration (the format
      duration) are written by ffmpeg's muxer as the last timestamp on the segment timeline, i.e. an end time.
      Other writers may store a length, so with start_time > 0 both readings are plausible: ambiguous;
    - any other container's format duration with start_time > 0: ambiguous as well."""
    start, dur = vs.get("start_time"), vs.get("duration")
    source = vs.get("duration_source") or ("stream" if dur is not None else None)
    fmt = (pr or {}).get("format") or {}
    single = len((pr or {}).get("streams") or []) == 1
    if start is None:
        start = fmt.get("start_time") if single else None
    if dur is None and single:
        dur = fmt.get("duration")
        source = "format" if dur is not None else None
    if start is None or dur is None:
        return None
    container = str(fmt.get("name") or "")
    relative = start + dur
    absolute = dur if dur > start else None   # an end before the first frame is not a plausible end
    if source == "stream" or start <= 0 or absolute is None:
        reading = "length"
    else:
        reading = "ambiguous"
    return DeclaredEnd(start, dur, source, container, relative, absolute if reading == "ambiguous" else None,
                       reading)


_SOURCE_NAMES = {"tag": "DURATION tag", "format": "container duration", "stream": "stream duration"}


def finish_decode(st: _ff.DecodeStats, vs: dict, warnings: list, pr: dict | None = None, *,
                  check_truncation: bool = True) -> dict:
    """Shared integrity verdict after a decode. Appends warnings; returns the integrity fields.
    Raises INPUT_UNREADABLE when not a single frame could be decoded.

    Truncation (Lead decision, replaces "fewer frames than declared"): the demuxer reported an end-of-file
    style error, the decoded frames end more than 2 frame intervals before the declared stream end (see
    _declared_end: start + duration, or the duration itself where it is an end time), or an MPEG-TS file ends
    inside a transport packet (TS declares no duration of its own, so a cut there is only visible this way). Container frame counts are not used: with an MP4 edit list nb_frames includes
    pre-roll frames that are correctly never shown."""
    declared, _ = _declared(vs)
    if st.frames == 0 and not st.limit_reached:
        reason = " | ".join(st.error_samples[-3:] or st.stderr_tail[-3:]) or "no frames decoded"
        raise MediaError("INPUT_UNREADABLE", f"cannot decode any video frame: {reason}", reason=reason,
                         ffmpeg_exit=st.returncode)
    truncated = False
    trunc_msg = "input is truncated"
    if check_truncation and not st.limit_reached and not st.pipe_problem:
        if st.eof_error:
            truncated = True
            trunc_msg += ": the demuxer reported an early end of file"
        de = _declared_end(vs, pr)
        if de is not None and st.kept >= 2:
            interval = (st.last_t - st.first_t) / (st.kept - 1)
            decoded_end = st.last_t + interval
            if interval > 0:
                tol = 2 * interval
                end = de.relative
                if de.reading == "ambiguous":
                    # Judge against the earlier (lenient) end, unless the frames already run past it by more
                    # than the tolerance: then the end-time reading is contradicted and only the length remains.
                    if decoded_end - de.absolute <= tol:
                        end = de.absolute
                        if de.relative - decoded_end > tol >= end - decoded_end:
                            warnings.append(Warning_(
                                "DURATION_AMBIGUOUS",
                                f"the {_SOURCE_NAMES.get(de.source, de.source)} ({de.duration:.4f} s) of this "
                                f"{de.container or 'container'} stream starting at {de.start:.4f} s can be read as "
                                f"an end time ({de.absolute:.4f} s) or as a length (end {de.relative:.4f} s); the "
                                f"frames end at {decoded_end:.4f} s, so truncation was judged against the earlier "
                                "end (info only)"))
                if end - decoded_end > tol:
                    truncated = True
                    trunc_msg += (f": decoded frames end at {decoded_end:.4f} s, the stream declares {end:.4f} s"
                                  f" ({st.frames} frames decoded" + (f", {declared} declared)" if declared else ")"))
        fmt = (pr or {}).get("format") or {}
        pkt, size = fmt.get("ts_packet_size"), fmt.get("size")
        if not truncated and pkt and size and size % pkt:
            truncated = True
            trunc_msg += (f": the file ends inside a {pkt}-byte transport-stream packet ({size % pkt} bytes of "
                          "the last packet present)")
    if st.discontinuities:
        warnings.append(Warning_("DISCONTINUITY", "frame timestamps went backwards or repeated; those frames are "
                                 "excluded from timing results", st.discontinuities))
    if st.no_pts:
        warnings.append(Warning_("NO_PTS", "frames without a source timestamp (pts null) were excluded from "
                                 "timing results", st.no_pts))
    if st.decode_errors:
        first = (st.decode_samples or st.container_samples or [""])[0]
        warnings.append(Warning_("DECODE_ERRORS", "the input is damaged (decoder and demuxer errors; "
                                 f"{st.container_errors} from the demuxer): {first}", st.decode_errors))
    if st.container_errors:
        warnings.append(Warning_("CONTAINER_ERRORS", "the demuxer reported damaged or missing data: "
                                 + (st.container_samples[0] if st.container_samples else ""), st.container_errors))
    if st.resolution_changes:
        warnings.append(Warning_("RESOLUTION_CHANGED", "the decoded frame size changed mid-stream to "
                                 + ", ".join(f"{w}x{h}" for w, h in st.resolution_changes[:5])
                                 + f"; later frames were rescaled to the first size {vs.get('width')}x"
                                 f"{vs.get('height')} (regions map onto that size)", len(st.resolution_changes)))
    if st.pipe_problem:
        warnings.append(Warning_("FRAME_PIPE", f"frame data from ffmpeg stopped early: {st.pipe_problem}; "
                                 "results cover the frames read before it"))
    if st.pipeline_errors:
        warnings.append(Warning_("PIPELINE_ERRORS", "ffmpeg reported errors on the output side (not input "
                                 "damage): " + (st.pipeline_samples[0] if st.pipeline_samples else ""),
                                 st.pipeline_errors))
    if truncated:
        warnings.append(Warning_("TRUNCATED", trunc_msg))
    ffmpeg_failed = st.returncode not in (0, None)
    if ffmpeg_failed:
        warnings.append(Warning_("DECODER_EXIT", f"ffmpeg exited with code {st.returncode}: "
                                 + " | ".join(st.stderr_tail[-2:])))
    return {"truncated": truncated, "partial": bool(st.damaged or truncated or ffmpeg_failed)}


def _limit_error(what: str, n: int, result: dict, warnings: list) -> MediaError:
    return MediaError("RESOURCE_LIMIT", f"{what} limit of {n} reached; partial results in details.partial_result",
                      limit=n, partial_result=result,
                      warnings=[w.as_dict() if isinstance(w, Warning_) else w for w in warnings])


def _check_positive_int(name: str, v, lo: int = 1, hi: int | None = None):
    if v is None:
        return
    if not isinstance(v, int) or v < lo or (hi is not None and v > hi):
        rng = f"{lo}..{hi}" if hi is not None else f">= {lo}"
        raise MediaError("ARGUMENT_INVALID", f"{name} must be an integer {rng}: {v!r}")


def _check_finite(name: str, v: float, lo: float | None = None, strict: bool = False):
    if v is None or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise MediaError("ARGUMENT_INVALID", f"{name} must be a finite number: {v!r}")
    if lo is not None and (v <= lo if strict else v < lo):
        raise MediaError("ARGUMENT_INVALID", f"{name} must be {'>' if strict else '>='} {lo}: {v!r}")


# ---------------------------------------------------------------------------------------------------- scan
def run_scan(path: str, max_frames: int | None = None, ffmpeg: str | None = None,
             ffprobe: str | None = None) -> Run:
    _check_positive_int("--max-frames", max_frames)
    ff, fp, pr = open_input(path, ffmpeg, ffprobe)
    vs = _ff.video_stream(pr)
    dec = make_decoder(path, ff, fp, pr, vs, pix_fmt=None, max_frames=max_frames)
    deltas: Counter = Counter()
    prev_pts = None
    for fr in dec:
        if fr.discontinuous:
            continue
        if prev_pts is not None:
            deltas[fr.pts - prev_pts] += 1
        prev_pts = fr.pts
    st = dec.stats
    warnings: list = []
    integ = finish_decode(st, vs, warnings, pr)
    tb = _tb_seconds(st.time_base)
    interval = {"min": None, "median": None, "max": None}
    vfr = False
    if deltas:
        keys = sorted(deltas)
        total = sum(deltas.values())
        # median of the multiset of tick deltas
        def kth(k):
            acc = 0
            for d in keys:
                acc += deltas[d]
                if acc > k:
                    return d
            return keys[-1]
        med = (kth((total - 1) // 2) + kth(total // 2)) / 2
        interval = {"min": keys[0] * tb, "median": med * tb, "max": keys[-1] * tb}
        vfr = (keys[-1] - keys[0]) > 1 + 0.005 * med  # spec 3.2: intervals vary by > 1 tick + 0.5 % of median
    declared, declared_dur = _declared(vs)
    result = {
        "frames": st.frames, "kept_frames": st.kept,
        "first_t": st.first_t, "last_t": st.last_t,
        "duration_decoded": (st.last_t - st.first_t) if st.first_t is not None else None,
        "declared_frames": declared, "declared_duration": declared_dur,
        "start_time": vs.get("start_time"), "time_base": st.time_base, "stream_index": vs["index"],
        "frame_interval": interval, "vfr": vfr,
        "discontinuities": st.discontinuity_list, "discontinuity_count": st.discontinuities,
        "decode_errors": st.decode_errors, "container_errors": st.container_errors,
        "truncated": integ["truncated"], "error_samples": st.error_samples,
    }
    if st.limit_reached:
        raise _limit_error("--max-frames", max_frames, result, warnings)
    return Run(result, warnings, "partial" if integ["partial"] else "ok")


# ---------------------------------------------------------------------------------------------------- motion
def _grid_edges(n_px: int, n: int) -> np.ndarray:
    edges = np.unique(np.array([(i * n_px) // n for i in range(n + 1)], dtype=np.int64))
    return edges


class _EventBuilder:
    def __init__(self, threshold: float, gap: float, min_frames: int, tb: float):
        self.T, self.G, self.K, self.tb = threshold, gap, min_frames, tb
        self.events: list[dict] = []
        self.dropped_short = 0
        self.cur: dict | None = None
        self.first_inactive_t: float | None = None
        self.pending_max = 0.0

    def _close(self):
        c = self.cur
        if c is not None:
            if c["frames"] >= self.K:
                c["t_resolution"] = max(c["t_resolution"], self.tb)
                self.events.append(c)
            else:
                self.dropped_short += 1
        self.cur, self.first_inactive_t, self.pending_max = None, None, 0.0

    def add(self, index: int, t: float, interval: float, score: float):
        if score >= self.T:
            if self.cur is not None and self.first_inactive_t is not None and t - self.first_inactive_t >= self.G:
                self._close()
            if self.cur is None:
                self.cur = {"start": t, "end": t, "frames": 0, "peak_score": score, "peak_t": t,
                            "t_resolution": interval, "start_index": index, "end_index": index}
            else:
                self.cur["t_resolution"] = max(self.cur["t_resolution"], self.pending_max, interval)
            c = self.cur
            c["end"], c["end_index"] = t, index
            c["frames"] += 1
            if score > c["peak_score"]:
                c["peak_score"], c["peak_t"] = score, t
            self.first_inactive_t, self.pending_max = None, 0.0
        elif self.cur is not None:
            if self.first_inactive_t is None:
                self.first_inactive_t = t
            self.pending_max = max(self.pending_max, interval)
            if t - self.first_inactive_t >= self.G:
                self._close()

    def finish(self):
        self._close()


def run_motion(path: str, region, threshold: float = 8.0, gap: float = 0.25, grid: int = 4, min_frames: int = 1,
               max_frames: int | None = None, ffmpeg: str | None = None, ffprobe: str | None = None) -> Run:
    if isinstance(region, str):
        parse_region(region)  # argument errors before touching the input
    _check_finite("--threshold", threshold, 0.0)
    _check_finite("--gap", gap, 0.0)
    _check_positive_int("--grid", grid, 1, 16)
    _check_positive_int("--min-frames", min_frames)
    _check_positive_int("--max-frames", max_frames)
    ff, fp, pr = open_input(path, ffmpeg, ffprobe)
    vs = _ff.video_stream(pr)
    W, H = int(vs.get("width") or 0), int(vs.get("height") or 0)
    if W < 1 or H < 1:
        raise MediaError("INPUT_UNSUPPORTED", "video stream has no frame size", width=W, height=H)
    x0, y0, x1, y1 = region_pixels(region, W, H)
    rw, rh = x1 - x0, y1 - y0
    ey, ex = _grid_edges(rh, grid), _grid_edges(rw, grid)
    counts = np.outer(np.diff(ey), np.diff(ex)).astype(np.float64)
    ry, rx = ey[:-1], ex[:-1]
    dec = make_decoder(path, ff, fp, pr, vs, pix_fmt="gray", crop=(x0, y0, rw, rh), max_frames=max_frames)
    builder = None
    prev = None
    prev_t = None
    scored = 0
    hi = np.empty((rh, rw), dtype=np.uint8)
    lo = np.empty((rh, rw), dtype=np.uint8)
    for fr in dec:
        if fr.discontinuous:
            continue
        if builder is None:
            builder = _EventBuilder(float(threshold), float(gap), int(min_frames), _tb_seconds(fr.time_base))
        cur = fr.data
        if cur.shape != (rh, rw):
            raise MediaError("INTERNAL", f"decoded region size {cur.shape} != expected {(rh, rw)}")
        if prev is not None:
            # |a - b| on uint8 without widening: max(a, b) - min(a, b) never wraps
            np.maximum(cur, prev, out=hi)
            np.minimum(cur, prev, out=lo)
            np.subtract(hi, lo, out=hi)
            col = np.add.reduceat(hi, ry, axis=0, dtype=np.int32)  # <= 255 * rows: fits int32
            sums = np.add.reduceat(col, rx, axis=1, dtype=np.int64)
            score = float((sums / counts).max())
            builder.add(fr.index, fr.t, fr.t - prev_t, score)
            scored += 1
        prev, prev_t = cur, fr.t
    st = dec.stats
    warnings: list = []
    integ = finish_decode(st, vs, warnings, pr)
    if builder is None:
        builder = _EventBuilder(float(threshold), float(gap), int(min_frames), 0.0)
    builder.finish()
    events = builder.events
    result = {
        "events": events, "frames": st.frames, "kept_frames": st.kept, "scored_frames": scored,
        "region_px": [x0, y0, x1, y1], "width": W, "height": H,
        "grid": [len(ry), len(rx)],
        "first_t": st.first_t, "last_t": st.last_t,
        "duration": (st.last_t - st.first_t) if st.first_t is not None else None,
        "time_base": st.time_base,
        "decode_errors": st.decode_errors, "container_errors": st.container_errors,
        "discontinuities": st.discontinuities, "truncated": integ["truncated"],
        "dropped_short": builder.dropped_short,
    }
    if st.discontinuity_list:
        result["discontinuity_list"] = st.discontinuity_list[:100]
    if st.limit_reached:
        raise _limit_error("--max-frames", max_frames, result, warnings)
    status = "partial" if integ["partial"] else ("ok" if events else "empty")
    return Run(result, warnings, status)


# ---------------------------------------------------------------------------------------------------- selection
class OutputLimitReached(Exception):
    """_select was asked for more than `max_outputs` answers."""

    def __init__(self, limit: int) -> None:
        super().__init__(f"more than {limit} outputs")
        self.limit = limit


def _select(frames: Iterator[_ff.RawFrame], next_req: Callable[[int, float | None], float | None],
            bounded: bool, max_outputs: int | None = None
            ) -> Iterator[tuple[int, float, _ff.RawFrame | None, str | None]]:
    """For request k (nondecreasing times), yield (k, requested, frame displayed at that time or None, reason).

    The displayed frame is the last kept frame with t <= requested. `next_req(k, first_t)` returns the k-th
    request or None when there are no more. `bounded`: requests past the last frame are reported as None
    ("after_last"); otherwise the request stream simply ends with the input.
    `max_outputs`: a hard cap on answers, whatever the container claims about its duration; asking for one
    more raises OutputLimitReached (the caller turns it into RESOURCE_LIMIT with the partial result).
    """
    answers = _select_all(frames, next_req, bounded)
    if max_outputs is None:
        yield from answers
        return
    n = 0
    for item in answers:
        if n >= max_outputs:
            answers.close()
            raise OutputLimitReached(max_outputs)
        n += 1
        yield item


def _select_all(frames: Iterator[_ff.RawFrame], next_req: Callable[[int, float | None], float | None],
                bounded: bool) -> Iterator[tuple[int, float, _ff.RawFrame | None, str | None]]:
    k = 0
    req: float | None = None
    started = False
    prev = None
    first_t = None
    for fr in frames:
        if fr.discontinuous:
            continue
        if not started:
            first_t = fr.t
            req = next_req(0, first_t)
            started = True
        while req is not None and req < fr.t:
            yield (k, req, prev, None if prev is not None else "before_first")
            k += 1
            req = next_req(k, first_t)
        if req is None:
            return
        prev = fr
    if not started:
        req = next_req(0, None)
    while req is not None:
        if prev is not None and req <= prev.t:
            yield (k, req, prev, None)
        elif not bounded and prev is not None:
            return
        else:
            yield (k, req, None, "after_last" if prev is not None else "no_frames")
        k += 1
        req = next_req(k, first_t)


def _prepare_out_dir(out_dir: str) -> None:
    if not out_dir or "\x00" in out_dir:
        raise MediaError("OUTPUT_UNSAFE", f"invalid output directory: {out_dir!r}")
    if os.path.exists(out_dir) and not os.path.isdir(out_dir):
        raise MediaError("OUTPUT_UNSAFE", f"output path exists and is not a directory: {out_dir}", path=out_dir)
    try:
        os.makedirs(out_dir, exist_ok=True)
    except OSError as e:
        raise MediaError("OUTPUT_UNSAFE", f"cannot create output directory {out_dir}: {e.strerror or e}") from None


def _check_writable(out_dir: str, names: list[str]) -> None:
    """Before decoding: every known target must be absent or a regular file, and the directory writable.
    Raises OUTPUT_UNSAFE (exit 2) so no output is half-written for a predictable reason."""
    for n in names:
        p = os.path.join(out_dir, n)
        if os.path.lexists(p) and (os.path.islink(p) or not os.path.isfile(p)):
            raise MediaError("OUTPUT_UNSAFE", f"output path is in the way (not a regular file): {p}", path=p)
    probe = os.path.join(out_dir, f".tig-write-check-{os.getpid()}")
    try:
        with open(probe, "xb"):
            pass
        os.remove(probe)
    except OSError as e:
        raise MediaError("OUTPUT_UNSAFE", f"cannot write in output directory {out_dir}: {e.strerror or e}",
                         path=out_dir) from None


def _write_or_fail(path: str, write, written: list[str], out_dir: str) -> None:
    """Run write(); an OSError becomes OUTPUT_UNSAFE listing the files already written (details.written)."""
    try:
        write()
    except OSError as e:
        raise MediaError("OUTPUT_UNSAFE", f"cannot write {path}: {e.strerror or e}; "
                         f"{len(written)} file(s) were already written (details.written)", path=path,
                         out=out_dir, written=list(written)) from None
    written.append(os.path.basename(path))


def _existing(out_dir: str, pattern: str) -> list[str]:
    rx = re.compile(pattern)
    try:
        return sorted(n for n in os.listdir(out_dir) if rx.fullmatch(n))
    except OSError:
        return []


def _parse_times(text: str) -> list[float]:
    try:
        vals = [float(x) for x in text.split(",") if x.strip() != ""]
    except ValueError:
        raise MediaError("ARGUMENT_INVALID", f"--times must be comma-separated seconds: {text!r}") from None
    if not vals or any(not math.isfinite(v) for v in vals):
        raise MediaError("ARGUMENT_INVALID", f"--times must be comma-separated finite seconds: {text!r}")
    return vals


def run_frames(path: str, out_dir: str, times: str | list | None = None, every: float | None = None,
               width: int | None = None, overwrite: bool = False, ffmpeg: str | None = None,
               ffprobe: str | None = None, max_outputs: int | None = None) -> Run:
    if (times is None) == (every is None):
        raise MediaError("ARGUMENT_INVALID", "give exactly one of --every or --times")
    _check_positive_int("--max-outputs", max_outputs, 1)
    if every is not None:
        _check_finite("--every", every, 0.0, strict=True)
    req_list = None
    if times is not None:
        req_list = _parse_times(times) if isinstance(times, str) else [float(v) for v in times]
    _check_positive_int("--width", width, 1, 16384)
    ff, fp, pr = open_input(path, ffmpeg, ffprobe)
    vs = _ff.video_stream(pr)
    _prepare_out_dir(out_dir)
    if req_list is not None:
        names = [f"frame_{i + 1:04d}.png" for i in range(len(req_list))]
        clash = [n for n in names if os.path.exists(os.path.join(out_dir, n))]
    else:
        clash = _existing(out_dir, r"frame_\d{4,}\.png")
    if clash and not overwrite:
        raise MediaError("OUTPUT_EXISTS", f"output exists (use --overwrite): {os.path.join(out_dir, clash[0])}",
                         files=clash[:20])
    _check_writable(out_dir, names if req_list is not None else clash)
    if req_list is not None:
        order = sorted(range(len(req_list)), key=lambda i: req_list[i])
        sorted_reqs = [req_list[i] for i in order]

        def next_req(k, first_t):
            return sorted_reqs[k] if k < len(sorted_reqs) else None
        bounded = True
    else:
        order = None

        def next_req(k, first_t):
            return None if first_t is None else first_t + k * every
        bounded = False
    dec = make_decoder(path, ff, fp, pr, vs, pix_fmt="rgb24", width=width)
    picks: dict[int, dict] = {}
    out_of_range = 0
    written: list[str] = []
    limited = False
    try:
        for k, req, fr, reason in _select(iter(dec), next_req, bounded, max_outputs):
            pos = order[k] if order is not None else k
            name = f"frame_{pos + 1:04d}.png"
            if fr is None:
                out_of_range += 1
                picks[pos] = {"requested": req, "index": None, "t": None, "pts": None, "file": None,
                              "reason": reason}
                continue
            fpath = os.path.join(out_dir, name)
            _write_or_fail(fpath, lambda: write_png(fpath, fr.data, overwrite=overwrite), written, out_dir)
            picks[pos] = {"requested": req, "index": fr.index, "t": fr.t, "pts": fr.pts, "file": name}
    except OutputLimitReached:
        limited = True
    finally:
        dec.close()
    st = dec.stats
    warnings: list = []
    early_stop = st.returncode is None  # we stopped ffmpeg once every request was answered
    integ = finish_decode(st, vs, warnings, pr, check_truncation=not early_stop)
    if out_of_range:
        warnings.insert(0, Warning_("OUT_OF_RANGE", "requested times before the first or after the last frame "
                                    "returned t: null", out_of_range))
    frames = [picks[i] for i in sorted(picks)]
    result = {"frames": frames, "written": sum(1 for f in frames if f["file"]),
              "decoded_frames": st.frames, "stopped_early": early_stop,
              "first_t": st.first_t, "last_t": st.last_t, "time_base": st.time_base,
              "decode_errors": st.decode_errors, "discontinuities": st.discontinuities,
              "truncated": integ["truncated"]}
    if limited:
        raise _limit_error("--max-outputs", max_outputs, result, warnings)
    status = "partial" if integ["partial"] else ("ok" if result["written"] else "empty")
    return Run(result, warnings, status)


# ---------------------------------------------------------------------------------------------------- sheet
def run_sheet(path: str, out_dir: str, cols: int = 4, rows: int = 4, start: float | None = None,
              end: float | None = None, every: float | None = None, width: int = 320, overwrite: bool = False,
              max_sheets: int = 100, ffmpeg: str | None = None, ffprobe: str | None = None) -> Run:
    _check_positive_int("--cols", cols, 1, 64)
    _check_positive_int("--rows", rows, 1, 64)
    _check_positive_int("--width", width, 16, 4096)
    _check_positive_int("--max-sheets", max_sheets)
    for nm, v in (("--start", start), ("--end", end)):
        if v is not None:
            _check_finite(nm, v)
    if start is not None and end is not None and end < start:
        raise MediaError("ARGUMENT_INVALID", f"--end must be >= --start: {start} > {end}")
    if every is not None:
        _check_finite("--every", every, 0.0, strict=True)
    ff, fp, pr = open_input(path, ffmpeg, ffprobe)
    vs = _ff.video_stream(pr)
    _prepare_out_dir(out_dir)
    clash = _existing(out_dir, r"sheet_\d{3,}\.png|sheet\.json")
    if clash and not overwrite:
        raise MediaError("OUTPUT_EXISTS", f"output exists (use --overwrite): {os.path.join(out_dir, clash[0])}",
                         files=clash[:20])
    _check_writable(out_dir, sorted(set(clash) | {"sheet.json"}))
    dec = make_decoder(path, ff, fp, pr, vs, pix_fmt="rgb24", width=width)
    written: list[str] = []

    if every is not None:
        def next_req(k, first_t):
            base = start if start is not None else first_t
            if base is None:
                return None
            r = base + k * every
            return None if (end is not None and r > end) else r
        picks = ((req, fr, reason) for _, req, fr, reason in _select(iter(dec), next_req, end is not None))
    else:
        def all_frames():
            for fr in dec:
                if fr.discontinuous or (start is not None and fr.t < start):
                    continue
                if end is not None and fr.t > end:
                    return
                yield (None, fr, None)
        picks = all_frames()

    per = cols * rows
    gap, band_pad = 4, 3
    cells: list[dict] = []
    sheets: list[dict] = []
    canvas = None
    geom = None
    missing = 0
    limit_hit = False

    def flush():
        nonlocal canvas
        if canvas is None:
            return
        name = f"sheet_{len(sheets) + 1:03d}.png"
        n_cells = sum(1 for c in cells if c["sheet"] == name)
        spath = os.path.join(out_dir, name)
        img = canvas
        _write_or_fail(spath, lambda: write_png(spath, img, overwrite=overwrite), written, out_dir)
        sheets.append({"file": name, "cells": n_cells, "cols": cols, "rows": rows,
                       "width": int(canvas.shape[1]), "height": int(canvas.shape[0])})
        canvas = None

    try:
        for req, fr, reason in picks:
            if fr is None:
                missing += 1
                continue
            if geom is None:
                fh, fw = fr.data.shape[:2]
                label_h = text_size("0", 2)[1] + 2 * band_pad
                geom = (fw, fh, label_h)
            fw, fh, label_h = geom
            slot = len(cells) % per
            if slot == 0:
                flush()
                if len(sheets) >= max_sheets:
                    limit_hit = True
                    break
                canvas = np.full((gap + rows * (fh + label_h + gap), gap + cols * (fw + gap), 3), 32,
                                 dtype=np.uint8)
            r, c = divmod(slot, cols)
            cx, cy = gap + c * (fw + gap), gap + r * (fh + label_h + gap)
            img = fr.data
            ih, iw = min(img.shape[0], fh), min(img.shape[1], fw)
            canvas[cy:cy + ih, cx:cx + iw] = img[:ih, :iw]
            band_y = cy + fh
            canvas[band_y:band_y + label_h, cx:cx + fw] = 0
            label = format_time(fr.t)
            scale = 2 if text_size(label, 2)[0] + 2 * band_pad <= fw else 1
            draw_text(canvas, label, cx + band_pad, band_y + band_pad, (255, 255, 255), scale)
            cells.append({"cell": len(cells), "index": fr.index, "t": fr.t, "pts": fr.pts, "requested": req,
                          "sheet": f"sheet_{len(sheets) + 1:03d}.png", "row": r, "col": c,
                          "x": cx, "y": cy, "w": fw, "h": fh, "label": label,
                          "label_box": [cx, band_y, cx + fw, band_y + label_h]})
        if not limit_hit:
            flush()
    finally:
        dec.close()
    st = dec.stats
    warnings: list = []
    early = st.returncode is None
    integ = finish_decode(st, vs, warnings, pr, check_truncation=not early)
    if missing:
        warnings.insert(0, Warning_("OUT_OF_RANGE", "requested times outside the clip were skipped", missing))
    if limit_hit:
        cells = [c for c in cells if any(s["file"] == c["sheet"] for s in sheets)]
    result = {"sheets": sheets, "cells": cells, "cols": cols, "rows": rows,
              "decoded_frames": st.frames, "first_t": st.first_t, "last_t": st.last_t, "time_base": st.time_base,
              "decode_errors": st.decode_errors, "discontinuities": st.discontinuities,
              "truncated": integ["truncated"], "sheet_json": "sheet.json"}
    import json as _json
    jpath = os.path.join(out_dir, "sheet.json")
    text = _json.dumps({"schema": "tig.media-sheet/v0", "sheets": sheets, "cells": cells}, ensure_ascii=False,
                       indent=1)

    def write_json():
        with open(jpath, "w" if overwrite else "x", encoding="utf-8") as f:
            f.write(text)
    _write_or_fail(jpath, write_json, written, out_dir)
    if limit_hit:
        raise _limit_error("--max-sheets", max_sheets, result, warnings)
    status = "partial" if integ["partial"] else ("ok" if cells else "empty")
    return Run(result, warnings, status)
