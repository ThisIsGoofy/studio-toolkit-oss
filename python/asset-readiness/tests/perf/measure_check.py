"""Measure `tig-asset check` time and memory on a generated 2-million-triangle GLB.

Run from python/asset-readiness:  python tests/perf/measure_check.py [--triangles N] [--repeat K]
Writes nothing outside a temporary folder; prints a JSON report to stdout.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path[:0] = [os.path.join(ROOT, "tests"), os.path.join(ROOT, "src")]

CHILD = r"""
import json, os, sys, time, tracemalloc
sys.path.insert(0, sys.argv[1])
mode, path = sys.argv[2], sys.argv[3]

def peak_rss():
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
        c = PMC(); c.cb = ctypes.sizeof(PMC)
        k = ctypes.WinDLL("kernel32"); psapi = ctypes.WinDLL("psapi")
        k.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        psapi.GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(c), c.cb)
        return {"peak_working_set": c.PeakWorkingSetSize, "peak_private": c.PeakPagefileUsage}
    import resource
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return {"peak_rss": r * (1 if sys.platform == "darwin" else 1024)}

from asset_readiness import inspect_file, evaluate, load_rules
rules = load_rules()
out = {}
if mode == "idle":
    pass
elif mode == "time":
    t0 = time.perf_counter(); rec = inspect_file(path); t1 = time.perf_counter()
    res = evaluate(rec["facts"], rec["format"], rules); t2 = time.perf_counter()
    out = {"inspect_s": t1 - t0, "evaluate_s": t2 - t1, "triangles": rec["facts"]["totals"]["triangles"],
           "fail": [r["id"] for r in res if r["result"] == "fail"]}
elif mode == "trace":
    tracemalloc.start(); rec = inspect_file(path, hash_input=False)
    out = {"tracemalloc_peak": tracemalloc.get_traced_memory()[1]}
out.update(peak_rss())
print(json.dumps(out))
"""


def child(mode: str, path: str) -> dict:
    cp = subprocess.run([sys.executable, "-c", CHILD, os.path.join(ROOT, "src"), mode, path],
                        capture_output=True, text=True, check=True)
    return json.loads(cp.stdout)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--triangles", type=int, default=2_000_000)
    ap.add_argument("--repeat", type=int, default=3)
    ap.add_argument("--no-minmax", action="store_true", help="omit accessor min/max: bounds computed from data")
    a = ap.parse_args()
    from builders import Gltf
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "big.glb")
        t0 = time.perf_counter()
        g = Gltf()
        mi, tris, verts = g.grid_mesh(a.triangles, minmax=not a.no_minmax)
        g.scene([g.node(mesh=mi)])
        data = g.glb()
        with open(p, "wb") as fh:
            fh.write(data)
        gen_s = time.perf_counter() - t0
        del g, data
        runs = [child("time", p) for _ in range(a.repeat)]
        cli = []
        for _ in range(a.repeat):
            t = time.perf_counter()
            cp = subprocess.run([sys.executable, "-m", "asset_readiness", "check", p, "--json"],
                                capture_output=True, env=dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src")))
            cli.append({"wall_s": time.perf_counter() - t, "exit": cp.returncode})
        report = {
            "date": time.strftime("%Y-%m-%d"), "platform": platform.platform(), "python": platform.python_version(),
            "machine": platform.machine(), "minmax": not a.no_minmax, "triangles": tris, "vertices": verts, "file_bytes": os.path.getsize(p),
            "generate_s": gen_s, "in_process": runs, "cli_process": cli,
            "idle_interpreter": child("idle", p), "tracemalloc": child("trace", p),
        }
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
