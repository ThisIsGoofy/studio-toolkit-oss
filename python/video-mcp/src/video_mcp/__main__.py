"""Entry point: `python -m video_mcp [options]` serves MCP on stdio;
`python -m video_mcp approve <plan_hash> --budget-images N --approvals FILE` approves a describe plan."""
from __future__ import annotations

import argparse
import logging
import os
import sys


def _protect_stdout() -> int:
    """Keep fd 1 for protocol messages only: return a private duplicate of it and point fd 1,
    sys.stdout and (on Windows) the process's standard output handle at stderr."""
    proto_fd = os.dup(1)
    os.dup2(2, 1)
    if sys.platform == "win32":
        try:
            import ctypes
            import msvcrt
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.SetStdHandle.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
            k32.SetStdHandle(ctypes.c_uint32(-11 & 0xFFFFFFFF), ctypes.c_void_p(msvcrt.get_osfhandle(2)))
        except Exception:  # pragma: no cover - best effort
            pass
    sys.stdout = sys.stderr
    return proto_fd


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="python -m video_mcp",
        description="MCP server (stdio, JSON-RPC 2.0): deterministic, structured facts about video files. "
                    "Subcommand: `approve <plan_hash> --budget-images N --approvals FILE` (for humans).")
    ap.add_argument("--root", action="append", default=[], metavar="DIR",
                    help="allowed media root (repeatable; default: the current directory)")
    ap.add_argument("--out", metavar="DIR", help="output directory (default: <first root>/.video-mcp-out)")
    ap.add_argument("--ffmpeg", help="path to ffmpeg (else TIG_FFMPEG, else PATH)")
    ap.add_argument("--ffprobe", help="path to ffprobe (else TIG_FFPROBE, else PATH)")
    ap.add_argument("--media-core-python", metavar="EXE",
                    help="Python interpreter that runs `-m media_core` (default: this interpreter)")
    ap.add_argument("--media-core-path", metavar="DIR",
                    help="folder prepended to the media-core child's PYTHONPATH (else VIDEO_MCP_MEDIA_CORE_PATH, "
                         "else the installed media_core package)")
    ap.add_argument("--timeout", type=float, default=600.0, help="seconds per subprocess before its tree is killed (default 600)")
    ap.add_argument("--max-images", type=int, default=4, help="image content items per call (default 4)")
    ap.add_argument("--max-image-bytes", type=int, default=1_500_000, help="bytes per returned image (default 1500000)")
    ap.add_argument("--max-message-bytes", type=int, default=4 << 20, help="largest accepted JSON-RPC message (default 4 MiB)")
    ap.add_argument("--workers", type=int, default=4, help="concurrent tool calls (default 4)")
    ap.add_argument("--max-pending", type=int, default=64,
                    help="requests queued or running at once; more are refused with -32000 server busy (default 64)")
    ap.add_argument("--max-queued-bytes", type=int, default=64 << 20,
                    help="total size of queued or running requests (default 64 MiB)")
    ap.add_argument("--max-output-frames", type=int, default=1000, help="frames written by one `frames` call (default 1000)")
    ap.add_argument("--max-output-pixels", type=int, default=500_000_000,
                    help="pixels written by one `frames` or `contact_sheet` call (default 500000000)")
    ap.add_argument("--max-sheet-pixels", type=int, default=40_000_000,
                    help="pixels of one contact sheet canvas (default 40000000)")
    ap.add_argument("--max-sheets", type=int, default=20, help="contact sheets written by one call (default 20)")
    ap.add_argument("--model-url", help="OpenAI-compatible LOCAL endpoint, e.g. http://127.0.0.1:PORT/v1 (loopback only)")
    ap.add_argument("--model-name", help="model name sent to --model-url")
    ap.add_argument("--approvals", metavar="FILE", help="approvals file (written by a human with `approve`; read-only here)")
    ap.add_argument("--ledger", metavar="FILE", help="describe budget ledger (default: <out>/describe-ledger.jsonl)")
    ap.add_argument("--describe-max-images", type=int, default=16, help="images per describe plan (default 16)")
    ap.add_argument("--model-timeout", type=float, default=120.0, help="seconds per model request (default 120)")
    ap.add_argument("--log-level", default="WARNING", choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    return ap


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    except Exception:
        pass
    if argv and argv[0] == "approve":
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass
        from .describe import approve_main
        return approve_main(argv[1:])

    a = build_parser().parse_args(argv)
    proto_fd = _protect_stdout()
    logging.basicConfig(stream=sys.stderr, level=getattr(logging, a.log_level),
                        format="video-mcp %(levelname)s %(name)s: %(message)s")
    log = logging.getLogger("video_mcp")

    from .common import Settings
    from .describe import Describer, check_loopback_url
    from .errors import ToolError
    from .paths import Sandbox
    from .server import Server
    from .tools import build_tools

    for name, v in (("--max-images", a.max_images), ("--max-image-bytes", a.max_image_bytes),
                    ("--max-message-bytes", a.max_message_bytes), ("--workers", a.workers),
                    ("--describe-max-images", a.describe_max_images), ("--max-pending", a.max_pending),
                    ("--max-queued-bytes", a.max_queued_bytes), ("--max-output-frames", a.max_output_frames),
                    ("--max-output-pixels", a.max_output_pixels), ("--max-sheet-pixels", a.max_sheet_pixels),
                    ("--max-sheets", a.max_sheets)):
        if v < 1:
            print(f"video-mcp: {name} must be >= 1", file=sys.stderr)
            return 2
    if a.timeout <= 0 or a.model_timeout <= 0:
        print("video-mcp: timeouts must be > 0", file=sys.stderr)
        return 2
    try:
        sandbox = Sandbox(a.root, a.out)
    except ValueError as exc:
        print(f"video-mcp: {exc}", file=sys.stderr)
        return 2
    settings = Settings(ffmpeg=a.ffmpeg, ffprobe=a.ffprobe, timeout=a.timeout, max_images=a.max_images,
                        max_image_bytes=a.max_image_bytes, media_core_python=a.media_core_python,
                        media_core_path=a.media_core_path,
                        extra={"describe_max_images": a.describe_max_images, "model_timeout": a.model_timeout,
                               "max_output_frames": a.max_output_frames, "max_output_pixels": a.max_output_pixels,
                               "max_sheet_pixels": a.max_sheet_pixels, "max_sheets": a.max_sheets})
    describer = Describer(settings, sandbox, a.model_url, a.model_name, a.approvals, a.ledger)
    if a.model_url:
        try:
            check_loopback_url(a.model_url)
        except ToolError as exc:
            log.warning("describe_frames will refuse every call: %s", exc.message)
    tools = build_tools(describer)
    server = Server(tools, settings, sandbox, proto_fd, max_message_bytes=a.max_message_bytes, workers=a.workers,
                    max_pending=a.max_pending, max_pending_bytes=a.max_queued_bytes)
    log.info("serving on stdio; roots=%s out=%s", sandbox.root_display, sandbox.out)
    try:
        server.serve(sys.stdin.buffer)
    except KeyboardInterrupt:  # pragma: no cover
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
