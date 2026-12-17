"""Run one `qc` call through the real MCP stdio server and print timing as JSON.

Usage: python qc_driver.py <root> <relative clip path>
Prints {"qc_wall_s", "server_peak_ws_bytes", "verdict", "status"}; the server's own peak working
set is read (Windows) just before it exits, so it excludes the ffmpeg and media-core children.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from mcp_client import Client, text_json  # noqa: E402


def peak_ws(pid: int) -> int | None:
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    class PMC(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("a", ctypes.c_size_t), ("b", ctypes.c_size_t), ("c", ctypes.c_size_t),
                    ("d", ctypes.c_size_t), ("e", ctypes.c_size_t), ("f", ctypes.c_size_t)]
    k32 = ctypes.WinDLL("kernel32")
    psapi = ctypes.WinDLL("psapi")
    k32.OpenProcess.restype = wintypes.HANDLE
    h = k32.OpenProcess(0x1000 | 0x0010, False, pid)
    pmc = PMC()
    pmc.cb = ctypes.sizeof(PMC)
    ok = psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb)
    k32.CloseHandle(h)
    return int(pmc.PeakWorkingSetSize) if ok else None


def main() -> int:
    root, rel = sys.argv[1], sys.argv[2]
    # on Windows a venv python.exe is a launcher; run the base interpreter so the pid is the server itself
    exe = getattr(sys, "_base_executable", None) or sys.executable
    # media-core needs numpy, so it runs under the interpreter this driver was started with
    c = Client(["--root", root, "--timeout", "1200", "--media-core-python", sys.executable],
               argv0=[exe, "-m", "video_mcp"])
    c.initialize()
    t0 = time.perf_counter()
    res = c.call("qc", {"path": rel}, timeout=1800)
    wall = time.perf_counter() - t0
    env = text_json(res)
    peak = peak_ws(c.p.pid)
    c.close()
    print(json.dumps({"qc_wall_s": wall, "server_peak_ws_bytes": peak, "isError": res["isError"],
                      "status": env.get("status"), "verdict": (env.get("result") or {}).get("verdict"),
                      "checks": [(x["check"], x["status"], x["measured"]) for x in (env.get("result") or {}).get("checks", [])]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
