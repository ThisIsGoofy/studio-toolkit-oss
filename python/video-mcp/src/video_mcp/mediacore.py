"""Delegation to media-core through its CLI only (spec "Dependencies").

`python -m media_core <cmd> ... --json` runs as a subprocess and its single `tig.media-result/v0`
(or `tig.error/v0`) JSON object is returned **verbatim**. media-core internals are never imported.

Locating media-core:
- the Python interpreter: `--media-core-python` (else this server's own interpreter);
- the package: `--media-core-path DIR` or `VIDEO_MCP_MEDIA_CORE_PATH` (a `src` folder prepended to the
  child's PYTHONPATH); with neither, the child imports the installed `media_core` package.
"""
from __future__ import annotations

import json
import os
import sys
from typing import Any

from . import procs
from .common import CallContext, Cancelled, Settings
from .errors import ToolError


class MediaCoreError(Exception):
    """media-core answered with a tig.error/v0 object (passed through to the client verbatim)."""

    def __init__(self, obj: dict[str, Any]) -> None:
        super().__init__(obj.get("message", "media-core error"))
        self.obj = obj


def _env(settings: Settings) -> dict[str, str]:
    env = dict(os.environ)
    extra = settings.media_core_path or os.environ.get("VIDEO_MCP_MEDIA_CORE_PATH")
    if extra:
        env["PYTHONPATH"] = extra + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def run_media_core(settings: Settings, command: str, args: list[str], ctx: CallContext,
                   extra_flags: list[str] | None = None) -> tuple[int, dict[str, Any]]:
    """Run one media-core command; return (exit_code, result envelope). Raise MediaCoreError on a
    tig.error/v0 answer, ToolError on anything that is not a single JSON object."""
    py = settings.media_core_python or sys.executable
    cmd = [py, "-m", "media_core", command, *args, "--json"]
    if settings.ffmpeg:
        cmd += ["--ffmpeg", settings.ffmpeg]
    if settings.ffprobe:
        cmd += ["--ffprobe", settings.ffprobe]
    if extra_flags:
        cmd += extra_flags
    try:
        r = procs.run(cmd, timeout=settings.timeout, env=_env(settings), cancel_event=ctx.cancel)
    except FileNotFoundError:
        raise ToolError("DEPENDENCY_MISSING", f"cannot start the media-core interpreter: {py}")
    if r.cancelled:
        raise Cancelled()
    if r.timed_out:
        raise ToolError("RESOURCE_LIMIT", f"media-core {command} did not finish within {settings.timeout} s",
                        {"timeout_s": settings.timeout, "command": command})
    if r.stdout_overflow:
        raise ToolError("RESOURCE_LIMIT", f"media-core {command} printed more than the output cap",
                        {"command": command})
    text = r.stdout.decode("utf-8", errors="replace").strip()
    if not text:
        low = "\n".join(r.stderr_tail).lower()
        if "no module named media_core" in low or "no module named 'media_core'" in low:
            raise ToolError("DEPENDENCY_MISSING",
                            "media-core is not importable (install it, or use --media-core-path / VIDEO_MCP_MEDIA_CORE_PATH)",
                            {"stderr": r.stderr_tail[-5:]})
        raise ToolError("INTERNAL", f"media-core {command} printed nothing (exit {r.returncode})",
                        {"stderr": r.stderr_tail[-10:], "exit_code": r.returncode})
    try:
        obj = json.loads(text)
    except ValueError:
        raise ToolError("INTERNAL", f"media-core {command} printed something that is not one JSON object",
                        {"stderr": r.stderr_tail[-10:], "exit_code": r.returncode, "stdout_head": text[:300]})
    if not isinstance(obj, dict):
        raise ToolError("INTERNAL", f"media-core {command} printed a non-object JSON value")
    if obj.get("schema") == "tig.error/v0":
        raise MediaCoreError(obj)
    if obj.get("schema") != "tig.media-result/v0":
        raise ToolError("INTERNAL", f"media-core {command} printed an unknown schema: {obj.get('schema')!r}")
    if r.returncode not in (0, 3, 5):
        raise ToolError("INTERNAL", f"media-core {command} exited {r.returncode} with a result envelope",
                        {"exit_code": r.returncode})
    return r.returncode, obj
