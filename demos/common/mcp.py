"""A minimal, synchronous MCP stdio client for `python -m video_mcp` (newline-delimited JSON-RPC).

Only public behaviour is used: initialize, notifications/initialized, tools/call.
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .env import SRC, child_env


class VideoMcp:
    def __init__(self, root: Path, out: Path) -> None:
        argv = [sys.executable, "-m", "video_mcp", "--root", str(root), "--out", str(out),
                "--media-core-path", str(SRC["media_core"]), "--media-core-python", sys.executable]
        self.p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  env=child_env(), cwd=str(root))
        self._stderr: list[bytes] = []
        threading.Thread(target=lambda: self._stderr.extend(self.p.stderr), daemon=True).start()
        self._id = 0
        init = self.request("initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                           "clientInfo": {"name": "demo-client", "version": "0"}})
        if "result" not in init:
            raise RuntimeError(f"initialize failed: {init}")
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _send(self, msg: dict) -> None:
        assert self.p.stdin is not None
        self.p.stdin.write(json.dumps(msg).encode("utf-8") + b"\n")
        self.p.stdin.flush()

    def request(self, method: str, params: dict | None = None) -> dict:
        self._id += 1
        msg: dict[str, Any] = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            msg["params"] = params
        self._send(msg)
        assert self.p.stdout is not None
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise RuntimeError("video_mcp closed stdout: " + b"".join(self._stderr[-20:]).decode("utf-8", "replace"))
            reply = json.loads(line)
            if reply.get("id") == self._id:
                return reply

    def call(self, tool: str, arguments: dict) -> tuple[bool, Any, float]:
        """Returns (is_error, parsed JSON of the first text item, seconds)."""
        t0 = time.perf_counter()
        reply = self.request("tools/call", {"name": tool, "arguments": arguments})
        dt = time.perf_counter() - t0
        if "error" in reply:
            return True, reply["error"], dt
        res = reply["result"]
        text = next((c["text"] for c in res.get("content", []) if c.get("type") == "text"), "null")
        return bool(res.get("isError")), json.loads(text), dt

    def close(self) -> None:
        try:
            if self.p.stdin:
                self.p.stdin.close()
            self.p.wait(timeout=20)
        except Exception:
            self.p.kill()

    def __enter__(self) -> "VideoMcp":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()
