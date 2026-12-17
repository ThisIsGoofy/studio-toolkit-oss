"""Measure `qc` (wall time, peak memory) on generated 1080p60 clips with audio, through the MCP server.

Run from python/video-mcp with TIG_FFMPEG / TIG_FFPROBE set:
    <python> tests/perf/measure_qc.py [seconds ...]      (default: 10 60)
Writes measure_qc.json (and the clips) to VIDEO_MCP_PERF_DIR, else tests/_generated/perf (git-ignored),
and prints a Markdown table.

Peak memory uses media-core's frozen harness `tests/common/measure.py::run_measured` (Windows: a Job
Object around the driver; the largest PeakWorkingSetSize of any process in the tree, ffmpeg included).
The server's own peak is read separately by the driver.
"""
from __future__ import annotations

import json
import os
import platform
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
TESTS = HERE.parent
PKG = TESTS.parent
sys.path.insert(0, str(TESTS))

import importlib.util  # noqa: E402

import gen  # noqa: E402
from conftest import child_env, ffmpeg_path  # noqa: E402

# load the frozen harness by file path (its package name `common` would clash with test helpers)
_spec = importlib.util.spec_from_file_location(
    "mc_measure", PKG.parent / "media-core" / "tests" / "common" / "measure.py")
_measure = importlib.util.module_from_spec(_spec)
sys.modules["mc_measure"] = _measure
_spec.loader.exec_module(_measure)
run_measured = _measure.run_measured


def main(argv: list[str]) -> int:
    secs = [int(a) for a in argv] or [10, 60]
    ff = ffmpeg_path()
    if not ff:
        print("ffmpeg not found", file=sys.stderr)
        return 4
    out_dir = Path(os.environ.get("VIDEO_MCP_PERF_DIR") or TESTS / "_generated" / "perf")
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for s in secs:
        clip = out_dir / f"long_{s}s_1080p60.mp4"
        if not clip.exists():
            gen.long_clip(ff, clip, s)
        m = run_measured([sys.executable, str(HERE / "qc_driver.py"), str(out_dir), clip.name],
                         env=child_env(), timeout=3600)
        if m.returncode != 0:
            print(m.stderr[-3000:], file=sys.stderr)
            return 1
        d = json.loads(m.stdout.strip().splitlines()[-1])
        rows.append({"seconds": s, "clip_bytes": clip.stat().st_size, "driver_wall_s": m.wall_s,
                     "tree_peak_bytes": m.peak_rss_bytes, **d})
    info = {"platform": platform.platform(), "machine": platform.machine(), "cpus": os.cpu_count(),
            "python": platform.python_version(), "rows": rows}
    (out_dir / "measure_qc.json").write_text(json.dumps(info, indent=2))
    print(f"platform: {info['platform']} ({info['machine']}, {info['cpus']} CPUs), Python {info['python']}")
    print("| Clip | Size (MB) | qc wall (s) | Tree peak incl. ffmpeg (MB) | Server peak (MB) | Verdict |")
    print("|---|---|---|---|---|---|")
    for r in rows:
        tp = r["tree_peak_bytes"] / 2**20 if r["tree_peak_bytes"] else float("nan")
        sp = r["server_peak_ws_bytes"] / 2**20 if r["server_peak_ws_bytes"] else float("nan")
        print(f"| {r['seconds']} s 1080p60 + AAC | {r['clip_bytes'] / 2**20:.1f} | {r['qc_wall_s']:.2f} | {tp:.1f} | {sp:.1f} | {r["verdict"]} ({", ".join(f"{n}={s}" for n, s, _ in r["checks"])}) |")
    print(json.dumps(rows, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
