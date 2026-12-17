"""Shared, FROZEN contract helpers for media_core (docs/contracts/CONTRACTS.md v0).

Owner: Lead. Streams A (video) and B (audio) import from here and must not edit this file.
Standard library only.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import sys
from dataclasses import dataclass, field
from typing import Any, NoReturn

TOOL = "tig-media"
TOOL_VERSION = "0.0.0"
RESULT_SCHEMA = "tig.media-result/v0"
ERROR_SCHEMA = "tig.error/v0"

# Exit codes (CONTRACTS.md section 3)
OK, INTERNAL, INPUT_ERROR, PARTIAL, DEPENDENCY_MISSING, EMPTY, RESOURCE_LIMIT = 0, 1, 2, 3, 4, 5, 6

_CODE_TO_EXIT = {
    "INPUT_NOT_FOUND": INPUT_ERROR, "INPUT_NOT_A_FILE": INPUT_ERROR, "INPUT_UNREADABLE": INPUT_ERROR,
    "INPUT_UNSUPPORTED": INPUT_ERROR, "INPUT_NO_STREAM": INPUT_ERROR, "ARGUMENT_INVALID": INPUT_ERROR,
    "OUTPUT_EXISTS": INPUT_ERROR, "OUTPUT_UNSAFE": INPUT_ERROR,
    "DEPENDENCY_MISSING": DEPENDENCY_MISSING, "RESOURCE_LIMIT": RESOURCE_LIMIT, "INTERNAL": INTERNAL,
}


class MediaError(Exception):
    """An expected, reportable failure. `code` is one of the v0 error codes."""

    def __init__(self, code: str, message: str, **details: Any):
        if code not in _CODE_TO_EXIT:
            raise ValueError(f"unknown error code {code!r}")
        super().__init__(message)
        self.code, self.message, self.details = code, message, details

    @property
    def exit_code(self) -> int:
        return _CODE_TO_EXIT[self.code]


@dataclass
class Warning_:
    code: str
    message: str
    count: int | None = None

    def as_dict(self) -> dict:
        d = {"code": self.code, "message": self.message}
        if self.count is not None:
            d["count"] = self.count
        return d


@dataclass
class Result:
    """What a command produced. status: ok | partial | empty."""
    command: str
    result: dict
    status: str = "ok"
    params: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)
    input_path: str | None = None
    input_sha256: str | None = None
    input_size: int | None = None
    human: str | None = None  # short text printed when --json is not given

    def envelope(self) -> dict:
        if self.status not in ("ok", "partial", "empty"):
            raise ValueError(f"bad status {self.status!r}")
        inp = None
        if self.input_path is not None:
            inp = {"path": self.input_path, "size": self.input_size, "sha256": self.input_sha256}
        return {"schema": RESULT_SCHEMA, "tool": TOOL, "tool_version": TOOL_VERSION, "command": self.command,
                "status": self.status, "input": inp, "params": self.params,
                "warnings": [w.as_dict() if isinstance(w, Warning_) else w for w in self.warnings],
                "result": self.result}


def setup_utf8_stdio() -> None:
    """CONTRACTS 4: UTF-8 with replacement on stdout/stderr, whatever the console code page."""
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass


def check_input_file(path: str) -> str:
    """Return the path if it is an existing, readable regular file; else raise MediaError (exit 2)."""
    if not isinstance(path, str) or not path or "\x00" in path:
        raise MediaError("ARGUMENT_INVALID", f"invalid path: {path!r}")
    from ._netpath import PROBE_BYTES, network_path, reference_format
    if network_path(path):  # before any filesystem call: stat-ing it would contact the host
        raise MediaError("ARGUMENT_INVALID", f"network paths are not accepted (offline tool); copy the file "
                         f"to a local folder: {path}", path=path, reason="network_path")
    try:
        st = os.stat(path)
    except FileNotFoundError:
        raise MediaError("INPUT_NOT_FOUND", f"no such file: {path}", path=path) from None
    except OSError as e:
        raise MediaError("INPUT_UNREADABLE", f"cannot access {path}: {e.strerror or e}", path=path) from None
    if not stat.S_ISREG(st.st_mode):
        raise MediaError("INPUT_NOT_A_FILE", f"not a regular file: {path}", path=path)
    try:
        with open(path, "rb") as f:
            head = f.read(PROBE_BYTES)
    except OSError as e:
        raise MediaError("INPUT_UNREADABLE", f"cannot read {path}: {e.strerror or e}", path=path) from None
    kind = reference_format(head, path)
    if kind is not None:  # a playlist/manifest/script makes ffmpeg open the files or URLs it lists
        raise MediaError("INPUT_UNSUPPORTED", f"{kind} playlists, manifests and scripts are not read: ffmpeg "
                         f"would open the files they list: {path}", path=path, reason="reference_format",
                         format=kind)
    return path


def decode_json_bytes(raw: bytes) -> str:
    """Text of a JSON file as tools and shells write it: UTF-8 with or without a BOM, or UTF-16 with a BOM
    (Windows PowerShell 5.1's `>` and `Out-File` write UTF-16LE with a BOM) or without one (detected from the
    NUL byte pattern of ASCII JSON). Raises UnicodeDecodeError for anything else. (DX fix, item 6.)"""
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    if len(raw) >= 2 and raw[0] != 0 and raw[1] == 0:
        return raw.decode("utf-16-le")
    if len(raw) >= 2 and raw[0] == 0 and raw[1] != 0:
        return raw.decode("utf-16-be")
    return raw.decode("utf-8")


def write_json_file(path: str, obj: Any, overwrite: bool = False) -> None:
    """Write one JSON object (UTF-8, no BOM, one line + newline) to a file named by the user (`--out FILE`).
    An existing file is never replaced without `overwrite` (CONTRACTS 4); a folder is refused."""
    if not isinstance(path, str) or not path or "\x00" in path:
        raise MediaError("ARGUMENT_INVALID", f"invalid --out path: {path!r}")
    if os.path.isdir(path):
        raise MediaError("OUTPUT_UNSAFE", f"--out names a folder, not a file: {path}", path=path)
    if os.path.lexists(path) and not overwrite:
        raise MediaError("OUTPUT_EXISTS", f"output exists (use --overwrite): {path}", path=path)
    parent = os.path.dirname(os.path.abspath(path))
    try:
        os.makedirs(parent, exist_ok=True)
        with open(path, "w" if overwrite else "x", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")
    except FileExistsError:
        raise MediaError("OUTPUT_EXISTS", f"output exists (use --overwrite): {path}", path=path) from None
    except OSError as e:
        raise MediaError("OUTPUT_UNSAFE", f"cannot write --out file {path}: {e.strerror or e}", path=path) from None


def sha256_file(path: str, chunk: int = 1 << 20) -> tuple[str, int]:
    """Streamed SHA-256 and size."""
    h, n = hashlib.sha256(), 0
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
            n += len(b)
    return h.hexdigest(), n


def find_tool(name: str, override: str | None = None) -> str:
    """Locate ffmpeg/ffprobe: explicit override, then TIG_<NAME> env var, then PATH. Raises exit 4."""
    cand = override or os.environ.get(f"TIG_{name.upper()}")
    if cand:
        if os.path.isfile(cand):
            return cand
        raise MediaError("DEPENDENCY_MISSING", f"{name} not found at {cand}", tool=name)
    found = shutil.which(name)
    if not found:
        raise MediaError("DEPENDENCY_MISSING",
                         f"{name} not found: install it or set TIG_{name.upper()} / --{name}", tool=name)
    return found


def parse_region(text: str) -> tuple[float, float, float, float]:
    """'x0,y0,x1,y1' fractions in [0,1], x0<x1, y0<y1 (CONTRACTS 4)."""
    try:
        parts = [float(p) for p in text.split(",")]
    except (AttributeError, ValueError):
        raise MediaError("ARGUMENT_INVALID", f"region must be x0,y0,x1,y1 fractions: {text!r}") from None
    if len(parts) != 4 or any(not (0.0 <= p <= 1.0) for p in parts) or not (parts[0] < parts[2] and parts[1] < parts[3]):
        raise MediaError("ARGUMENT_INVALID", f"region must be x0,y0,x1,y1 in [0,1] with x0<x1, y0<y1: {text!r}")
    return parts[0], parts[1], parts[2], parts[3]


def prepare_out_path(out_dir: str, name: str, overwrite: bool = False) -> str:
    """Join a tool-generated file name under out_dir safely (CONTRACTS 4 and 5)."""
    if not name or os.path.basename(name) != name or name in (".", "..") or "\x00" in name:
        raise MediaError("OUTPUT_UNSAFE", f"unsafe output name: {name!r}")
    os.makedirs(out_dir, exist_ok=True)
    p = os.path.join(out_dir, name)
    if os.path.exists(p) and not overwrite:
        raise MediaError("OUTPUT_EXISTS", f"output exists (use --overwrite): {p}", path=p)
    return p


def emit_result(res: Result, as_json: bool, human: str | None = None, fail_empty: bool = False) -> int:
    """Print one result and return the exit code (0, 3 or 5)."""
    if as_json:
        sys.stdout.write(json.dumps(res.envelope(), ensure_ascii=False) + "\n")
    else:
        if human:
            sys.stdout.write(human.rstrip("\n") + "\n")
        for w in res.warnings:
            d = w.as_dict() if isinstance(w, Warning_) else w
            sys.stderr.write(f"warning: {d.get('code')}: {d.get('message')}\n")
    if res.status == "partial":
        return PARTIAL
    if res.status == "empty" and fail_empty:
        return EMPTY
    return OK


def emit_error(command: str, err: MediaError, as_json: bool) -> int:
    if as_json:
        obj = {"schema": ERROR_SCHEMA, "tool": TOOL, "command": command, "code": err.code,
               "exit_code": err.exit_code, "message": err.message, "details": err.details}
        sys.stdout.write(json.dumps(obj, ensure_ascii=False, default=str) + "\n")
    sys.stderr.write(f"error: {err.code}: {err.message}\n")  # the code, as tig-evidence and tig-kb print it
    return err.exit_code


def fail(code: str, message: str, **details: Any) -> NoReturn:
    raise MediaError(code, message, **details)
