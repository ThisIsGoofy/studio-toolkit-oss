"""Tools backed by ffmpeg filters: scenes, black_frames, frozen_frames, silences (spec §3).

One ffmpeg run decodes the input once with `-copyts` (container time is kept, CONTRACTS C-T1) and
`-fps_mode passthrough` (no frame-rate conversion). `showinfo=checksum=0` lists every frame's integer
PTS and the time base, so event times are exact frame times; the detectors' own printed times are
snapped to those frames.

Segment fields (video): `start` = t of the first frame in the segment, `end` = t of the last frame in
it (CONTRACTS C-T3), `end_exclusive` = t of the first frame after it (ffmpeg's `*_end`), `duration`
= ffmpeg's duration (`end_exclusive - start`). An `open_ended` segment runs to the end of the stream.
Silences carry sample times: `end_exclusive` is ffmpeg's `silence_end`, `end` is one sample earlier.

Log trust: every filter in the graph is given an instance name with a random per-run tag
(`blackdetect@tig1a2b...`), and only lines carrying exactly that context are measured (see ffparse). The
input's metadata is not copied to the null output (`-map_metadata -1 -map_chapters -1`), so it is not dumped a
second time after the filters start. The `filter` field of a result is the chain without the tags.
"""
from __future__ import annotations

import bisect
import json
import math
import secrets
from dataclasses import dataclass
from typing import Any

from . import procs
from .common import CallContext, Cancelled, Settings, envelope, ffmpeg_input_arg, find_tool, input_info
from .errors import ToolError
from .ffparse import FilterLog


# ---------------------------------------------------------------------------- stream info
def ffprobe_streams(settings: Settings, real: str, ctx: CallContext) -> dict[str, Any]:
    ffprobe = find_tool("ffprobe", settings.ffprobe)
    cmd = [ffprobe, "-v", "error", "-show_entries",
           "format=duration,start_time:stream=index,codec_type,sample_rate,start_time,duration,width,height,"
           "time_base:stream_disposition=attached_pic",
           "-of", "json", ffmpeg_input_arg(real)]
    r = procs.run(cmd, timeout=min(settings.timeout, 120), cancel_event=ctx.cancel)
    if r.cancelled:
        raise Cancelled()
    if r.timed_out:
        raise ToolError("RESOURCE_LIMIT", "ffprobe timed out", {"timeout_s": min(settings.timeout, 120)})
    if r.returncode != 0:
        raise ToolError("INPUT_UNSUPPORTED", "ffprobe cannot read the input",
                        {"ffprobe_stderr": r.stderr_tail[-5:]})
    try:
        data = json.loads(r.stdout.decode("utf-8", errors="replace") or "{}")
    except ValueError:
        raise ToolError("INPUT_UNSUPPORTED", "ffprobe produced no readable description")
    streams = data.get("streams") or []
    video = [s for s in streams if s.get("codec_type") == "video"
             and not (s.get("disposition") or {}).get("attached_pic")]
    audio = [s for s in streams if s.get("codec_type") == "audio"]

    def f(x: Any) -> float | None:
        try:
            v = float(x)
        except (TypeError, ValueError):
            return None
        return v if math.isfinite(v) else None

    fmt = data.get("format") or {}
    info = {"has_video": bool(video), "has_audio": bool(audio),
            "format_duration": f(fmt.get("duration")), "format_start": f(fmt.get("start_time"))}
    if audio:
        a = audio[0]
        sr = f(a.get("sample_rate"))
        info["audio"] = {"sample_rate": int(sr) if sr else None, "start_time": f(a.get("start_time")),
                         "duration": f(a.get("duration"))}
    if video:
        v = video[0]
        info["video"] = {"start_time": f(v.get("start_time")), "duration": f(v.get("duration")),
                         "width": v.get("width"), "height": v.get("height")}
    return info


# ---------------------------------------------------------------------------- the ffmpeg pass
@dataclass
class Pass:
    log: FilterLog
    wall_s: float
    returncode: int


LOGGED_FILTERS = ("showinfo", "metadata", "blackdetect", "freezedetect", "silencedetect")


def split_chain(chain: str) -> list[str]:
    """Split a filter chain on its top-level commas (not inside '...' quotes or after a backslash)."""
    parts: list[str] = []
    cur: list[str] = []
    quoted = False
    i = 0
    while i < len(chain):
        c = chain[i]
        if c == "\\" and i + 1 < len(chain):
            cur.append(chain[i:i + 2])
            i += 2
            continue
        if c == "'":
            quoted = not quoted
        if c == "," and not quoted:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    parts.append("".join(cur))
    return parts


def tag_chain(chain: str, tag: str, instances: dict[str, str]) -> str:
    """Give every filter of `chain` the instance name `<filter>@<tag>`; record the logging ones in
    `instances` (kind -> instance name). A filter kind may appear once per pass."""
    out = []
    for part in split_chain(chain):
        name, eq, rest = part.partition("=")
        name = name.strip()
        inst = f"{name}@{tag}"
        if name in LOGGED_FILTERS:
            if name in instances:  # pragma: no cover - programming error
                raise ValueError(f"filter {name} used twice in one pass")
            instances[name] = inst
        out.append(inst + eq + rest)
    return ",".join(out)


def run_pass(settings: Settings, real: str, ctx: CallContext, video_chain: str | None,
             audio_chain: str | None) -> Pass:
    ffmpeg = find_tool("ffmpeg", settings.ffmpeg)
    tag = "tig" + secrets.token_hex(8)
    instances: dict[str, str] = {}
    video_chain = tag_chain(video_chain, tag, instances) if video_chain else None
    audio_chain = tag_chain(audio_chain, tag, instances) if audio_chain else None
    cmd = [ffmpeg, "-hide_banner", "-nostdin", "-nostats", "-loglevel", "info", "-copyts",
           "-i", ffmpeg_input_arg(real), "-map_metadata", "-1", "-map_chapters", "-1"]
    if video_chain and audio_chain:
        cmd += ["-filter_complex", f"[0:V:0]{video_chain}[v];[0:a:0]{audio_chain}[a]",
                "-map", "[v]", "-map", "[a]", "-fps_mode", "passthrough"]
    elif video_chain:
        cmd += ["-map", "0:V:0", "-vf", video_chain, "-fps_mode", "passthrough", "-an", "-sn", "-dn"]
    elif audio_chain:
        cmd += ["-map", "0:a:0", "-af", audio_chain, "-vn", "-sn", "-dn"]
    else:  # pragma: no cover - programming error
        raise ValueError("no filter chain")
    cmd += ["-f", "null", "-"]
    log = FilterLog(instances)
    r = procs.run(cmd, timeout=settings.timeout, on_stderr_line=log.feed, cancel_event=ctx.cancel)
    log.finish()
    if r.cancelled:
        raise Cancelled()
    if r.timed_out:
        raise ToolError("RESOURCE_LIMIT", f"ffmpeg did not finish within {settings.timeout} s",
                        {"timeout_s": settings.timeout})
    if r.returncode != 0:
        tail = r.stderr_tail[-8:]
        low = "\n".join(tail).lower()
        if log.no_stream:
            raise ToolError("INPUT_NO_STREAM", "the input has no stream of the needed kind", {"ffmpeg_stderr": tail})
        if "no such file" in low:
            raise ToolError("INPUT_NOT_FOUND", "ffmpeg cannot find the input", {"ffmpeg_stderr": tail})
        if "permission denied" in low:
            raise ToolError("INPUT_UNREADABLE", "ffmpeg cannot read the input", {"ffmpeg_stderr": tail})
        raise ToolError("INPUT_UNSUPPORTED", "ffmpeg cannot decode the input", {"ffmpeg_stderr": tail})
    return Pass(log=log, wall_s=r.wall_s, returncode=r.returncode)


# ---------------------------------------------------------------------------- frame timeline
class Timeline:
    """Kept frame times (exact PTS x time base) with nearest-frame snapping."""

    def __init__(self, log: FilterLog) -> None:
        if log.time_base is None and len(log.pts):
            raise ToolError("INTERNAL", "showinfo reported frames but no time base")
        self.tb = log.time_base
        self.t = [log.t_of(p) for p in log.pts] if len(log.pts) else []
        self.pts = list(log.pts)
        self.dur = [(log.t_of(d) if d >= 0 else None) for d in log.durations] if len(log.pts) else []
        self.max_snap_error = 0.0

    def __len__(self) -> int:
        return len(self.t)

    def interval_at(self, i: int) -> float:
        if len(self.t) < 2:
            return self.dur[0] if self.dur and self.dur[0] else 0.0
        if i <= 0:
            return self.t[1] - self.t[0]
        return self.t[i] - self.t[i - 1]

    def nearest(self, x: float) -> int:
        i = bisect.bisect_left(self.t, x)
        if i <= 0:
            return 0
        if i >= len(self.t):
            return len(self.t) - 1
        return i if (self.t[i] - x) < (x - self.t[i - 1]) else i - 1

    def end_of_stream(self) -> float | None:
        if not self.t:
            return None
        last_d = self.dur[-1] if self.dur and self.dur[-1] else self.interval_at(len(self.t) - 1)
        return self.t[-1] + (last_d or 0.0)

    def resolution(self, i0: int, i1: int) -> float:
        lo = max(i0, 1)
        gaps = [self.t[k] - self.t[k - 1] for k in range(lo, i1 + 1)]
        if i0 == 0 and len(self.t) > 1:
            gaps.append(self.t[1] - self.t[0])
        tbs = float(self.tb) if self.tb else 0.0
        return max(gaps + [tbs]) if gaps else tbs

    def segment(self, start: float | None, end_excl: float | None, duration: float | None) -> dict:
        n = len(self.t)
        i0 = 0 if start is None else self.nearest(start)
        if start is not None:
            self.max_snap_error = max(self.max_snap_error, abs(self.t[i0] - start))
        open_ended = False
        if end_excl is None:
            i1, e_excl, open_ended = n - 1, self.end_of_stream(), True
            duration = None  # ffmpeg's duration (if any) stops at the last frame's start
        else:
            j = self.nearest(end_excl)
            half = 0.5 * self.interval_at(j)
            if end_excl > self.t[-1] + half:  # ends after the last frame
                i1, e_excl, open_ended = n - 1, end_excl, True
            else:
                self.max_snap_error = max(self.max_snap_error, abs(self.t[j] - end_excl))
                i1, e_excl = max(j - 1, i0), self.t[j]
        seg = {
            "start": self.t[i0],
            "end": self.t[i1],
            "end_exclusive": e_excl,
            "duration": duration if duration is not None else (e_excl - self.t[i0] if e_excl is not None else None),
            "start_index": i0,
            "end_index": i1,
            "frames": i1 - i0 + 1,
            "open_ended": open_ended,
            "t_resolution": self.resolution(i0, i1),
        }
        return seg


def _video_common(tl: Timeline, log: FilterLog) -> dict:
    return {
        "frames": len(tl),
        "first_t": tl.t[0] if tl.t else None,
        "last_t": tl.t[-1] if tl.t else None,
        "time_base": f"{tl.tb.numerator}/{tl.tb.denominator}" if tl.tb else None,
        "discontinuities": len(log.discontinuities),
        "nopts_frames": log.nopts_frames,
        "frame_sizes": log.sizes,
        "max_snap_error": tl.max_snap_error,
    }


def _parse_report(log: FilterLog) -> dict:
    return {"parsed_lines": log.parsed_lines, "unparsed_relevant_lines": log.unparsed,
            "unparsed_relevant_count": log.unparsed_count,
            "ffmpeg_error_lines": log.error_lines, "ffmpeg_error_examples": log.error_examples}


PARTIAL_CODES = ("UNPARSED_LINES", "DISCONTINUITIES", "DECODE_ERRORS", "NO_PTS", "RESOLUTION_CHANGED",
                 "NO_CONTAINER_TIMESTAMPS", "NO_FRAMES")


def _warnings(log: FilterLog, video: bool, info: dict | None = None) -> list[dict]:
    w: list[dict] = []
    if log.unparsed_count:
        w.append({"code": "UNPARSED_LINES", "message": "relevant ffmpeg log lines could not be parsed",
                  "count": log.unparsed_count})
    if video and log.discontinuities:
        w.append({"code": "DISCONTINUITIES", "message": "non-increasing PTS; those frames were excluded",
                  "count": len(log.discontinuities)})
    if video and log.nopts_frames:
        w.append({"code": "NO_PTS", "message": "frames without a timestamp were excluded", "count": log.nopts_frames})
    if video and len(log.sizes) > 1:
        w.append({"code": "RESOLUTION_CHANGED", "message": f"the decoded frame size changes: {log.sizes}",
                  "count": len(log.sizes) - 1})
    if video and not len(log.pts):
        w.append({"code": "NO_FRAMES", "message": "no timed video frame was decoded", "count": 1})
    if video and info is not None and (info.get("video") or {}).get("start_time") is None:
        w.append({"code": "NO_CONTAINER_TIMESTAMPS",
                  "message": "the container gives the video stream no start time (raw stream?); times are ffmpeg's guesses",
                  "count": 1})
    if log.error_lines:
        w.append({"code": "DECODE_ERRORS", "message": "ffmpeg reported errors while decoding",
                  "count": log.error_lines})
    return w


def _status(found: int, warnings: list[dict]) -> str:
    if any(x["code"] in PARTIAL_CODES for x in warnings):
        return "partial"
    return "ok" if found else "empty"


# ---------------------------------------------------------------------------- chains
def black_chain(p: dict) -> str:
    # the metadata printer marks frames where a black segment really ended; a segment whose end is
    # not marked ran to the end of the stream (ffmpeg then reports the last frame's PTS as the end)
    return (f"blackdetect=d={float(p['min_duration'])!r}:pic_th={float(p['picture_black_ratio'])!r}"
            f":pix_th={float(p['pixel_black_threshold'])!r},metadata=mode=print:key=lavfi.black_end")


def freeze_chain(p: dict) -> str:
    return f"freezedetect=n={float(p['noise_db'])!r}dB:d={float(p['min_duration'])!r}"


def silence_chain(p: dict) -> str:
    return f"silencedetect=n={float(p['noise_db'])!r}dB:d={float(p['min_duration'])!r}"


def black_segments(tl: Timeline, log: FilterLog) -> list[dict]:
    if not len(tl):
        return []
    confirmed = set(log.black_end_pts)
    out = []
    for b in log.black_raw:
        j = tl.nearest(b["end"])
        real_end = tl.pts[j] in confirmed and abs(tl.t[j] - b["end"]) <= 0.5 * tl.interval_at(j) + 1e-9
        if real_end:
            out.append(tl.segment(b["start"], b["end"], b["duration"]))
        else:  # no frame was marked as the end: the black ran to the end of the stream
            out.append(tl.segment(b["start"], None, None))
    return out


def freeze_segments(tl: Timeline, log: FilterLog) -> list[dict]:
    return [tl.segment(f["start"], f["end"], f["duration"]) for f in log.freeze_raw] if len(tl) else []


def silence_segments(log: FilterLog, info: dict) -> list[dict]:
    a = info.get("audio") or {}
    sr = a.get("sample_rate")
    a_start = a.get("start_time") or 0.0
    a_dur = a.get("duration") if a.get("duration") is not None else info.get("format_duration")
    stream_end = (a_start + a_dur) if a_dur is not None else None
    out = []
    for s in log.silence_raw:
        start = s["start"] if s["start"] is not None else a_start
        end_excl = s["end"]
        open_ended = end_excl is None
        if open_ended:
            end_excl = stream_end
        out.append({
            "start": start,
            "end": (end_excl - 1.0 / sr) if (end_excl is not None and sr) else end_excl,
            "end_exclusive": end_excl,
            "duration": s["duration"] if s["duration"] is not None else (
                end_excl - start if end_excl is not None else None),
            "open_ended": open_ended,
            "t_resolution": (1.0 / sr) if sr else None,
        })
    return out


# ---------------------------------------------------------------------------- tools
def _prepare(settings: Settings, sandbox, args: dict, ctx: CallContext, need: str):
    vi = sandbox.open_input(args.get("path"))
    try:
        find_tool("ffmpeg", settings.ffmpeg)
        info = ffprobe_streams(settings, vi.path, ctx)
        if need == "video" and not info["has_video"]:
            raise ToolError("INPUT_NO_STREAM", "the input has no video stream", {"path": args.get("path")})
        if need == "audio" and not info["has_audio"]:
            raise ToolError("INPUT_NO_STREAM", "the input has no audio stream", {"path": args.get("path")})
        inp = input_info(vi, ctx.cancel)
    except BaseException:
        vi.close()
        raise
    return vi, info, inp


def tool_scenes(settings: Settings, sandbox, args: dict, ctx: CallContext) -> dict:
    vi, info, inp = _prepare(settings, sandbox, args, ctx, "video")
    with vi:
        thr = float(args["threshold"])
        chain = f"showinfo=checksum=0,select='gt(scene,{thr!r})',metadata=mode=print:key=lavfi.scene_score"
        log = run_pass(settings, vi.path, ctx, chain, None).log
        vi.verify()
    tl = Timeline(log)
    scenes = []
    for s in log.scene_raw:
        t = log.t_of(s["pts"])
        i = bisect.bisect_left(tl.pts, s["pts"])
        exact = i < len(tl.pts) and tl.pts[i] == s["pts"]
        scenes.append({"t": t, "pts": s["pts"], "score": s["score"],
                       "index": i if exact else None,
                       "t_resolution": tl.resolution(i, i) if exact else None})
    w = _warnings(log, True, info)
    result = {**_video_common(tl, log), "scenes": scenes, "threshold": thr,
              "filter": chain, **_parse_report(log)}
    return envelope("scenes", _status(len(scenes), w), inp, {"threshold": thr}, w, result)


def tool_black(settings: Settings, sandbox, args: dict, ctx: CallContext) -> dict:
    vi, info, inp = _prepare(settings, sandbox, args, ctx, "video")
    with vi:
        chain = "showinfo=checksum=0," + black_chain(args)
        log = run_pass(settings, vi.path, ctx, chain, None).log
        vi.verify()
    tl = Timeline(log)
    segs = black_segments(tl, log)
    w = _warnings(log, True, info)
    params = {k: args[k] for k in ("min_duration", "picture_black_ratio", "pixel_black_threshold")}
    result = {**_video_common(tl, log), "segments": segs, "filter": chain, **_parse_report(log)}
    return envelope("black_frames", _status(len(segs), w), inp, params, w, result)


def tool_frozen(settings: Settings, sandbox, args: dict, ctx: CallContext) -> dict:
    vi, info, inp = _prepare(settings, sandbox, args, ctx, "video")
    with vi:
        chain = "showinfo=checksum=0," + freeze_chain(args)
        log = run_pass(settings, vi.path, ctx, chain, None).log
        vi.verify()
    tl = Timeline(log)
    segs = freeze_segments(tl, log)
    w = _warnings(log, True, info)
    params = {k: args[k] for k in ("min_duration", "noise_db")}
    result = {**_video_common(tl, log), "segments": segs, "filter": chain, **_parse_report(log)}
    return envelope("frozen_frames", _status(len(segs), w), inp, params, w, result)


def tool_silences(settings: Settings, sandbox, args: dict, ctx: CallContext) -> dict:
    vi, info, inp = _prepare(settings, sandbox, args, ctx, "audio")
    with vi:
        chain = silence_chain(args)
        log = run_pass(settings, vi.path, ctx, None, chain).log
        vi.verify()
    segs = silence_segments(log, info)
    w = _warnings(log, False)
    params = {k: args[k] for k in ("min_duration", "noise_db")}
    a = info.get("audio") or {}
    result = {"segments": segs, "sample_rate": a.get("sample_rate"), "audio_start_time": a.get("start_time"),
              "audio_duration": a.get("duration"), "filter": chain, **_parse_report(log)}
    return envelope("silences", _status(len(segs), w), inp, params, w, result)
