"""Runtime and peak-memory measurement for the video commands (writes numbers for docs/measurements).

Run from python/media-core:  <venv python> tests/video/measure_video.py
Needs TIG_FFMPEG / TIG_FFPROBE (or ffmpeg/ffprobe on PATH). Fixtures are generated under tests/video/_generated/video (git-ignored, kept between runs).

Two peaks per run:
- tree: tests/common/measure.py run_measured, the largest process in the tree (Python or an ffmpeg child);
- python: the Python process's own peak (Windows PeakWorkingSetSize / POSIX ru_maxrss), printed by a wrapper
  that runs media_core.cli.main in-process, so ffmpeg's memory is excluded.
"""
from __future__ import annotations

import json
import os
import platform
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.normpath(os.path.join(HERE, "..")), HERE]
os.environ.setdefault("TIG_MEDIA_TEST_DIR", os.path.join(HERE, "_generated"))  # a cache kept between runs (git-ignored)

import video_gen as gen  # noqa: E402
from common.measure import cli_env, run_measured  # noqa: E402

_WRAPPER = r"""
import os, sys
from media_core.cli import main
rc = main(sys.argv[1:])
if os.name == "nt":
    import ctypes
    from ctypes import wintypes
    class PMC(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("a", ctypes.c_size_t), ("b", ctypes.c_size_t), ("c", ctypes.c_size_t), ("d", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
    pmc = PMC(); pmc.cb = ctypes.sizeof(PMC)
    k32 = ctypes.WinDLL("kernel32"); psapi = ctypes.WinDLL("psapi")
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
    psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
    peak = pmc.PeakWorkingSetSize
else:
    import resource
    kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak = kb if sys.platform == "darwin" else kb * 1024
sys.stderr.write(f"PY_PEAK_BYTES {peak}\n")
sys.exit(rc)
"""


def measure(args: list[str]) -> dict:
    m = run_measured([sys.executable, "-c", _WRAPPER, *args], env=cli_env(), timeout=3600)
    py_peak = None
    for line in m.stderr.splitlines():
        if line.startswith("PY_PEAK_BYTES "):
            py_peak = int(line.split()[1])
    js = json.loads(m.stdout) if m.stdout.strip() else {}
    return {"rc": m.returncode, "wall_s": m.wall_s, "tree_peak_mb": (m.peak_rss_bytes or 0) / 2**20,
            "python_peak_mb": (py_peak or 0) / 2**20, "frames": (js.get("result") or {}).get("frames")}


def main() -> None:
    ff = gen.ffmpeg_bin()
    ver = subprocess.run([ff, "-hide_banner", "-version"], capture_output=True).stdout.decode().splitlines()[0]
    import numpy
    rows = []
    for secs in (10, 60):
        path = gen.long_1080p60(secs)
        for label, args in (
            ("scan", ["scan", path, "--json", "--no-hash"]),
            ("motion-events full frame", ["motion-events", path, "--region", "0,0,1,1", "--json", "--no-hash"]),
            ("motion-events region 0.25..0.75", ["motion-events", path, "--region", "0.25,0.25,0.75,0.75",
                                                 "--json", "--no-hash"]),
        ):
            r = measure(args)
            r.update({"clip": f"1920x1080 60 fps H.264, {secs} s ({os.path.getsize(path) / 2**20:.1f} MB)",
                      "command": label})
            rows.append(r)
            print(json.dumps(r), flush=True)
    info = {"platform": platform.platform(), "machine": platform.machine(), "cpu_count": os.cpu_count(),
            "python": sys.version.split()[0], "numpy": numpy.__version__, "ffmpeg": ver, "rows": rows}
    out = os.path.join(gen.GEN_DIR, "measure_video.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(info, f, indent=1)
    print(json.dumps({k: v for k, v in info.items() if k != "rows"}))


if __name__ == "__main__":
    main()
