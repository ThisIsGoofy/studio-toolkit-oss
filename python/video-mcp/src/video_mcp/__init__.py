"""video-mcp: an MCP server (stdio, JSON-RPC 2.0) giving agents deterministic facts about video.

Standard library only. Measurements are delegated to media-core through its CLI
(`python -m media_core <cmd> ... --json`) or come from ffmpeg filters whose logs are parsed here.
"""
from __future__ import annotations

__all__ = ["__version__", "tool_version"]

__version__ = "0.0.0"


def tool_version() -> str:
    """Package version from metadata when installed, else the source version."""
    try:
        from importlib.metadata import PackageNotFoundError, version
        try:
            return version("tig-video-mcp")
        except PackageNotFoundError:
            return __version__
    except Exception:  # pragma: no cover - importlib.metadata always exists on 3.10+
        return __version__
