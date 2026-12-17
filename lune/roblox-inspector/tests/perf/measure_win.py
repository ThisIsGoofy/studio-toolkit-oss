"""Time and peak working set of one command (Windows only).

Usage: python measure_win.py <exe> [args...]
Prints JSON: {"seconds": wall, "peak_working_set_bytes": n, "exit_code": c}.
Peak memory is PROCESS_MEMORY_COUNTERS.PeakWorkingSetSize, read with
GetProcessMemoryInfo on the child's handle after it exits.
Stdout of the child is discarded (its size is reported).
"""
import ctypes
import ctypes.wintypes as wt
import json
import subprocess
import sys
import time


class PMC(ctypes.Structure):
    _fields_ = [
        ("cb", wt.DWORD),
        ("PageFaultCount", wt.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def main() -> int:
    t0 = time.perf_counter()
    p = subprocess.Popen(sys.argv[1:], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    out, err = p.communicate()
    dt = time.perf_counter() - t0
    pmc = PMC()
    pmc.cb = ctypes.sizeof(PMC)
    psapi = ctypes.WinDLL("psapi")
    ok = psapi.GetProcessMemoryInfo(wt.HANDLE(int(p._handle)), ctypes.byref(pmc), pmc.cb)
    print(json.dumps({
        "seconds": dt,
        "peak_working_set_bytes": pmc.PeakWorkingSetSize if ok else None,
        "exit_code": p.returncode,
        "stdout_bytes": len(out),
        "stderr_tail": err.decode("utf-8", "replace")[-300:],
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main())
