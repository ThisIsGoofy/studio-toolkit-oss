"""Tool definitions (name, description, JSON Schema) and handlers (spec §3)."""
from __future__ import annotations

import base64
import json
import math
import os
import shutil
from dataclasses import dataclass
from typing import Any, Callable

from . import filters, qc
from .common import CallContext, Cancelled, Settings
from .describe import Describer
from .errors import ToolError
from .mediacore import MediaCoreError, run_media_core
from .schema import apply_defaults, check_schema, validate

PNG_SIG = b"\x89PNG\r\n\x1a\n"

PATH = {"type": "string", "minLength": 1, "maxLength": 4096,
        "description": "Media file inside an allowed root. Relative paths start at the first root."}
NUM = {"type": "number"}
INCLUDE_IMAGES = {"type": "boolean", "default": False,
                  "description": "Also return the PNGs as image content (capped in count and size per image)."}


def _obj(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or [], "additionalProperties": False}


@dataclass
class Tool:
    name: str
    title: str
    description: str
    schema: dict
    handler: Callable[[Settings, Any, dict, CallContext], Any]
    read_only: bool = True

    def listing(self) -> dict:
        return {"name": self.name, "title": self.title, "description": self.description,
                "inputSchema": self.schema,
                "annotations": {"readOnlyHint": self.read_only, "destructiveHint": False,
                                "idempotentHint": self.read_only, "openWorldHint": False}}


# ------------------------------------------------------------------------- delegated tools
def _f(x: Any) -> str:
    return repr(float(x))


def _delegate(command: str, build: Callable[[str, dict, Any], list[str]], out_dir_tool: str | None = None):
    def handler(settings: Settings, sandbox, args: dict, ctx: CallContext) -> Any:
        if out_dir_tool == "frames" and (args.get("times") is None) == (args.get("every") is None):
            raise ToolError("ARGUMENT_INVALID", "give exactly one of times or every")
        with sandbox.open_input(args.get("path")) as vi:
            if out_dir_tool:
                precheck_outputs(out_dir_tool, vi.path, args, settings, ctx)
            out_dir = sandbox.new_out_dir(out_dir_tool) if out_dir_tool else None
            done = False
            try:
                argv = build(vi.path, args, out_dir)
                try:
                    _, env = run_media_core(settings, command, argv, ctx)
                except MediaCoreError as e:
                    vi.verify()
                    return ToolFailure(e.obj)
                vi.verify()
                theirs = (env.get("input") or {}).get("sha256")
                if theirs and theirs != vi.sha256(ctx.cancel):
                    raise ToolError("INPUT_CHANGED", "media-core measured different bytes than the verified input; "
                                                     "no result is reported", {"path": args.get("path")})
                done = True
            finally:
                if out_dir and not done:
                    # error, cancellation, timeout or a changed input: no partial outputs are left behind
                    shutil.rmtree(out_dir, ignore_errors=True)
        if out_dir_tool and args.get("include_images"):
            return WithImages(env, out_dir, _image_files(env, out_dir_tool))
        return env
    return handler


def _video_geometry(real: str, settings: Settings, ctx: CallContext) -> tuple[int, int, float | None]:
    from .filters import ffprobe_streams
    info = ffprobe_streams(settings, real, ctx)
    v = info.get("video")
    if not v:
        raise ToolError("INPUT_NO_STREAM", "the input has no video stream")
    w, h = v.get("width") or 0, v.get("height") or 0
    if not (isinstance(w, int) and isinstance(h, int) and w > 0 and h > 0):
        raise ToolError("INPUT_UNSUPPORTED", "the video stream has no frame size")
    dur = v.get("duration") if v.get("duration") is not None else info.get("format_duration")
    return w, h, dur


def precheck_outputs(kind: str, real: str, a: dict, settings: Settings, ctx: CallContext) -> None:
    """Refuse requests whose outputs would exceed the caps, before anything is written."""
    lim = settings.extra
    max_count = int(lim.get("max_output_frames", 1000))
    max_px = int(lim.get("max_output_pixels", 500_000_000))
    w, h, dur = _video_geometry(real, settings, ctx)
    if kind == "frames":
        # The duration below comes from the container and can lie: media-core also gets a hard cap on the
        # number of answers (--max-outputs), enforced while it selects frames (RESOURCE_LIMIT past it).
        a["_max_outputs"] = max_count
        width = a.get("width") or w
        height = max(1, round(h * width / w))
        if a.get("times") is not None:
            count = len(a["times"])
        else:
            if dur is None:
                raise ToolError("ARGUMENT_INVALID", "the duration is unknown, so `every` cannot be bounded; give times")
            q = dur / float(a["every"])
            if not math.isfinite(q) or q > max_count:
                raise ToolError("ARGUMENT_INVALID", f"every={a['every']} would write more than {max_count} frames "
                                                    f"(the limit per call)", {"limit": max_count})
            count = int(q) + 1
        if count > max_count:
            raise ToolError("ARGUMENT_INVALID", f"{count} frames requested; the limit per call is {max_count}")
        if count * width * height > max_px:
            raise ToolError("ARGUMENT_INVALID", f"{count} frames of {width}x{height} exceed the output cap of "
                                                f"{max_px} pixels per call", {"limit_pixels": max_px})
        return
    # sheet
    cols, rows = int(a.get("cols") or 4), int(a.get("rows") or 4)
    cw = int(a.get("width") or 320)
    ch = max(1, round(h * cw / w))
    canvas = (cols * (cw + 8) + 8) * (rows * (ch + 32) + 8)  # upper estimate of one sheet incl. margins and labels
    max_sheet_px = int(lim.get("max_sheet_pixels", 40_000_000))
    if canvas > max_sheet_px:
        raise ToolError("ARGUMENT_INVALID", f"one {cols}x{rows} sheet of {cw}x{ch} cells is about {canvas} pixels; "
                                            f"the limit is {max_sheet_px}", {"limit_pixels": max_sheet_px})
    max_sheets_cap = int(lim.get("max_sheets", 20))
    if a.get("max_sheets") is None:
        a["max_sheets"] = max_sheets_cap
    elif int(a["max_sheets"]) > max_sheets_cap:
        raise ToolError("ARGUMENT_INVALID", f"max_sheets is capped at {max_sheets_cap} by the server")
    if int(a["max_sheets"]) * canvas > max_px:
        raise ToolError("ARGUMENT_INVALID", f"max_sheets x sheet size exceeds the output cap of {max_px} pixels; "
                                            f"lower max_sheets, width, cols or rows", {"limit_pixels": max_px})


def _image_files(env: dict, kind: str) -> list[str]:
    r = env.get("result") or {}
    if kind == "frames":
        return [f["file"] for f in r.get("frames", []) if isinstance(f, dict) and f.get("file")]
    return [s["file"] for s in r.get("sheets", []) if isinstance(s, dict) and s.get("file")]


def b_probe(real, a, _):
    return [real]


def b_scan(real, a, _):
    return [real] + (["--max-frames", str(a["max_frames"])] if a.get("max_frames") is not None else [])


def b_motion(real, a, _):
    argv = [real, "--region", ",".join(_f(v) for v in a["region"])]
    for k, flag, conv in (("threshold", "--threshold", _f), ("gap", "--gap", _f), ("grid", "--grid", str),
                          ("min_frames", "--min-frames", str), ("max_frames", "--max-frames", str)):
        if a.get(k) is not None:
            argv += [flag, conv(a[k])]
    return argv


def b_frames(real, a, out_dir):
    has_t, has_e = a.get("times") is not None, a.get("every") is not None
    if has_t == has_e:
        raise ToolError("ARGUMENT_INVALID", "give exactly one of times or every")
    argv = [real, "--out", out_dir]
    argv += ["--times", ",".join(_f(t) for t in a["times"])] if has_t else ["--every", _f(a["every"])]
    if a.get("width") is not None:
        argv += ["--width", str(a["width"])]
    if a.get("_max_outputs") is not None:
        argv += ["--max-outputs", str(int(a["_max_outputs"]))]
    return argv


def b_sheet(real, a, out_dir):
    argv = [real, "--out", out_dir]
    for k, flag, conv in (("cols", "--cols", str), ("rows", "--rows", str), ("start", "--start", _f),
                          ("end", "--end", _f), ("every", "--every", _f), ("width", "--width", str),
                          ("max_sheets", "--max-sheets", str)):
        if a.get(k) is not None:
            argv += [flag, conv(a[k])]
    return argv


def b_loud(real, a, _):
    return [real] + (["--max-seconds", _f(a["max_seconds"])] if a.get("max_seconds") is not None else [])


def b_tp(real, a, _):
    argv = b_loud(real, a, _)
    if a.get("oversample") is not None:
        argv += ["--oversample", str(a["oversample"])]
    return argv


def visual_times_from(a: dict) -> list[float]:
    """`visual_times`, or the `start` of each event in a previous motion_events result (the whole
    envelope, its `result`, or the events list)."""
    vt, ve = a.get("visual_times"), a.get("visual_events")
    if (vt is None) == (ve is None):
        raise ToolError("ARGUMENT_INVALID", "give exactly one of visual_times or visual_events")
    if vt is not None:
        return [float(t) for t in vt]
    events = ve
    if isinstance(events, dict):
        events = events.get("result", events)
        events = events.get("events") if isinstance(events, dict) else None
    if not isinstance(events, list):
        raise ToolError("ARGUMENT_INVALID", "visual_events must be a motion_events result or its events list")
    out = []
    for i, e in enumerate(events):
        s = e.get("start") if isinstance(e, dict) else None
        if isinstance(s, bool) or not isinstance(s, (int, float)) or s != s or s in (float("inf"), float("-inf")):
            raise ToolError("ARGUMENT_INVALID", f"visual_events[{i}].start is not a finite number")
        out.append(float(s))
    if not out:
        raise ToolError("ARGUMENT_INVALID", "visual_events has no events")
    if len(out) > 10000:
        raise ToolError("ARGUMENT_INVALID", "more than 10000 visual events")
    return out


def b_av(real, a, _):
    argv = [real, "--visual-times", ",".join(repr(t) for t in visual_times_from(a))]
    for k, flag in (("window", "--window"), ("rel_db", "--rel-db"), ("floor_db", "--floor-db"),
                    ("max_seconds", "--max-seconds")):
        if a.get(k) is not None:
            argv += [flag, _f(a[k])]
    return argv


# ------------------------------------------------------------------------- results
@dataclass
class ToolFailure:
    obj: dict


@dataclass
class WithImages:
    env: dict
    out_dir: str
    files: list[str]


def render(result: Any, command: str, settings: Settings) -> dict:
    """Turn a handler's return value into an MCP CallToolResult."""
    if isinstance(result, ToolFailure):
        return {"content": [{"type": "text", "text": json.dumps(result.obj, ensure_ascii=False)}], "isError": True}
    if isinstance(result, WithImages):
        content: list[dict] = [{"type": "text", "text": json.dumps(result.env, ensure_ascii=False)}]
        included, skipped, images = [], [], []
        for name in result.files:
            if os.path.basename(name) != name or name in (".", ".."):
                skipped.append({"file": name, "reason": "unexpected file name"})
                continue
            p = os.path.join(result.out_dir, name)
            try:
                size = os.path.getsize(p)
            except OSError:
                skipped.append({"file": name, "reason": "missing"})
                continue
            if len(images) >= settings.max_images:
                skipped.append({"file": name, "bytes": size, "reason": f"more than {settings.max_images} images per call"})
                continue
            if size > settings.max_image_bytes:
                skipped.append({"file": name, "bytes": size, "reason": f"larger than {settings.max_image_bytes} bytes"})
                continue
            with open(p, "rb") as f:
                data = f.read(settings.max_image_bytes + 1)
            if not data.startswith(PNG_SIG):
                skipped.append({"file": name, "bytes": size, "reason": "not a PNG"})
                continue
            images.append({"type": "image", "data": base64.b64encode(data).decode("ascii"), "mimeType": "image/png"})
            included.append({"file": name, "bytes": size})
        note = {"schema": "tig.video-mcp-images/v0", "out_dir": result.out_dir, "included": included,
                "skipped": skipped, "limits": {"max_images": settings.max_images,
                                               "max_image_bytes": settings.max_image_bytes}}
        content.append({"type": "text", "text": json.dumps(note, ensure_ascii=False)})
        content.extend(images)
        return {"content": content, "isError": False}
    return {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}], "isError": False}


# ------------------------------------------------------------------------- registry
def build_tools(describer: Describer) -> dict[str, Tool]:
    region = {"type": "array", "minItems": 4, "maxItems": 4, "items": {"type": "number", "minimum": 0, "maximum": 1},
              "description": "[x0, y0, x1, y1] fractions of the decoded frame, x0 < x1, y0 < y1"}
    times = {"type": "array", "minItems": 1, "maxItems": 1000, "items": {"type": "number"},
             "description": "times in seconds (container time)"}
    every = {"type": "number", "minimum": 0.001, "maximum": 86400,
             "description": "one frame every SECONDS from the first frame (>= 0.001)"}
    max_frames = {"type": "integer", "minimum": 1, "description": "stop with RESOURCE_LIMIT after N frames"}
    max_seconds = {"type": "number", "exclusiveMinimum": 0, "description": "stop with RESOURCE_LIMIT after this much audio"}
    noise_db = {"type": "number", "minimum": -120, "maximum": 0, "default": -60.0, "description": "noise floor in dB"}

    tools = [
        Tool("probe", "Probe", "Container and streams: format, codecs, time bases, frame rates, sizes, rotation, has_audio/has_video (media-core probe).",
             _obj({"path": PATH}, ["path"]), _delegate("probe", b_probe)),
        Tool("scan", "Integrity scan", "Decode every video frame: frame count, intervals, VFR, discontinuities, decode errors, truncation (media-core scan).",
             _obj({"path": PATH, "max_frames": max_frames}, ["path"]), _delegate("scan", b_scan)),
        Tool("motion_events", "Motion events", "Intervals during which a screen region changes, with PTS-exact start/end (media-core motion-events).",
             _obj({"path": PATH, "region": region,
                   "threshold": {"type": "number", "minimum": 0, "description": "activity threshold on 0-255 luma (default 8)"},
                   "gap": {"type": "number", "minimum": 0, "description": "merge activity separated by < G s (default 0.25)"},
                   "grid": {"type": "integer", "minimum": 1, "maximum": 16, "description": "N x N cells (default 4)"},
                   "min_frames": {"type": "integer", "minimum": 1}, "max_frames": max_frames}, ["path", "region"]),
             _delegate("motion-events", b_motion)),
        Tool("frames", "Frames", "PNG frames displayed at given times (last frame with t <= requested), written under the server's output directory (media-core frames).",
             _obj({"path": PATH, "times": times, "every": every,
                   "width": {"type": "integer", "minimum": 16, "maximum": 7680}, "include_images": INCLUDE_IMAGES}, ["path"]),
             _delegate("frames", b_frames, "frames"), read_only=False),
        Tool("sheet", "Contact sheet", "Contact-sheet PNGs with a timestamp drawn in every cell, plus sheet.json (media-core sheet).",
             _obj({"path": PATH, "cols": {"type": "integer", "minimum": 1, "maximum": 32},
                   "rows": {"type": "integer", "minimum": 1, "maximum": 32}, "start": NUM, "end": NUM, "every": every,
                   "width": {"type": "integer", "minimum": 16, "maximum": 3840},
                   "max_sheets": {"type": "integer", "minimum": 1, "maximum": 1000}, "include_images": INCLUDE_IMAGES}, ["path"]),
             _delegate("sheet", b_sheet, "sheet"), read_only=False),
        Tool("scenes", "Scene cuts", "Scene cuts from ffmpeg's scene score (select + showinfo). Times are exact frame PTS x time base. Returns result.scenes [{t, score}].",
             _obj({"path": PATH, "threshold": {"type": "number", "exclusiveMinimum": 0, "maximum": 1, "default": 0.3,
                                               "description": "scene score threshold 0-1"}}, ["path"]),
             filters.tool_scenes),
        Tool("black_frames", "Black segments", "Black segments from ffmpeg blackdetect, snapped to exact frame PTS. Returns result.segments [{start, end, duration}].",
             _obj({"path": PATH, "min_duration": {"type": "number", "exclusiveMinimum": 0, "default": 0.1},
                   "picture_black_ratio": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.98},
                   "pixel_black_threshold": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.10}}, ["path"]),
             filters.tool_black),
        Tool("frozen_frames", "Frozen segments", "Frozen-picture segments from ffmpeg freezedetect, snapped to exact frame PTS. Returns result.segments [{start, end, duration}].",
             _obj({"path": PATH, "min_duration": {"type": "number", "exclusiveMinimum": 0, "default": 0.5},
                   "noise_db": noise_db}, ["path"]),
             filters.tool_frozen),
        Tool("silences", "Silences", "Silent segments from ffmpeg silencedetect (sample times). Returns result.segments [{start, end, duration}].",
             _obj({"path": PATH, "min_duration": {"type": "number", "exclusiveMinimum": 0, "default": 0.5},
                   "noise_db": noise_db}, ["path"]),
             filters.tool_silences),
        Tool("loudness", "Loudness", "BS.1770-4 integrated loudness, momentary/short-term maximum, LRA (media-core loudness).",
             _obj({"path": PATH, "max_seconds": max_seconds}, ["path"]), _delegate("loudness", b_loud)),
        Tool("true_peak", "True peak", "BS.1770-4 true peak and sample peak (media-core true-peak).",
             _obj({"path": PATH, "max_seconds": max_seconds, "oversample": {"type": "integer", "enum": [1, 2, 4, 8]}}, ["path"]),
             _delegate("true-peak", b_tp)),
        Tool("av_offset", "A/V offset", "Audio onset near each visual time; offset = t_audio - t_video (positive = audio late). visual_events may be a motion_events result (media-core av-offset).",
             _obj({"path": PATH, "visual_times": {"type": "array", "minItems": 1, "maxItems": 10000, "items": {"type": "number"}},
                   "visual_events": {"type": ["object", "array"], "description": "a motion_events result (envelope, result or events list)"},
                   "window": {"type": "number", "exclusiveMinimum": 0, "maximum": 10},
                   "rel_db": NUM, "floor_db": NUM, "max_seconds": max_seconds}, ["path"]),
             _delegate("av-offset", b_av)),
        Tool("qc", "Quality checks", "Integrity, black/frozen/silent segments, loudness and true peak against the given targets. Each check is pass/fail/not_measured with the measured number; no taste checks.",
             _obj({"path": PATH,
                   "target_lufs": {"type": "number", "minimum": -70, "maximum": 0, "default": -14.0},
                   "lufs_tolerance": {"type": "number", "minimum": 0, "maximum": 20, "default": 1.0},
                   "max_true_peak_dbtp": {"type": "number", "minimum": -60, "maximum": 6, "default": -1.0},
                   "max_black_s": {"type": "number", "minimum": 0, "default": 0.0},
                   "max_frozen_s": {"type": "number", "minimum": 0, "default": 1.0},
                   "max_silence_s": {"type": "number", "minimum": 0, "default": 1.0},
                   "black_min_duration": {"type": "number", "exclusiveMinimum": 0, "default": 0.1},
                   "frozen_min_duration": {"type": "number", "exclusiveMinimum": 0, "default": 0.5},
                   "frozen_noise_db": noise_db,
                   "silence_min_duration": {"type": "number", "exclusiveMinimum": 0, "default": 0.5},
                   "silence_noise_db": noise_db}, ["path"]),
             qc.tool_qc),
        Tool("describe_frames", "Describe frames (local model, gated)",
             "Optional local-model description of frames. Disabled unless the server has --model-url and --model-name (loopback only). mode=plan returns plan_hash; mode=run needs an approval_token a human created with `python -m video_mcp approve`.",
             _obj({"path": PATH, "mode": {"type": "string", "enum": ["plan", "run"]},
                   "times": {"type": "array", "minItems": 1, "maxItems": 64, "items": {"type": "number"}},
                   "every": every,
                   "width": {"type": "integer", "minimum": 64, "maximum": 1024, "default": 512},
                   "prompt": {"type": "string", "minLength": 1, "maxLength": 4000,
                              "default": "Describe only what is visible in each frame, in order. Do not guess."},
                   "max_tokens": {"type": "integer", "minimum": 1, "maximum": 4096, "default": 400},
                   "approval_token": {"type": "string", "minLength": 1, "maxLength": 200}}, ["path", "mode"]),
             describer, read_only=False),
    ]
    for t in tools:
        check_schema(t.schema, t.name)
    return {t.name: t for t in tools}


def call_tool(tool: Tool, settings: Settings, sandbox, arguments: dict, ctx: CallContext) -> dict:
    problems = validate(arguments, tool.schema)
    if problems:
        err = ToolError("ARGUMENT_INVALID", "invalid arguments: " + "; ".join(problems[:10]), {"problems": problems[:50]})
        return render(ToolFailure(err.to_obj(tool.name)), tool.name, settings)
    args = apply_defaults(arguments, tool.schema)
    try:
        res = tool.handler(settings, sandbox, args, ctx)
    except Cancelled:
        raise
    except ToolError as e:
        res = ToolFailure(e.to_obj(tool.name))
    return render(res, tool.name, settings)
