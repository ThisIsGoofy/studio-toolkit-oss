"""Run the tig-evidence CLI in this process, then report wall time and peak memory on stderr.

Usage: python _child.py [--tracemalloc] <tig-evidence arguments...>
Prints one line `MEASURE {json}` to stderr. Peak memory is the OS figure for this whole process:
PeakWorkingSetSize from GetProcessMemoryInfo on Windows, ru_maxrss elsewhere. With --tracemalloc
it also reports the Python-heap peak (tracemalloc slows the run; use it in a separate run).
"""
from __future__ import annotations

import json
import os
import sys
import time


def peak_rss_bytes() -> int | None:
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        psapi = ctypes.WinDLL("psapi")
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
        if not psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
            return None
        return int(pmc.PeakWorkingSetSize)
    try:
        import resource
    except ImportError:
        return None
    r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(r) if sys.platform == "darwin" else int(r) * 1024


def main() -> int:
    args = sys.argv[1:]
    use_tm = bool(args) and args[0] == "--tracemalloc"
    if use_tm:
        args = args[1:]
        import tracemalloc
        tracemalloc.start()
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "src"))
    from evidence_core import cli
    t0 = time.perf_counter()
    code = cli.main(args)
    wall = time.perf_counter() - t0
    info = {"exit_code": code, "wall_s": wall, "peak_rss_bytes": peak_rss_bytes()}
    if use_tm:
        import tracemalloc
        info["tracemalloc_peak_bytes"] = tracemalloc.get_traced_memory()[1]
    sys.stderr.write("MEASURE " + json.dumps(info) + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
