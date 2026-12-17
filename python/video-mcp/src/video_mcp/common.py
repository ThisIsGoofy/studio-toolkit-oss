"""Shared helpers: locating ffmpeg/ffprobe (CONTRACTS §4), hashing, and result envelopes."""
from __future__ import annotations

import hashlib
import os
import shutil
import threading
from dataclasses import dataclass, field
from typing import Any

from . import tool_version
from .errors import TOOL_NAME, ToolError


class Cancelled(Exception):
    """The client cancelled the request; no response is sent."""


@dataclass
class Settings:
    ffmpeg: str | None = None          # explicit --ffmpeg
    ffprobe: str | None = None         # explicit --ffprobe
    timeout: float = 600.0             # per subprocess, seconds
    max_images: int = 4                # per call
    max_image_bytes: int = 1_500_000   # per image (bytes of PNG before base64)
    media_core_python: str | None = None
    media_core_path: str | None = None
    extra: dict = field(default_factory=dict)


@dataclass
class CallContext:
    cancel: threading.Event = field(default_factory=threading.Event)


def find_tool(name: str, explicit: str | None) -> str:
    """--ffmpeg/--ffprobe, then TIG_FFMPEG/TIG_FFPROBE, then PATH. Missing -> DEPENDENCY_MISSING."""
    env_name = "TIG_" + name.upper()
    for source, cand in (("--" + name, explicit), (env_name, os.environ.get(env_name))):
        if cand:
            if os.path.isfile(cand):
                return cand
            raise ToolError("DEPENDENCY_MISSING", f"{name} not found at {cand} (from {source})",
                            {"tool": name, "source": source})
    found = shutil.which(name)
    if not found:
        raise ToolError("DEPENDENCY_MISSING", f"{name} not found (use --{name}, {env_name} or PATH)",
                        {"tool": name})
    return found


def sha256_file(path: str, cancel: threading.Event | None = None) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            b = f.read(1 << 20)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def input_info(vi, cancel: threading.Event | None = None) -> dict[str, Any]:
    """`input` block of an envelope for a VerifiedInput: the client's path, size and SHA-256 read
    through the held descriptor."""
    try:
        digest = vi.sha256(cancel)
    except OSError as exc:
        raise ToolError("INPUT_UNREADABLE", f"cannot read {vi.given}: {exc.strerror or exc}")
    return {"path": vi.given, "size": vi.size, "sha256": digest}


def envelope(command: str, status: str, inp: dict, params: dict, warnings: list[dict],
             result: dict) -> dict[str, Any]:
    return {
        "schema": "tig.media-result/v0",
        "tool": TOOL_NAME,
        "tool_version": tool_version(),
        "command": command,
        "status": status,
        "input": inp,
        "params": params,
        "warnings": warnings,
        "result": result,
    }


def ffmpeg_input_arg(real_path: str) -> str:
    """Pass the path literally: the `file:` protocol stops `%d`, `concat:` and similar from being
    interpreted by ffmpeg."""
    return "file:" + real_path
