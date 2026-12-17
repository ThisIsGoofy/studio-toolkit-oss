"""A minimal MCP stdio client for tests: spawns `python -m video_mcp`, writes newline-delimited
JSON-RPC, and records every stdout line so tests can assert that stdout holds protocol messages only."""
from __future__ import annotations

import json
import queue
import subprocess
import sys
import threading
import time
from typing import Any

from conftest import child_env


class Client:
    def __init__(self, args: list[str], env_extra: dict | None = None, argv0: list[str] | None = None,
                 cwd: str | None = None) -> None:
        cmd = (argv0 or [sys.executable, "-m", "video_mcp"]) + list(args)
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  env=child_env(env_extra), cwd=cwd)
        self.lines: list[bytes] = []
        self.q: queue.Queue = queue.Queue()
        self.stderr: list[str] = []
        self.pending: dict[Any, Any] = {}
        self._next = 1000
        threading.Thread(target=self._read_out, daemon=True).start()
        threading.Thread(target=self._read_err, daemon=True).start()

    def _read_out(self) -> None:
        for raw in self.p.stdout:
            self.lines.append(raw)
            self.q.put(raw)
        self.q.put(None)

    def _read_err(self) -> None:
        for raw in self.p.stderr:
            self.stderr.append(raw.decode("utf-8", errors="replace"))

    # ------------------------------------------------------------------ sending
    def send(self, obj: Any) -> None:
        self.send_raw(json.dumps(obj).encode("utf-8") + b"\n")

    def send_raw(self, data: bytes) -> None:
        self.p.stdin.write(data)
        self.p.stdin.flush()

    def new_id(self) -> int:
        self._next += 1
        return self._next

    # ------------------------------------------------------------------ receiving
    def recv(self, timeout: float = 120) -> Any:
        raw = self.q.get(timeout=timeout)
        if raw is None:
            raise EOFError("server closed stdout; stderr:\n" + "".join(self.stderr[-30:]))
        return json.loads(raw.decode("utf-8"))

    def wait_id(self, id_: Any, timeout: float = 300) -> dict:
        key = json.dumps(id_)
        deadline = time.monotonic() + timeout
        while key not in self.pending:
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError(f"no response for id {id_}")
            msg = self.recv(timeout=left)
            if isinstance(msg, dict) and "id" in msg:
                self.pending[json.dumps(msg["id"])] = msg
            else:
                self.pending.setdefault("__other__", []).append(msg)
        return self.pending.pop(key)

    def request(self, method: str, params: Any = None, timeout: float = 300) -> dict:
        id_ = self.new_id()
        msg = {"jsonrpc": "2.0", "id": id_, "method": method}
        if params is not None:
            msg["params"] = params
        self.send(msg)
        return self.wait_id(id_, timeout)

    def initialize(self, version: str = "2025-11-25") -> dict:
        r = self.request("initialize", {"protocolVersion": version, "capabilities": {},
                                        "clientInfo": {"name": "tests", "version": "0"}})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return r

    def call(self, name: str, arguments: dict, timeout: float = 600) -> dict:
        r = self.request("tools/call", {"name": name, "arguments": arguments}, timeout)
        assert "result" in r, r
        return r["result"]

    def close(self, timeout: float = 60) -> int:
        try:
            self.p.stdin.close()
        except Exception:
            pass
        try:
            return self.p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.p.kill()
            return self.p.wait()

    def __enter__(self) -> "Client":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def text_json(result: dict, i: int = 0) -> dict:
    """The JSON object in the i-th text content item of a tool result."""
    texts = [c for c in result["content"] if c["type"] == "text"]
    return json.loads(texts[i]["text"])


def assert_protocol_only(lines: list[bytes]) -> None:
    for raw in lines:
        obj = json.loads(raw.decode("utf-8"))
        items = obj if isinstance(obj, list) else [obj]
        for m in items:
            assert isinstance(m, dict) and m.get("jsonrpc") == "2.0", raw[:200]
            assert ("result" in m) != ("error" in m) or "method" in m, raw[:200]
