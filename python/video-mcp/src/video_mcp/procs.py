"""Run external programs with a timeout and cancellation, and never leave a process tree behind.

- Arguments are always a list (never `shell=True`).
- stderr is streamed line by line to a callback (bounded line length), so ffmpeg logs of any
  length are parsed without holding them in memory; only a short tail is kept for error messages.
- stdout is collected up to a cap.
- On timeout or cancellation the **whole tree** is killed: on Windows every child is put in a Job
  Object (kill-on-close) and the job is terminated; as a fallback `taskkill /T /F` is used. On POSIX
  the child gets its own session and the process group is killed.
"""
from __future__ import annotations

import collections
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

log = logging.getLogger("video_mcp.procs")

MAX_STDERR_LINE = 64 * 1024
DEFAULT_STDOUT_CAP = 64 * 1024 * 1024


@dataclass
class ProcResult:
    returncode: int
    stdout: bytes
    stderr_tail: list[str] = field(default_factory=list)
    timed_out: bool = False
    cancelled: bool = False
    stdout_overflow: bool = False
    wall_s: float = 0.0


class _WinJob:
    """A Windows Job Object with JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE (ctypes, stdlib only)."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self._ctypes = ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._k32 = k32
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in (
                "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

        class BASIC(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_longlong),
                ("PerJobUserTimeLimit", ctypes.c_longlong),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class EXTENDED(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", BASIC),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        handle = k32.CreateJobObjectW(None, None)
        if not handle:
            raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
        info = EXTENDED()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
            err = ctypes.get_last_error()
            k32.CloseHandle(handle)
            raise OSError(err, "SetInformationJobObject failed")
        self.handle = handle

    def assign(self, proc: subprocess.Popen) -> bool:
        return bool(self._k32.AssignProcessToJobObject(self.handle, int(proc._handle)))  # type: ignore[attr-defined]

    def terminate(self) -> None:
        self._k32.TerminateJobObject(self.handle, 1)

    def close(self) -> None:
        if self.handle:
            self._k32.CloseHandle(self.handle)
            self.handle = None


def _kill_tree(proc: subprocess.Popen, job: _WinJob | None) -> None:
    if proc.poll() is not None and job is None:
        return
    if sys.platform == "win32":
        if job is not None:
            try:
                job.terminate()
            except Exception as exc:  # pragma: no cover - defensive
                log.warning("TerminateJobObject failed: %s", exc)
        if proc.poll() is None:
            try:
                windir = os.environ.get("SystemRoot", r"C:\Windows")
                taskkill = os.path.join(windir, "System32", "taskkill.exe")
                subprocess.run([taskkill, "/F", "/T", "/PID", str(proc.pid)],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=15)
            except Exception as exc:  # pragma: no cover - defensive
                log.warning("taskkill failed: %s", exc)
            if proc.poll() is None:
                proc.kill()
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except Exception as exc:  # pragma: no cover - defensive
            log.warning("killpg failed: %s", exc)
            proc.kill()


def run(cmd: list[str], *, timeout: float, env: dict[str, str] | None = None,
        on_stderr_line: Callable[[str], None] | None = None,
        cancel_event: threading.Event | None = None,
        stdout_cap: int = DEFAULT_STDOUT_CAP, stderr_tail_lines: int = 40) -> ProcResult:
    """Run `cmd`; stream stderr lines to `on_stderr_line`; kill the tree on timeout or cancel."""
    kwargs: dict = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        kwargs["start_new_session"] = True
    t0 = time.monotonic()
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, env=env, **kwargs)
    job: _WinJob | None = None
    if sys.platform == "win32":
        try:
            job = _WinJob()
            if not job.assign(proc):
                job.close()
                job = None
        except Exception as exc:  # pragma: no cover - defensive; taskkill is the fallback
            log.debug("job object unavailable: %s", exc)
            job = None

    out_chunks: list[bytes] = []
    out_state = {"size": 0, "overflow": False}
    tail: collections.deque[str] = collections.deque(maxlen=stderr_tail_lines)
    cb_error: list[BaseException] = []

    def read_stdout() -> None:
        assert proc.stdout is not None
        while True:
            chunk = proc.stdout.read(65536)
            if not chunk:
                break
            if out_state["size"] + len(chunk) > stdout_cap:
                out_state["overflow"] = True
                continue  # keep draining so the child never blocks
            out_chunks.append(chunk)
            out_state["size"] += len(chunk)

    def read_stderr() -> None:
        assert proc.stderr is not None
        while True:
            raw = proc.stderr.readline(MAX_STDERR_LINE)
            if not raw:
                break
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
            # ffmpeg sometimes ends progress lines with a bare CR; treat each piece as a line
            for piece in line.split("\r"):
                tail.append(piece)
                if on_stderr_line is not None and not cb_error:
                    try:
                        on_stderr_line(piece)
                    except BaseException as exc:  # surfaced after the process ends
                        cb_error.append(exc)

    t_out = threading.Thread(target=read_stdout, daemon=True)
    t_err = threading.Thread(target=read_stderr, daemon=True)
    t_out.start()
    t_err.start()

    timed_out = cancelled = False
    deadline = t0 + timeout
    try:
        while True:
            try:
                proc.wait(timeout=0.05)
                break
            except subprocess.TimeoutExpired:
                pass
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                _kill_tree(proc, job)
                break
            if time.monotonic() > deadline:
                timed_out = True
                _kill_tree(proc, job)
                break
        # The direct child has exited; make sure no grandchild survives it either.
        if job is not None:
            job.terminate()
        elif sys.platform != "win32":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:  # pragma: no cover - defensive
            proc.kill()
            proc.wait()
        t_out.join(timeout=15)
        t_err.join(timeout=15)
    finally:
        if proc.poll() is None:  # pragma: no cover - only on an exception above
            _kill_tree(proc, job)
        if job is not None:
            job.close()
        for stream in (proc.stdout, proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except Exception:
                pass
    if cb_error:
        raise cb_error[0]
    return ProcResult(returncode=proc.returncode if proc.returncode is not None else -1,
                      stdout=b"".join(out_chunks), stderr_tail=list(tail), timed_out=timed_out,
                      cancelled=cancelled, stdout_overflow=out_state["overflow"],
                      wall_s=time.monotonic() - t0)
