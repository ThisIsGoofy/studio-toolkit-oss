"""Envelope, error objects and exit codes (docs/contracts/CONTRACTS.md sections 2-3)."""
from __future__ import annotations

import hashlib
import os
from typing import Any

SCHEMA_RESULT = "tig.kb-result/v0"
SCHEMA_ERROR = "tig.error/v0"
TOOL = "tig-kb"

EXIT_OK = 0
EXIT_INTERNAL = 1
EXIT_INPUT = 2
EXIT_PARTIAL = 3
EXIT_DEPENDENCY = 4
EXIT_EMPTY = 5
EXIT_RESOURCE = 6
EXIT_VERIFY = 7


def tool_version() -> str:
    try:
        from importlib.metadata import PackageNotFoundError, version

        try:
            return version("tig-kb")
        except PackageNotFoundError:
            return "0.0.0"
    except Exception:  # pragma: no cover - metadata machinery missing
        return "0.0.0"


class KbError(Exception):
    """An error that maps to a contract exit code and error code."""

    def __init__(self, exit_code: int, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.exit_code = exit_code
        self.code = code
        self.message = message
        self.details = details or {}


def input_error(code: str, message: str, **details: Any) -> KbError:
    return KbError(EXIT_INPUT, code, message, details)


def file_identity(path: str, *, hash_it: bool = True) -> dict[str, Any]:
    """`input` record for a regular file: size and streamed sha256."""
    st = os.stat(path)
    digest = None
    if hash_it:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        digest = h.hexdigest()
    return {"path": path, "size": st.st_size, "sha256": digest}


def dir_identity(path: str) -> dict[str, Any]:
    """`input` record for a directory input: size and sha256 do not apply, so they are null."""
    return {"path": path, "size": None, "sha256": None, "kind": "directory"}


def envelope(command: str, status: str, inp: dict[str, Any], params: dict[str, Any],
             warnings: list[dict[str, Any]], result: dict[str, Any]) -> dict[str, Any]:
    assert status in ("ok", "partial", "empty")
    return {
        "schema": SCHEMA_RESULT,
        "tool": TOOL,
        "tool_version": tool_version(),
        "command": command,
        "status": status,
        "input": inp,
        "params": params,
        "warnings": warnings,
        "result": result,
    }


def error_object(command: str, err: KbError) -> dict[str, Any]:
    return {
        "schema": SCHEMA_ERROR,
        "tool": TOOL,
        "command": command,
        "code": err.code,
        "exit_code": err.exit_code,
        "message": err.message,
        "details": err.details,
    }


def add_warning(warnings: list[dict[str, Any]], code: str, message: str, count: int = 1) -> None:
    for w in warnings:
        if w["code"] == code and w["message"] == message:
            w["count"] += count
            return
    warnings.append({"code": code, "message": message, "count": count})
