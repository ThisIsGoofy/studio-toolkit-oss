"""Run a command in a child process and measure wall time and peak memory (owner: Lead, frozen).

Cross-platform, standard library only:
- Windows: a Job Object around the child; the largest PeakWorkingSetSize of any process in the tree.
- POSIX: ru_maxrss of waited-for children (resource.getrusage(RUSAGE_CHILDREN)); measured in a fresh
  helper process so earlier children do not pollute the maximum.

Usage in tests:
    from common.measure import run_measured
    r = run_measured([sys.executable, "-m", "media_core", "motion-events", path, "--json"], env=cli_env())
    r.returncode, r.stdout, r.stderr, r.wall_s, r.peak_rss_bytes
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.normpath(os.path.join(HERE, "..", "..", "src"))


@dataclass
class Measured:
    returncode: int
    stdout: str
    stderr: str
    wall_s: float
    peak_rss_bytes: int | None


def cli_env(extra: dict | None = None) -> dict:
    """Environment for running `python -m media_core` from the source tree."""
    env = dict(os.environ)
    env["PYTHONPATH"] = SRC + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    if extra:
        env.update(extra)
    return env


def cli(*args: str) -> list[str]:
    return [sys.executable, "-m", "media_core", *args]


def _windows_run(cmd, env, timeout, cwd):
    """Run inside a Job Object and report the largest PeakWorkingSetSize of any process in the tree.

    A watcher thread polls the job's process list every 2 ms and keeps a handle to each process, so its
    peak working set can be read after it exits. Processes living < 2 ms may be missed (documented limit).
    Working set is used rather than commit charge: it is the RSS equivalent, comparable with POSIX ru_maxrss.
    """
    import ctypes
    import threading
    from ctypes import wintypes

    class PMC(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

    class PIDS(ctypes.Structure):
        _fields_ = [("NumberOfAssignedProcesses", wintypes.DWORD), ("NumberOfProcessIdsInList", wintypes.DWORD),
                    ("ProcessIdList", ctypes.c_size_t * 256)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k32.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                              ctypes.c_void_p]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
    QUERY = 0x1000 | 0x0010  # PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ

    job = k32.CreateJobObjectW(None, None)
    handles: dict[int, int] = {}
    stop = threading.Event()

    def poll():
        while True:
            lst = PIDS()
            if k32.QueryInformationJobObject(job, 3, ctypes.byref(lst), ctypes.sizeof(lst), None):
                for i in range(lst.NumberOfProcessIdsInList):
                    pid = int(lst.ProcessIdList[i])
                    if pid not in handles:
                        h = k32.OpenProcess(QUERY, False, pid)
                        if h:
                            handles[pid] = h
            if stop.wait(0.002):
                return

    t0 = time.perf_counter()
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, cwd=cwd)
    handles[p.pid] = None  # read through Popen's own handle below
    assigned = bool(job) and bool(k32.AssignProcessToJobObject(job, int(p._handle)))
    th = threading.Thread(target=poll, daemon=True)
    if assigned:
        th.start()
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        p.kill()
        out, err = p.communicate()
    wall = time.perf_counter() - t0
    stop.set()
    if assigned:
        th.join()

    def peak_of(h):
        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        return int(pmc.PeakWorkingSetSize) if psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb) else 0

    peaks = [peak_of(int(p._handle))]
    for pid, h in handles.items():
        if h:
            peaks.append(peak_of(h))
            k32.CloseHandle(h)
    if job:
        k32.CloseHandle(job)
    peak = max(peaks) or None
    return Measured(p.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"), wall, peak)


_POSIX_HELPER = r"""
import json, resource, subprocess, sys, time
cmd, timeout, cwd = json.loads(sys.argv[1])
t0 = time.perf_counter()
p = subprocess.run(cmd, capture_output=True, timeout=timeout, cwd=cwd)
wall = time.perf_counter() - t0
kb = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
peak = kb if sys.platform == "darwin" else kb * 1024
sys.stdout.write(json.dumps({"rc": p.returncode, "out": p.stdout.decode("utf-8", "replace"),
                             "err": p.stderr.decode("utf-8", "replace"), "wall": wall, "peak": peak}))
"""


def run_measured(cmd: list[str], env: dict | None = None, timeout: float = 600, cwd: str | None = None) -> Measured:
    """Windows: largest process in the tree (ffmpeg children are included and may be the largest; say so when reporting).
    POSIX: max RSS over waited-for descendants (also includes ffmpeg)."""
    env = env or cli_env()
    if os.name == "nt":
        return _windows_run(cmd, env, timeout, cwd)
    r = subprocess.run([sys.executable, "-c", _POSIX_HELPER, json.dumps([cmd, timeout, cwd])],
                       capture_output=True, env=env)
    d = json.loads(r.stdout.decode("utf-8"))
    return Measured(d["rc"], d["out"], d["err"], d["wall"], d["peak"])
