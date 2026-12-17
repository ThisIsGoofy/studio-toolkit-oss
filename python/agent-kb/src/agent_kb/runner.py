"""Running a user-supplied command template safely (shell=False), shared by doctor and bench.

Safety rules:

- The template is split once; placeholders are filled inside each argument in a single pass, so
  inserted text is never rescanned and never adds arguments.
- On Windows a program that is a batch file (`.cmd`/`.bat`, also when found through PATHEXT) or
  `cmd.exe` itself is run by cmd.exe, which re-parses the command line: quotes cannot protect the
  arguments there. Such programs are refused unless the caller allows them (`--allow-batch-shim`), and
  even then any argument holding a cmd.exe metacharacter (`" & | < > ^ % !`, CR or LF) is refused.
- argv[0] is resolved explicitly before anything runs, by the same rules as evidence_core.receipt
  (`resolve_program`): a name with a path separator is used as given (relative to the current directory),
  trying each PATHEXT extension on Windows if it has none; a bare name is looked up in PATH only (never the
  current directory). The check and the launch use the same absolute path (`executable=`), so Windows'
  own search cannot pick a different file. On Windows an argv[0] ending in a dot or a space, or naming an
  NTFS stream (`name:stream`, `::$DATA`), is refused: Win32 strips trailing dots and spaces, so `agent.bat.`
  would otherwise run `agent.bat` through cmd.exe while looking like a non-batch program.
- A timeout kills the whole process tree: a Windows Job Object with KILL_ON_JOB_CLOSE (taskkill /T /F
  as a fallback), or the process group on POSIX.
"""
from __future__ import annotations

import os
import re
import shlex
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass
from typing import Mapping

from ._contracts import input_error

MAX_CAPTURE_BYTES = 1 << 20
BATCH_EXTS = (".cmd", ".bat")
DEFAULT_PATHEXT = ".COM;.EXE;.BAT;.CMD"
CMD_METACHARS = frozenset('"&|<>^%!\r\n')
PLACEHOLDER_RE = re.compile(r"\{([a-z_]{1,32})\}")


def split_template(template: str) -> list[str]:
    """shlex-style split. On Windows backslashes are literal (paths), quotes still group."""
    if not isinstance(template, str) or not template.strip():
        raise input_error("ARGUMENT_INVALID", "the command template is empty")
    if "\x00" in template:
        raise input_error("ARGUMENT_INVALID", "the command template contains a NUL byte")
    try:
        if os.name == "nt":
            lex = shlex.shlex(template, posix=True)
            lex.whitespace_split = True
            lex.escape = ""
            lex.commenters = ""
            argv = list(lex)
        else:
            argv = shlex.split(template, comments=False, posix=True)
    except ValueError as exc:
        raise input_error("ARGUMENT_INVALID", f"cannot split the command template: {exc}")
    if not argv:
        raise input_error("ARGUMENT_INVALID", "the command template is empty")
    return argv


def fill(argv: list[str], values: Mapping[str, str]) -> list[str]:
    """Fill `{name}` placeholders in one left-to-right scan per argument. Inserted text is never
    rescanned; unknown `{names}` stay as written."""
    def sub(m: re.Match) -> str:
        return values[m.group(1)] if m.group(1) in values else m.group(0)

    return [PLACEHOLDER_RE.sub(sub, a) for a in argv]


def uses(argv: list[str], name: str) -> bool:
    token = "{" + name + "}"
    return any(token in a for a in argv)


def _env_get(env: Mapping[str, str], name: str) -> str | None:
    if name in env:
        return env[name]
    if os.name == "nt":  # Windows environment names are case-insensitive
        low = name.lower()
        for k, v in env.items():
            if k.lower() == low:
                return v
    return None


def has_path_separator(program: str) -> bool:
    """True when argv[0] names a path rather than a bare program name."""
    if "/" in program:
        return True
    if os.name == "nt":
        return "\\" in program or (len(program) >= 2 and program[1] == ":" and program[0].isalpha())
    return False


def unsafe_program_name(program: str) -> str | None:
    """Why argv[0] cannot be launched safely on Windows, or None. Win32 path normalisation drops trailing
    dots and spaces and `:stream` suffixes name NTFS streams, so such a name can run a different file (for
    example a batch file) than the one the name appears to be."""
    if not isinstance(program, str) or not program or "\x00" in program:
        return "the program name is empty or contains a NUL byte"
    if os.name != "nt":
        return None
    if program[-1] in ". ":
        return "the program name ends in a dot or a space"
    tail = program[2:] if len(program) >= 2 and program[1] == ":" and program[0].isalpha() else program
    if ":" in tail:
        return "the program name contains ':' (an NTFS stream)"
    return None


def resolve_program(program: str, env: Mapping[str, str] | None = None) -> str | None:
    """Resolve argv[0] to an absolute path exactly as evidence_core.receipt.resolve_program does, or None."""
    env = os.environ if env is None else env
    if unsafe_program_name(program) is not None:
        return None
    windows = os.name == "nt"
    if windows:
        raw = _env_get(env, "PATHEXT")
        exts = [e.strip() for e in (raw if raw else DEFAULT_PATHEXT).split(";") if e.strip()]
        exts = [e if e.startswith(".") else "." + e for e in exts]
        names = [program] if any(program.lower().endswith(e.lower()) for e in exts) else [program + e for e in exts]
    else:
        names = [program]

    def ok(path: str) -> bool:
        if not os.path.isfile(path):
            return False
        return windows or os.access(path, os.X_OK)

    if has_path_separator(program):
        for n in names:
            if ok(n):
                return os.path.abspath(n)
        return None
    for d in (_env_get(env, "PATH") or "").split(os.pathsep):
        d = d.strip()
        if windows:
            d = d.strip('"')
        if not d:
            continue  # never the current directory implicitly
        for n in names:
            cand = os.path.join(d, n)
            if ok(cand):
                return os.path.abspath(cand)
    return None


def _is_batch_name(path: str) -> bool:
    base = os.path.basename(path.replace("\\", "/")).lower()
    return base.endswith(BATCH_EXTS) or base in ("cmd", "cmd.exe")


def is_batch_program(program: str) -> bool:
    """True on Windows when CreateProcess would hand the program to cmd.exe. A name Windows would
    normalise into another file (trailing dot or space, NTFS stream) counts as unsafe, i.e. True."""
    if os.name != "nt":
        return False
    if unsafe_program_name(program) is not None:
        return True
    if _is_batch_name(program):
        return True
    resolved = resolve_program(program)
    return resolved is not None and _is_batch_name(resolved)


def check_batch(argv: list[str], *, allow_batch_shim: bool, what: str) -> None:
    """Refuse batch programs (Windows) unless allowed; when allowed, refuse metacharacters in any argument.
    A program name that Windows would normalise into another file is always refused."""
    why = unsafe_program_name(argv[0]) if argv else "the command is empty"
    if why is not None:
        raise input_error("ARGUMENT_INVALID", f"{what}: {why} ({argv[0] if argv else ''!r}); name the program "
                          "exactly", program=argv[0] if argv else "")
    if not is_batch_program(argv[0]):
        return
    if not allow_batch_shim:
        raise input_error("ARGUMENT_INVALID",
                          f"{what} runs a batch file or cmd.exe ({argv[0]}); cmd.exe re-parses its arguments, so "
                          "text from queries or questions could run commands. Point it at the real program "
                          "(for example node.exe with the script), or pass --allow-batch-shim",
                          program=argv[0])
    for i, a in enumerate(argv[1:], start=1):
        bad = sorted(set(a) & CMD_METACHARS)
        if bad:
            raise input_error("ARGUMENT_INVALID",
                              f"{what}: argument {i} contains characters cmd.exe would interpret "
                              f"({' '.join(repr(c) for c in bad)}); with a batch file, pass the text through "
                              "a file placeholder or stdin instead",
                              program=argv[0], argument_index=i, characters=bad)


@dataclass
class RunResult:
    argv: list[str]
    exit_code: int | None
    timed_out: bool
    start_error: str | None
    stdout: str
    stderr: str
    duration_s: float
    stdout_truncated: bool
    tree_kill: str | None = None


def _read_capped(fh) -> tuple[str, bool]:
    fh.seek(0)
    data = fh.read(MAX_CAPTURE_BYTES + 1)
    trunc = len(data) > MAX_CAPTURE_BYTES
    return data[:MAX_CAPTURE_BYTES].decode("utf-8", errors="replace"), trunc


# --- Windows Job Object (ctypes, standard library) -----------------------------------------------

class _WinJob:
    """A job that kills every process in it when terminated or closed."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self.ctypes = ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.k32 = k32
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in ("ReadOperationCount", "WriteOperationCount",
                                                          "OtherOperationCount", "ReadTransferCount",
                                                          "WriteTransferCount", "OtherTransferCount")]

        class BASIC(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class EXTENDED(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", BASIC), ("IoInfo", IO_COUNTERS),
                        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

        h = k32.CreateJobObjectW(None, None)
        if not h:
            raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
        self.handle = h
        info = EXTENDED()
        info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not k32.SetInformationJobObject(h, 9, ctypes.byref(info), ctypes.sizeof(info)):  # Extended limits
            err = ctypes.get_last_error()
            self.close()
            raise OSError(err, "SetInformationJobObject failed")

    def assign(self, proc: subprocess.Popen) -> None:
        if not self.k32.AssignProcessToJobObject(self.handle, int(proc._handle)):  # type: ignore[attr-defined]
            raise OSError(self.ctypes.get_last_error(), "AssignProcessToJobObject failed")

    def terminate(self) -> None:
        if self.handle:
            self.k32.TerminateJobObject(self.handle, 1)

    def close(self) -> None:
        if self.handle:
            self.k32.CloseHandle(self.handle)
            self.handle = None


def _resume(proc: subprocess.Popen) -> None:
    import ctypes

    ntdll = ctypes.WinDLL("ntdll")
    ntdll.NtResumeProcess.argtypes = [ctypes.c_void_p]
    ntdll.NtResumeProcess.restype = ctypes.c_long
    status = ntdll.NtResumeProcess(ctypes.c_void_p(int(proc._handle)))  # type: ignore[attr-defined]
    if status != 0:
        raise OSError(status, "NtResumeProcess failed")


def run(argv: list[str], *, cwd: str | None, timeout: float, stdin_text: str | None = None) -> RunResult:
    """Run without a shell. Output goes to temporary files (not pipes) so a timeout never hangs on
    a grandchild that keeps a pipe open. On timeout the whole process tree is killed."""
    t0 = time.monotonic()
    kwargs: dict = {}
    job: _WinJob | None = None
    if os.name == "nt":
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        try:
            job = _WinJob()
            flags |= 0x00000004  # CREATE_SUSPENDED: nothing runs before the job holds the process
        except (OSError, AttributeError, ValueError):
            job = None
        kwargs["creationflags"] = flags
    else:
        kwargs["start_new_session"] = True
    with tempfile.TemporaryFile() as out_f, tempfile.TemporaryFile() as err_f, tempfile.TemporaryFile() as in_f:
        if stdin_text is not None:
            in_f.write(stdin_text.encode("utf-8"))
            in_f.seek(0)
        why = unsafe_program_name(argv[0]) if argv else "the command is empty"
        resolved = resolve_program(argv[0]) if why is None else None
        if resolved is None:
            if job is not None:
                job.close()
            return RunResult(argv, None, False, f"FileNotFoundError: {why or 'program not found'}: {argv[0] if argv else ''}",
                             "", "", time.monotonic() - t0, False)
        try:
            proc = subprocess.Popen(argv, executable=resolved, cwd=cwd, shell=False, stdout=out_f, stderr=err_f,
                                    stdin=in_f if stdin_text is not None else subprocess.DEVNULL, **kwargs)
        except (OSError, ValueError) as exc:
            if job is not None:
                job.close()
            return RunResult(argv, None, False, f"{type(exc).__name__}: {exc}", "", "", time.monotonic() - t0, False)
        if os.name == "nt":
            tree = "taskkill"
            if job is not None:
                try:
                    job.assign(proc)
                    tree = "job-object"
                except OSError:
                    job.close()
                    job = None
                try:
                    _resume(proc)
                except OSError:
                    proc.kill()
                    proc.wait()
                    if job is not None:
                        job.close()
                    raise
        else:
            tree = "process-group"
        timed_out = False
        try:
            try:
                code = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                _kill_tree(proc, job)
                try:
                    code = proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    code = None
        finally:
            if job is not None:
                job.close()  # KILL_ON_JOB_CLOSE also ends anything the command left running
        dur = time.monotonic() - t0
        so, trunc = _read_capped(out_f)
        se, _ = _read_capped(err_f)
    return RunResult(argv, code, timed_out, None, so, se[-4000:], dur, trunc, tree)


def _kill_tree(proc: subprocess.Popen, job: _WinJob | None) -> None:
    if os.name == "nt":
        if job is not None:
            job.terminate()
            return
        try:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            pass
        try:
            proc.kill()
        except OSError:
            pass
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except OSError:
        try:
            proc.kill()
        except OSError:
            pass
