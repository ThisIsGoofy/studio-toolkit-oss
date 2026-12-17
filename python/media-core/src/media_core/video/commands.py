"""Video commands for `tig-media` (Stream A): probe, scan, frames, sheet, motion-events.

Follows the registry contract in media_core.cli. numpy and the decoder are imported inside `run`, so `--help`
and argument errors work without numpy or ffmpeg.
"""
from __future__ import annotations

import argparse

from .._contracts import Result, sha256_file


def _input_info(res: Result, args: argparse.Namespace) -> Result:
    res.input_path = args.file
    if args.no_hash:
        import os
        res.input_sha256, res.input_size = None, os.path.getsize(args.file)
    else:
        res.input_sha256, res.input_size = sha256_file(args.file)
    return res


def _fmt(v, nd=4):
    return "-" if v is None else f"{v:.{nd}f}"


def _human_status(run) -> str:
    return "" if run.status == "ok" else f" [{run.status}]"


class _Probe:
    help = "Describe the container and streams (format, codecs, time bases, frame rates, sizes, rotation)."

    def add_arguments(self, p: argparse.ArgumentParser) -> None:
        p.add_argument("file", help="input media file")

    def run(self, args: argparse.Namespace) -> Result:
        from .core import open_input
        _, _, pr = open_input(args.file, args.ffmpeg, args.ffprobe, need_ffmpeg=False)
        lines = [f"format: {pr['format']['name']}  duration: {_fmt(pr['duration'])} s"]
        for s in pr["streams"]:
            extra = f" {s.get('width')}x{s.get('height')} r={s.get('r_frame_rate')} avg={s.get('avg_frame_rate')}" \
                if s["type"] == "video" else ""
            lines.append(f"  #{s['index']} {s['type']} {s['codec']} tb={s['time_base']} start={s['start_time']}{extra}")
        if pr["vfr_suspected"]:
            lines.append("  vfr suspected: " + "; ".join(pr["vfr_reasons"]))
        res = Result("probe", pr, "ok", params={}, human="\n".join(lines))
        return _input_info(res, args)


class _Scan:
    help = "Decode every video frame and report timing integrity (VFR, discontinuities, damage, truncation)."

    def add_arguments(self, p: argparse.ArgumentParser) -> None:
        p.add_argument("file", help="input video file")
        p.add_argument("--max-frames", type=int, default=None, help="stop with exit 6 after N frames")

    def run(self, args: argparse.Namespace) -> Result:
        from .core import run_scan
        run = run_scan(args.file, max_frames=args.max_frames, ffmpeg=args.ffmpeg, ffprobe=args.ffprobe)
        r = run.result
        fi = r["frame_interval"]
        human = (f"frames: {r['frames']}  t: {_fmt(r['first_t'])} .. {_fmt(r['last_t'])} s  "
                 f"interval min/median/max: {_fmt(fi['min'])}/{_fmt(fi['median'])}/{_fmt(fi['max'])} s  "
                 f"vfr: {r['vfr']}  decode errors: {r['decode_errors']}  "
                 f"discontinuities: {r['discontinuity_count']}  truncated: {r['truncated']}{_human_status(run)}")
        res = Result("scan", r, run.status, params={"max_frames": args.max_frames}, warnings=run.warnings,
                     human=human)
        return _input_info(res, args)


class _Frames:
    help = "Write PNGs of the frames displayed at given times (last frame with t <= requested)."

    def add_arguments(self, p: argparse.ArgumentParser) -> None:
        p.add_argument("file", help="input video file")
        g = p.add_mutually_exclusive_group(required=True)
        g.add_argument("--every", type=float, help="one frame every SECONDS, from the first frame")
        g.add_argument("--times", help="comma-separated times in seconds, e.g. 0.5,1.25")
        p.add_argument("--out", required=True, help="output directory (created if missing)")
        p.add_argument("--width", type=int, default=None, help="scale frames to this width")
        p.add_argument("--overwrite", action="store_true", help="replace existing output files")
        p.add_argument("--max-outputs", type=int, default=None,
                       help="hard cap on answered times (whatever the container's duration says); "
                            "more is RESOURCE_LIMIT (exit 6) with the partial result")

    def run(self, args: argparse.Namespace) -> Result:
        from .core import run_frames
        run = run_frames(args.file, args.out, times=args.times, every=args.every, width=args.width,
                         overwrite=args.overwrite, ffmpeg=args.ffmpeg, ffprobe=args.ffprobe,
                         max_outputs=args.max_outputs)
        lines = [f"{'-' if f['t'] is None else _fmt(f['t'])} s (requested {_fmt(f['requested'])}): "
                 f"{f['file'] or 'none'}" for f in run.result["frames"][:50]]
        lines.append(f"{run.result['written']} file(s) in {args.out}{_human_status(run)}")
        res = Result("frames", run.result, run.status, warnings=run.warnings, human="\n".join(lines),
                     params={"every": args.every, "times": args.times, "out": args.out, "width": args.width,
                             "overwrite": args.overwrite})  # --max-outputs is a resource cap, not a parameter
        return _input_info(res, args)


class _Sheet:
    help = "Make contact-sheet PNGs (timestamp drawn in every cell) plus sheet.json."

    def add_arguments(self, p: argparse.ArgumentParser) -> None:
        p.add_argument("file", help="input video file")
        p.add_argument("--out", required=True, help="output directory (created if missing)")
        p.add_argument("--cols", type=int, default=4)
        p.add_argument("--rows", type=int, default=4)
        p.add_argument("--start", type=float, default=None, help="first time (s); default: first frame")
        p.add_argument("--end", type=float, default=None, help="last time (s); default: last frame")
        p.add_argument("--every", type=float, default=None,
                       help="one cell every SECONDS; without it every frame in [start, end] gets a cell")
        p.add_argument("--width", type=int, default=320, help="cell image width in pixels (default 320)")
        p.add_argument("--max-sheets", type=int, default=100, help="stop with exit 6 after this many sheets")
        p.add_argument("--overwrite", action="store_true", help="replace existing output files")

    def run(self, args: argparse.Namespace) -> Result:
        from .core import run_sheet
        run = run_sheet(args.file, args.out, cols=args.cols, rows=args.rows, start=args.start, end=args.end,
                        every=args.every, width=args.width, overwrite=args.overwrite, max_sheets=args.max_sheets,
                        ffmpeg=args.ffmpeg, ffprobe=args.ffprobe)
        r = run.result
        human = f"{len(r['cells'])} cell(s) on {len(r['sheets'])} sheet(s) in {args.out}{_human_status(run)}"
        res = Result("sheet", r, run.status, warnings=run.warnings, human=human,
                     params={k: getattr(args, k) for k in ("out", "cols", "rows", "start", "end", "every", "width",
                                                           "max_sheets", "overwrite")})
        return _input_info(res, args)


class _Motion:
    help = "Find intervals during which a screen region changes (PTS-exact start and end)."

    def add_arguments(self, p: argparse.ArgumentParser) -> None:
        p.add_argument("file", help="input video file")
        p.add_argument("--region", required=True, help="x0,y0,x1,y1 fractions of the decoded frame")
        p.add_argument("--threshold", type=float, default=8.0, help="activity threshold on 0-255 luma (default 8)")
        p.add_argument("--gap", type=float, default=0.25, help="merge activity separated by < G s (default 0.25)")
        p.add_argument("--grid", type=int, default=4, help="N x N cells, score = max cell (1-16, default 4)")
        p.add_argument("--min-frames", type=int, default=1, help="drop events with fewer active frames")
        p.add_argument("--max-frames", type=int, default=None, help="stop with exit 6 after N frames")

    def run(self, args: argparse.Namespace) -> Result:
        from .core import run_motion
        run = run_motion(args.file, args.region, threshold=args.threshold, gap=args.gap, grid=args.grid,
                         min_frames=args.min_frames, max_frames=args.max_frames, ffmpeg=args.ffmpeg,
                         ffprobe=args.ffprobe)
        r = run.result
        lines = [f"{i + 1}: {e['start']:.4f} .. {e['end']:.4f} s  frames {e['frames']}  peak {e['peak_score']:.1f} "
                 f"at {e['peak_t']:.4f} s  (+/- {e['t_resolution'] * 1000:.1f} ms)"
                 for i, e in enumerate(r["events"][:100])]
        lines.append(f"{len(r['events'])} event(s) in {r['frames']} frames, region px {r['region_px']}"
                     f"{_human_status(run)}")
        res = Result("motion-events", r, run.status, warnings=run.warnings, human="\n".join(lines),
                     params={"region": args.region, "threshold": args.threshold, "gap": args.gap,
                             "grid": args.grid, "min_frames": args.min_frames, "max_frames": args.max_frames})
        return _input_info(res, args)


COMMANDS = {
    "probe": _Probe(),
    "scan": _Scan(),
    "frames": _Frames(),
    "sheet": _Sheet(),
    "motion-events": _Motion(),
}
