"""MCP over stdio: newline-delimited JSON-RPC 2.0, implemented with the standard library only.

Protocol behaviour (MCP "legacy" revisions with the `initialize` handshake, 2024-11-05 .. 2025-11-25):
- `initialize` answers with the client's protocolVersion when supported, else the latest supported.
- `ping` works at any time; other requests before `initialize` get -32002.
- Parse errors -32700 (bad UTF-8, bad JSON, NaN/Infinity literals, nesting too deep); invalid
  requests -32600 (wrong shape, bad or null id, a notification method with an id, oversized
  message, batches outside 2025-03-26); unknown methods -32601; bad params -32602.
- `tools/call` runs on a worker pool, so pings and other calls are answered meanwhile;
  `notifications/cancelled` kills the call's process tree and suppresses its response.
- stdin EOF (the client closed the stream, MCP's stdio shutdown) cancels the queued calls without running
  them, signals every in-flight call to cancel (its process tree is killed; no response is sent), and exits.
  Responses are written by one writer thread; a sender waits for its message only while the writer makes
  progress, so a client that stops reading stdout cannot wedge the stdin reader, a worker or the shutdown
  (after EOF the writer gets a short grace period, then is abandoned; the unwritten backlog is capped).
- stdout carries protocol messages only: at start-up fd 1 is duplicated for the protocol and fd 1 /
  `sys.stdout` are pointed at stderr, so a stray print (ours or a library's) cannot corrupt the stream.
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import logging
import os
import queue
import threading
import time
import traceback
from typing import Any, BinaryIO

from . import tool_version
from .common import CallContext, Cancelled, Settings
from .errors import ToolError
from .tools import Tool, call_tool, render, ToolFailure

log = logging.getLogger("video_mcp.server")

SUPPORTED_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
LATEST = SUPPORTED_VERSIONS[0]
BATCH_VERSION = "2025-03-26"  # the only revision that allowed JSON-RPC batches

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603
NOT_INITIALIZED = -32002
SERVER_BUSY = -32000

INSTRUCTIONS = ("Deterministic facts about video files under the server's allowed roots. Every result is JSON "
                "(tig.media-result/v0) with exact PTS-based times; failures are isError with tig.error/v0. "
                "qc never reports an unmeasured check as passed.")


class _TooLarge:
    pass


TOO_LARGE = _TooLarge()


def iter_lines(f: BinaryIO, cap: int):
    """Yield raw message lines (without the newline); yield TOO_LARGE once for each line over `cap` bytes."""
    buf = bytearray()
    discarding = False
    read = getattr(f, "read1", f.read)
    while True:
        chunk = read(65536)
        if not chunk:
            break
        start = 0
        while True:
            nl = chunk.find(b"\n", start)
            if nl < 0:
                if not discarding:
                    buf += chunk[start:]
                    if len(buf) > cap:
                        buf = bytearray()
                        discarding = True
                        yield TOO_LARGE
                break
            if discarding:
                discarding = False
            else:
                buf += chunk[start:nl]
                if len(buf) > cap:
                    yield TOO_LARGE
                else:
                    yield bytes(buf)
                buf = bytearray()
            start = nl + 1
    if buf and not discarding:
        yield bytes(buf)


def _reject_constant(name: str) -> Any:
    raise ValueError(f"non-standard JSON constant {name}")


def has_lone_surrogate(obj: Any) -> bool:
    """True if any string (key or value) holds a UTF-16 surrogate, which `\\uD800`-style JSON escapes
    can produce but UTF-8 cannot encode. Iterative: no recursion limit issues."""
    stack = [obj]
    while stack:
        o = stack.pop()
        if isinstance(o, str):
            try:
                o.encode("utf-8")
            except UnicodeEncodeError:
                return True
        elif isinstance(o, dict):
            stack.extend(o.keys())
            stack.extend(o.values())
        elif isinstance(o, list):
            stack.extend(o)
    return False


def _valid_id(v: Any) -> bool:
    return (isinstance(v, str) or (isinstance(v, int) and not isinstance(v, bool))) and len(str(v)) <= 1000


def _id_key(v: Any) -> tuple[str, Any]:
    return (type(v).__name__, v)


class Server:
    def __init__(self, tools: dict[str, Tool], settings: Settings, sandbox, out_fd: int,
                 max_message_bytes: int = 4 << 20, workers: int = 4, max_pending: int = 64,
                 max_pending_bytes: int = 64 << 20) -> None:
        self.tools = tools
        self.settings = settings
        self.sandbox = sandbox
        self.out_fd = out_fd
        self.max_message_bytes = max_message_bytes
        self.pool = cf.ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="tool")
        self.write_lock = threading.Lock()
        self.state_lock = threading.Lock()
        self.inflight: dict[tuple[str, Any], CallContext] = {}
        self.cancelled: set[tuple[str, Any]] = set()
        self.version: str | None = None
        self.initialized = False
        self.max_pending = max_pending
        self.max_pending_bytes = max_pending_bytes
        self.pending_count = 0
        self.pending_bytes = 0
        self.out_broken = False
        self.closing = False
        self.shutdown_grace_s = 2.0
        self.stuck_write_s = 1.0
        self.max_queued_output_bytes = 256 << 20
        self._queued_bytes = 0
        self._write_started: float | None = None
        self._outq: queue.SimpleQueue = queue.SimpleQueue()
        self._writer = threading.Thread(target=self._write_loop, name="stdout-writer", daemon=True)
        self._writer.start()

    # ------------------------------------------------------------------ output
    def send(self, msg: Any) -> None:
        """Write one message. Never raises: an unencodable message is replaced by an INTERNAL error
        for the same id (without the offending text); a broken stdout is logged once."""
        try:
            data = (json.dumps(msg, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
        except (ValueError, TypeError, UnicodeEncodeError, RecursionError) as exc:
            log.error("a response could not be encoded (%s); sending an internal error instead", type(exc).__name__)
            ids = [m.get("id") for m in (msg if isinstance(msg, list) else [msg]) if isinstance(m, dict)]
            fallback = []
            for i in ids:
                ok_id = i if (_valid_id(i) and not has_lone_surrogate(i)) else None
                fallback.append(self.error(ok_id, INTERNAL_ERROR, "Internal error: the response could not be encoded"))
            payload: Any = fallback if isinstance(msg, list) else (fallback[0] if fallback else
                                                                   self.error(None, INTERNAL_ERROR, "Internal error"))
            data = (json.dumps(payload, ensure_ascii=True) + "\n").encode("utf-8")
        if self.out_broken:
            return
        done = threading.Event()
        with self.state_lock:
            if self._queued_bytes + len(data) > self.max_queued_output_bytes:
                # nobody reads stdout and the backlog is huge: stop queueing (memory stays bounded)
                self.out_broken = True
                log.error("more than %d bytes of responses are waiting for a reader; further responses are dropped",
                          self.max_queued_output_bytes)
                return
            self._queued_bytes += len(data)
        self._outq.put((data, done))
        # Normally wait until the message is written (ordering and back-pressure as with a direct write). Stop
        # waiting when shutting down, when stdout is broken, or when the writer has been stuck in one write for
        # a while (the client is not reading): then the caller (the stdin reader or a worker) carries on.
        while not done.is_set():
            started = self._write_started
            if self.closing or self.out_broken or (started is not None and
                                                   time.monotonic() - started > self.stuck_write_s):
                return
            done.wait(0.05)

    def _write_loop(self) -> None:
        while True:
            item = self._outq.get()
            if item is None:
                return
            data, done = item
            try:
                if self.out_broken:
                    continue
                self._write_started = time.monotonic()
                with self.write_lock:
                    view = memoryview(data)
                    while view:
                        n = os.write(self.out_fd, view)
                        view = view[n:]
            except OSError as exc:
                self.out_broken = True
                log.error("stdout is closed or broken (%s); further responses are dropped", exc)
            finally:
                self._write_started = None
                with self.state_lock:
                    self._queued_bytes -= len(data)
                done.set()

    @staticmethod
    def error(id_: Any, code: int, message: str, data: Any = None) -> dict:
        err: dict[str, Any] = {"code": code, "message": message}
        if data is not None:
            err["data"] = data
        return {"jsonrpc": "2.0", "id": id_, "error": err}

    @staticmethod
    def ok(id_: Any, result: Any) -> dict:
        return {"jsonrpc": "2.0", "id": id_, "result": result}

    # ------------------------------------------------------------------ input
    def serve(self, f: BinaryIO) -> None:
        try:
            for raw in iter_lines(f, self.max_message_bytes):
                if raw is TOO_LARGE:
                    self.send(self.error(None, INVALID_REQUEST,
                                         f"message larger than {self.max_message_bytes} bytes; discarded"))
                    continue
                try:
                    self.handle_raw(raw)
                except Exception:  # pragma: no cover - last resort: the loop must survive any message
                    log.error("unexpected error while handling a message:\n%s", traceback.format_exc())
                    self.send(self.error(None, INTERNAL_ERROR, "Internal error"))
        finally:
            self.shutdown()

    def shutdown(self) -> None:
        """stdin closed: the client is gone. Queued calls are cancelled without running, in-flight calls
        are told to cancel (their process trees are killed and no response is sent), then the writer
        gets a short grace period; a writer stuck on a full stdout pipe is abandoned (daemon thread)."""
        with self.state_lock:
            self.closing = True
            for key, ctx in self.inflight.items():
                self.cancelled.add(key)
                ctx.cancel.set()
        self.pool.shutdown(wait=True, cancel_futures=True)
        self._outq.put(None)
        self._writer.join(self.shutdown_grace_s)
        if self._writer.is_alive():
            self.out_broken = True
            log.warning("stdout is not being read; pending responses are dropped at shutdown")

    def handle_raw(self, raw: bytes) -> None:
        line = raw.strip()
        if not line:
            return
        try:
            text = line.decode("utf-8")
        except UnicodeDecodeError as exc:
            self.send(self.error(None, PARSE_ERROR, f"Parse error: message is not valid UTF-8 ({exc.reason})"))
            return
        try:
            msg = json.loads(text, parse_constant=_reject_constant)
        except (ValueError, RecursionError) as exc:
            self.send(self.error(None, PARSE_ERROR, f"Parse error: {str(exc)[:200]}"))
            return
        if has_lone_surrogate(msg):
            id_ = msg.get("id") if isinstance(msg, dict) else None
            if _valid_id(id_) and not has_lone_surrogate(id_) and "method" in msg:
                self.send(self.error(id_, INVALID_REQUEST, "Invalid Request: the message contains invalid Unicode "
                                                           "(a lone surrogate escape)"))
            else:
                self.send(self.error(None, PARSE_ERROR, "Parse error: the message contains invalid Unicode "
                                                        "(a lone surrogate escape)"))
            return
        if isinstance(msg, list):
            self.handle_batch(msg, len(raw))
            return
        resp = self.handle_message(msg, in_batch=False, size=len(raw))
        if resp is not None:
            self.send(resp)

    def _reserve(self, size: int) -> bool:
        with self.state_lock:
            if self.pending_count + 1 > self.max_pending or self.pending_bytes + size > self.max_pending_bytes:
                return False
            self.pending_count += 1
            self.pending_bytes += size
            return True

    def _release(self, size: int) -> None:
        with self.state_lock:
            self.pending_count -= 1
            self.pending_bytes -= size

    def busy(self, id_: Any) -> dict:
        return self.error(id_, SERVER_BUSY, f"Server busy: more than {self.max_pending} requests or "
                                             f"{self.max_pending_bytes} bytes pending; retry later")

    def handle_batch(self, items: list, size: int = 0) -> None:
        if self.version != BATCH_VERSION:
            self.send(self.error(None, INVALID_REQUEST,
                                 f"JSON-RPC batches are not supported in protocol version {self.version or '(not initialized)'}"))
            return
        if not items:
            self.send(self.error(None, INVALID_REQUEST, "empty batch"))
            return
        if len(items) > 100:
            self.send(self.error(None, INVALID_REQUEST, "batch larger than 100 messages"))
            return

        if not self._reserve(size):
            self.send(self.busy(None))
            return

        def run() -> None:
            out = []
            try:
                for m in items:
                    rid = m.get("id") if isinstance(m, dict) and _valid_id(m.get("id")) else None
                    try:
                        if isinstance(m, dict) and m.get("method") == "initialize":
                            r = self.error(rid, INVALID_REQUEST, "initialize must not be part of a batch")
                        else:
                            r = self.handle_message(m, in_batch=True)
                    except Exception:
                        log.error("batch item failed:\n%s", traceback.format_exc())
                        r = self.error(rid, INTERNAL_ERROR, "Internal error") if isinstance(m, dict) and "id" in m else None
                    if r is not None:
                        out.append(r)
            finally:
                self._release(size)
            if out:
                self.send(out)

        self.pool.submit(self._guarded, run)

    def _guarded(self, fn) -> None:
        try:
            fn()
        except Exception:  # pragma: no cover - last resort; logged
            log.error("unexpected error:\n%s", traceback.format_exc())

    def handle_message(self, msg: Any, in_batch: bool, size: int = 0) -> dict | None:
        """Return a response for synchronous handling, or None (notification / response sent later)."""
        if not isinstance(msg, dict):
            return self.error(None, INVALID_REQUEST, "Invalid Request: a message must be a JSON object")
        has_id = "id" in msg
        id_ = msg.get("id")
        rid = id_ if (has_id and _valid_id(id_)) else None
        if "method" not in msg:
            if ("result" in msg or "error" in msg) and has_id:
                log.info("ignoring a response message from the client (id %r)", id_)
                return None
            return self.error(rid, INVALID_REQUEST, "Invalid Request: no method")
        if msg.get("jsonrpc") != "2.0":
            return self.error(rid, INVALID_REQUEST, 'Invalid Request: jsonrpc must be "2.0"')
        method = msg.get("method")
        if not isinstance(method, str):
            return self.error(rid, INVALID_REQUEST, "Invalid Request: method must be a string")
        params = msg.get("params")
        if "params" in msg and not isinstance(params, dict):
            return self.error(rid, INVALID_PARAMS, "Invalid params: params must be an object") if has_id else None
        params = params or {}

        if not has_id:
            self.handle_notification(method, params)
            return None
        if not _valid_id(id_):
            return self.error(None, INVALID_REQUEST, "Invalid Request: id must be a string or an integer (not null)")
        if method.startswith("notifications/"):
            return self.error(id_, INVALID_REQUEST, "Invalid Request: notifications must not carry an id")

        if method == "ping":
            return self.ok(id_, {})
        if method == "initialize":
            return self.handle_initialize(id_, params)
        if self.version is None:
            return self.error(id_, NOT_INITIALIZED, "Server not initialized: send initialize first")
        if method == "tools/list":
            cur = params.get("cursor")
            if cur is not None and not isinstance(cur, str):
                return self.error(id_, INVALID_PARAMS, "Invalid params: cursor must be a string")
            return self.ok(id_, {"tools": [t.listing() for t in self.tools.values()]})
        if method == "tools/call":
            return self.handle_call(id_, params, in_batch, size)
        return self.error(id_, METHOD_NOT_FOUND, f"Method not found: {method}")

    def handle_notification(self, method: str, params: dict) -> None:
        if method == "notifications/initialized":
            self.initialized = True
        elif method == "notifications/cancelled":
            rid = params.get("requestId")
            if _valid_id(rid):
                key = _id_key(rid)
                with self.state_lock:
                    ctx = self.inflight.get(key)
                    if ctx is not None:
                        self.cancelled.add(key)
                        ctx.cancel.set()
                log.info("cancel requested for %r (%s)", rid, "in flight" if ctx else "unknown")
        else:
            log.debug("ignoring notification %s", method)

    def handle_initialize(self, id_: Any, params: dict) -> dict:
        if self.version is not None:
            return self.error(id_, INVALID_REQUEST, "Invalid Request: already initialized")
        pv = params.get("protocolVersion")
        if not isinstance(pv, str) or not pv:
            return self.error(id_, INVALID_PARAMS, "Invalid params: protocolVersion must be a string")
        caps = params.get("capabilities", {})
        if not isinstance(caps, dict):
            return self.error(id_, INVALID_PARAMS, "Invalid params: capabilities must be an object")
        self.version = pv if pv in SUPPORTED_VERSIONS else LATEST
        return self.ok(id_, {
            "protocolVersion": self.version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "video-mcp", "title": "Video analysis (deterministic)", "version": tool_version()},
            "instructions": INSTRUCTIONS,
        })

    def handle_call(self, id_: Any, params: dict, in_batch: bool, size: int = 0) -> dict | None:
        name = params.get("name")
        if not isinstance(name, str):
            return self.error(id_, INVALID_PARAMS, "Invalid params: name must be a string")
        tool = self.tools.get(name)
        if tool is None:
            return self.error(id_, INVALID_PARAMS, f"Unknown tool: {name[:100]}")
        arguments = params.get("arguments", {})
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            return self.error(id_, INVALID_PARAMS, "Invalid params: arguments must be an object")
        key = _id_key(id_)
        ctx = CallContext()
        with self.state_lock:
            if key in self.inflight:
                return self.error(id_, INVALID_REQUEST, "Invalid Request: this id is already in flight")
            self.inflight[key] = ctx
            if self.closing:  # a batch item starting during shutdown
                self.cancelled.add(key)
                ctx.cancel.set()
        if in_batch:
            return self.run_call(id_, key, tool, arguments, ctx)
        if not self._reserve(size):
            with self.state_lock:
                self.inflight.pop(key, None)
            return self.busy(id_)
        try:
            self.pool.submit(self._finish, id_, key, tool, arguments, ctx, size)
        except RuntimeError:  # pool shut down
            self._release(size)
            with self.state_lock:
                self.inflight.pop(key, None)
            return self.error(id_, INTERNAL_ERROR, "Internal error: the server is shutting down")
        return None

    def _finish(self, id_, key, tool, arguments, ctx, size) -> None:
        """Exactly one response per request id, whatever happens (except a client cancellation)."""
        try:
            resp = self.run_call(id_, key, tool, arguments, ctx)
        except Exception:
            log.error("tool call failed unexpectedly:\n%s", traceback.format_exc())
            resp = self.error(id_, INTERNAL_ERROR, "Internal error")
        finally:
            self._release(size)
        if resp is not None:
            self.send(resp)

    def run_call(self, id_, key, tool: Tool, arguments: dict, ctx: CallContext) -> dict | None:
        try:
            try:
                result = call_tool(tool, self.settings, self.sandbox, arguments, ctx)
            except Cancelled:
                result = None
            except Exception as exc:
                log.error("tool %s failed unexpectedly:\n%s", tool.name, traceback.format_exc())
                err = ToolError("INTERNAL", f"unexpected error in {tool.name}: {type(exc).__name__}: {exc}")
                result = render(ToolFailure(err.to_obj(tool.name)), tool.name, self.settings)
        finally:
            with self.state_lock:
                self.inflight.pop(key, None)
                was_cancelled = key in self.cancelled
                self.cancelled.discard(key)
        if was_cancelled or result is None:
            log.info("request %r cancelled; no response sent", id_)
            return None
        return self.ok(id_, result)
