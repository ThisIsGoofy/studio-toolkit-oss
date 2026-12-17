"""Run receipts (spec section 3.5).

`run_receipt` runs a command that the USER typed on the command line (never one read from a
record), with no shell, and records its exit code, start and end times and the SHA-256 of its
stdout. A receipt proves that a command ran with this output hash on this machine; it does not
prove the output is correct, and anyone can write a receipt by hand.

Program resolution (how argv[0] becomes the program that runs):

- argv[0] is resolved explicitly BEFORE launching, never by the operating system's own search. On
  Windows, CreateProcess looks in the directory of the PARENT's image first; for a venv launcher
  that is the base interpreter's folder, so a bare `python` would silently run the base
  interpreter instead of the one PATH names. We never search that folder, nor the current
  directory.
- If argv[0] contains a path separator (`/`, and on Windows also `\\` or a drive prefix such as
  `C:`), it is used as given (relative to the current directory); on Windows, if it does not end
  in a PATHEXT extension, each PATHEXT extension is tried in order.
- Otherwise each directory of the CHILD environment's PATH is tried in order (empty entries are
  skipped, so the current directory is never searched implicitly: write `./prog` for that). On
  Windows each PATHEXT extension of the child environment is tried (default
  `.COM;.EXE;.BAT;.CMD`); a name that already ends in a PATHEXT extension is tried as is. On
  POSIX the file must be executable.
- The first match is launched (as `executable`, so the child still sees argv exactly as typed)
  and recorded as `summary.program_resolved` (absolute path). `argv` stays exactly as typed.
- No match: `INPUT_NOT_FOUND` (exit 2) and no receipt is written.
- VIRTUAL_ENV: resolution follows PATH only. If VIRTUAL_ENV is set in the child environment and
  the resolved program is not inside it, a `PROGRAM_OUTSIDE_VIRTUAL_ENV` warning is reported (the
  venv is probably not activated, so `python` is not the venv's interpreter).
- Windows batch files: a resolved `.bat`/`.cmd` (or `cmd.exe`) is run by cmd.exe, which re-parses
  the whole command line, so quoting cannot protect arguments. Such programs are refused
  (`ARGUMENT_INVALID`, exit 2) unless `allow_batch_shim` is set, and even then any argument (or
  the program path) holding a cmd.exe metacharacter (`" & | < > ^ % !`, CR or LF) is refused.
  `shell=True` is never used.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
from typing import Any, Mapping, Sequence

from . import errors as E
from .hashing import sha256_file
from .timeutil import utc_now

CHUNK = 64 * 1024


BATCH_EXTS = (".bat", ".cmd")
CMD_METACHARS = frozenset('"&|<>^%!\r\n')
DEFAULT_PATHEXT = ".COM;.EXE;.BAT;.CMD"


def _env_get(env: Mapping[str, str], name: str, windows: bool) -> str | None:
    if name in env:
        return env[name]
    if windows:  # Windows environment names are case-insensitive
        low = name.lower()
        for k, v in env.items():
            if k.lower() == low:
                return v
    return None


def has_path_separator(program: str, windows: bool | None = None) -> bool:
    """True when argv[0] names a path rather than a bare program name."""
    windows = (os.name == "nt") if windows is None else windows
    if "/" in program:
        return True
    if windows:
        return "\\" in program or (len(program) >= 2 and program[1] == ":" and program[0].isalpha())
    return False


def resolve_program(program: str, env: Mapping[str, str] | None = None, *,
                    windows: bool | None = None) -> str | None:
    """Resolve argv[0] by the rules in the module docstring; return an absolute path or None.

    `env` is the child's environment (default: os.environ). Only its PATH and, on Windows, its
    PATHEXT are used; the parent's image directory and the current directory are never searched
    unless argv[0] itself is a path.
    """
    windows = (os.name == "nt") if windows is None else windows
    env = os.environ if env is None else env
    if not program or "\0" in program:
        return None
    if windows:
        raw = _env_get(env, "PATHEXT", True)
        exts = [e.strip() for e in (raw if raw else DEFAULT_PATHEXT).split(";") if e.strip()]
        exts = [e if e.startswith(".") else "." + e for e in exts]
        if any(program.lower().endswith(e.lower()) for e in exts):
            names = [program]
        else:
            names = [program + e for e in exts]
    else:
        names = [program]

    def ok(path: str) -> bool:
        if not os.path.isfile(path):
            return False
        return windows or os.access(path, os.X_OK)

    if has_path_separator(program, windows):
        for n in names:
            if ok(n):
                return os.path.abspath(n)
        return None
    path_value = _env_get(env, "PATH", windows) or ""
    sep = ";" if windows else ":"
    for d in path_value.split(sep):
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


def is_batch_program(resolved: str, windows: bool | None = None) -> bool:
    """True on Windows when CreateProcess would hand the program to cmd.exe."""
    windows = (os.name == "nt") if windows is None else windows
    if not windows:
        return False
    base = os.path.basename(resolved.replace("\\", "/")).lower()
    return base.endswith(BATCH_EXTS) or base in ("cmd", "cmd.exe")


def check_batch(cmd: Sequence[str], resolved: str, *, allow_batch_shim: bool,
                windows: bool | None = None) -> None:
    """Refuse batch programs unless allowed; when allowed, refuse cmd.exe metacharacters."""
    if not is_batch_program(resolved, windows):
        return
    if not allow_batch_shim:
        raise E.EvidenceError(E.ARGUMENT_INVALID,
                              f"{cmd[0]} resolves to a batch file or cmd.exe ({resolved}); cmd.exe "
                              "re-parses its arguments, so quoting cannot protect them. Run the real "
                              "program instead, or pass --allow-batch-shim",
                              {"program": cmd[0], "program_resolved": resolved})
    for i, a in enumerate([resolved, *cmd]):
        bad = sorted(set(a) & CMD_METACHARS)
        if bad:
            where = "the program path" if i == 0 else f"argument {i - 1}"
            raise E.EvidenceError(E.ARGUMENT_INVALID,
                                  f"{where} contains characters cmd.exe would interpret "
                                  f"({' '.join(repr(c) for c in bad)}); refused for a batch program",
                                  {"program": cmd[0], "program_resolved": resolved, "characters": bad})


def _inside(path: str, folder: str) -> bool:
    try:
        p = os.path.normcase(os.path.realpath(path))
        f = os.path.normcase(os.path.realpath(folder))
        return os.path.commonpath([p, f]) == f
    except (ValueError, OSError):
        return False


def venv_warning(resolved: str, env: Mapping[str, str] | None = None,
                 windows: bool | None = None) -> str | None:
    """A warning message when VIRTUAL_ENV is set and the resolved program is outside it."""
    windows = (os.name == "nt") if windows is None else windows
    venv = _env_get(os.environ if env is None else env, "VIRTUAL_ENV", windows)
    if not venv or _inside(resolved, venv):
        return None
    return (f"VIRTUAL_ENV is set to {venv} but the program resolved through PATH to {resolved}, "
            "which is outside it (is the virtual environment activated?)")


def run_receipt(argv: Sequence[str], *, kind: str = "tool-run", tool_version: str | None = None,
                result_file: str | None = None, env: Mapping[str, str] | None = None,
                allow_batch_shim: bool = False,
                warnings: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Run argv (no shell) and return a receipt. Warnings are appended to `warnings` if given."""
    cmd = [str(a) for a in argv]
    if not cmd:
        raise E.EvidenceError(E.ARGUMENT_INVALID, "no command given after '--'")
    if kind not in ("test-run", "tool-run"):
        raise E.EvidenceError(E.ARGUMENT_INVALID, f"bad receipt kind: {kind}")
    resolved = resolve_program(cmd[0], env)
    if resolved is None:
        where = "as given" if has_path_separator(cmd[0]) else "on the child environment's PATH"
        raise E.EvidenceError(E.INPUT_NOT_FOUND, f"command not found: {cmd[0]} (looked {where})",
                              {"program": cmd[0]})
    check_batch(cmd, resolved, allow_batch_shim=allow_batch_shim)
    msg = venv_warning(resolved, env)
    if msg is not None and warnings is not None:
        warnings.append({"code": "PROGRAM_OUTSIDE_VIRTUAL_ENV", "message": msg, "severity": "warning"})
    started = utc_now()
    try:
        proc = subprocess.Popen(cmd, executable=resolved, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=None, shell=False,
                                env=None if env is None else dict(env))
    except FileNotFoundError:
        raise E.EvidenceError(E.INPUT_NOT_FOUND, f"command not found: {cmd[0]}") from None
    except PermissionError as exc:
        raise E.EvidenceError(E.INPUT_UNREADABLE, f"cannot run command: {cmd[0]}: {exc}") from None
    except OSError as exc:
        raise E.EvidenceError(E.INPUT_UNSUPPORTED,
                              f"cannot run command: {cmd[0]}: {exc}") from None
    h = hashlib.sha256()
    n = 0
    assert proc.stdout is not None
    with proc.stdout:
        while True:
            chunk = proc.stdout.read(CHUNK)
            if not chunk:
                break
            h.update(chunk)
            n += len(chunk)
    rc = proc.wait()
    ended = utc_now()
    receipt: dict[str, Any] = {
        "kind": kind,
        "tool": os.path.basename(cmd[0]) or cmd[0],
        "argv": cmd,
        "exit_code": rc,
        "started": started,
        "ended": ended,
        "stdout_sha256": h.hexdigest(),
        "summary": {"stdout_bytes": n, "program_resolved": resolved},
    }
    if tool_version:
        receipt["tool_version"] = tool_version
    if result_file is not None:
        try:
            d = sha256_file(result_file)
        except FileNotFoundError:
            raise E.EvidenceError(E.INPUT_NOT_FOUND, f"result file not found: {result_file}") from None
        except (OSError, ValueError) as exc:
            raise E.EvidenceError(E.INPUT_UNREADABLE, f"cannot read result file: {result_file}: {exc}") from None
        receipt["result_sha256"] = d.sha256
        receipt["summary"]["result_bytes"] = d.size
    return receipt
