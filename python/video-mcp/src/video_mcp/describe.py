"""`describe_frames`: optional, local-only model description behind a plan -> approve -> budget gate.

- Disabled unless the server was started with both `--model-url` and `--model-name`.
- Only loopback hosts (127.0.0.0/8, ::1, or `localhost` resolving only to loopback) are accepted;
  the connection goes to the checked IP literal, with no proxy and no redirects.
- `mode: "plan"` returns the plan and `plan_hash` = SHA-256 of the plan's canonical JSON
  (sorted keys, no whitespace, UTF-8). The plan binds the input's SHA-256, the frame times, width,
  prompt, token limit and model.
- `mode: "run"` needs `approval_token`. The token is looked up in the approvals file (`--approvals`),
  written by a human with `python -m video_mcp approve <plan_hash> --budget-images N --approvals FILE`.
  The server only ever reads that file, and refuses to use one inside its own output directory.
- Images spent are appended to a hash-chained ledger (`--ledger`, default `<out>/describe-ledger.jsonl`)
  **before** the model is called. A broken chain, or a ledger that lost entries this server wrote,
  refuses every run (fail closed).
"""
from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import hmac
import http.client
import ipaddress
import json
import math
import os
import shutil
import socket
import sys
import threading
import time
import urllib.parse
from typing import Any

from .common import CallContext, Settings
from .errors import ToolError
from .mediacore import MediaCoreError, run_media_core

PLAN_SCHEMA = "tig.video-mcp-describe-plan/v0"
APPROVAL_SCHEMA = "tig.video-mcp-approval/v0"
LEDGER_SCHEMA = "tig.video-mcp-ledger/v0"
SPEND_SCHEMA = "tig.video-mcp-spend/v0"
LOCK_TIMEOUT_S = 60.0
GENESIS = "0" * 64
MAX_APPROVALS_BYTES = 1 << 20
MAX_LEDGER_BYTES = 16 << 20
MAX_RESPONSE_BYTES = 8 << 20
TOKENS_PER_PIXEL_DIVISOR = 750  # estimate only: ceil(w*h/750) tokens per image


def canonical(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def plan_hash(plan: dict) -> str:
    return hashlib.sha256(canonical(plan)).hexdigest()


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------------- endpoint checks
def check_loopback_url(url: str) -> tuple[str, str, int, str]:
    """Return (scheme, ip_literal, port, base_path) or raise ToolError for anything not loopback."""
    try:
        u = urllib.parse.urlsplit(url)
    except ValueError as exc:
        raise ToolError("ARGUMENT_INVALID", f"--model-url is not a URL: {exc}")
    if u.scheme not in ("http", "https"):
        raise ToolError("ARGUMENT_INVALID", "--model-url must be http:// or https://")
    if u.username or u.password:
        raise ToolError("ARGUMENT_INVALID", "--model-url must not carry credentials")
    host = u.hostname or ""
    try:
        port = u.port or (443 if u.scheme == "https" else 80)
    except ValueError:
        raise ToolError("ARGUMENT_INVALID", "--model-url has an invalid port")
    ips: list[str] = []
    try:
        ip = ipaddress.ip_address(host)
        ips = [str(ip)]
    except ValueError:
        if host.lower() != "localhost":
            raise ToolError("OUTPUT_UNSAFE", f"model host {host!r} is not loopback; only local models are allowed in v0",
                            {"host": host})
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise ToolError("DEPENDENCY_MISSING", f"cannot resolve {host}: {exc}")
        ips = [i[4][0] for i in infos]
    if not ips or not all(ipaddress.ip_address(i.split("%", 1)[0]).is_loopback for i in ips):
        raise ToolError("OUTPUT_UNSAFE", f"model host {host!r} is not loopback; only local models are allowed in v0",
                        {"host": host, "resolved": ips})
    return u.scheme, ips[0], port, u.path.rstrip("/")


class Describer:
    def __init__(self, settings: Settings, sandbox, model_url: str | None, model_name: str | None,
                 approvals: str | None, ledger: str | None) -> None:
        self.settings = settings
        self.sandbox = sandbox
        self.model_url = model_url
        self.model_name = model_name
        self.approvals = os.path.realpath(approvals) if approvals else None
        self.ledger = os.path.realpath(ledger) if ledger else os.path.join(sandbox.out, "describe-ledger.jsonl")
        self.max_images = int(settings.extra.get("describe_max_images", 16))
        self.model_timeout = float(settings.extra.get("model_timeout", 120.0))
        self._lock = threading.Lock()
        self._written: list[str] = []   # hashes of ledger lines this server appended
        self._chain_hashes: set[str] = set()
        self.disabled_reason = self._why_disabled()

    # ------------------------------------------------------------------ status
    def _why_disabled(self) -> str | None:
        if not self.model_url or not self.model_name:
            return "describe_frames is disabled: start the server with both --model-url and --model-name"
        return None

    def _gate_ready(self) -> None:
        if self.disabled_reason:
            raise ToolError("DEPENDENCY_MISSING", self.disabled_reason)
        check_loopback_url(self.model_url or "")

    def _approvals_ready(self) -> str:
        if not self.approvals:
            raise ToolError("ARGUMENT_INVALID", "runs need an approvals file: start the server with --approvals FILE")
        if self.sandbox.is_inside_out(self.approvals):
            raise ToolError("ARGUMENT_INVALID", "the approvals file is inside the server's output directory; "
                                             "it must live outside the server's write scope")
        if os.path.normcase(self.approvals) == os.path.normcase(os.path.realpath(self.ledger)):
            raise ToolError("ARGUMENT_INVALID", "the approvals file and the ledger must be different files")
        return self.approvals

    # ------------------------------------------------------------------ plan
    def build_plan(self, vi, args: dict, ctx: CallContext) -> dict:
        real = vi.path
        _, probe = _mc(self.settings, "probe", [real, "--no-hash"], ctx)
        pr = probe["result"]
        vs = next((s for s in pr.get("streams", []) if s.get("type") == "video" and not s.get("attached_pic")), None)
        if vs is None:
            raise ToolError("INPUT_NO_STREAM", "the input has no video stream")
        width = int(args["width"])
        src_w, src_h = vs.get("width") or 0, vs.get("height") or 0
        if src_w <= 0 or src_h <= 0:
            raise ToolError("INPUT_UNSUPPORTED", "the video stream has no frame size")
        height = max(1, round(src_h * width / src_w))
        if args.get("times") is not None and args.get("every") is not None:
            raise ToolError("ARGUMENT_INVALID", "give either times or every, not both")
        if args.get("times") is not None:
            times = [float(t) for t in args["times"]]
        elif args.get("every") is not None:
            every = float(args["every"])
            start = vs.get("start_time") or 0.0
            dur = vs.get("duration") or pr.get("duration") or 0.0
            q = dur / every if every > 0 else math.inf
            if not math.isfinite(q) or q + 1 > self.max_images:
                raise ToolError("ARGUMENT_INVALID", f"every={every!r} needs more than {self.max_images} images "
                                                    f"(the limit per plan)")
            n = int(math.floor(q + 1e-9)) + 1
            times = [start + k * every for k in range(n) if k * every < dur]
            if not times:
                times = [start]
        else:
            raise ToolError("ARGUMENT_INVALID", "give times or every")
        if len(times) > self.max_images:
            raise ToolError("ARGUMENT_INVALID", f"{len(times)} images requested; the limit per plan is {self.max_images}")
        per_image = math.ceil(width * height / TOKENS_PER_PIXEL_DIVISOR)
        prompt = args["prompt"]
        est_in = per_image * len(times) + math.ceil(len(prompt) / 4) + 16
        return {
            "schema": PLAN_SCHEMA,
            "input": {"path": self.sandbox.relative_to_root(real), "sha256": vi.sha256(ctx.cancel),
                      "size": vi.size},
            "frame_times": times,
            "image_count": len(times),
            "image_size": [width, height],
            "prompt": prompt,
            "max_tokens": int(args["max_tokens"]),
            "model": {"url": self.model_url, "name": self.model_name},
            "estimated_tokens": {"input": est_in, "output_max": int(args["max_tokens"]),
                                 "method": f"ceil(w*h/{TOKENS_PER_PIXEL_DIVISOR}) per image + prompt chars/4 (estimate)"},
        }

    # ------------------------------------------------------------------ approvals / ledger
    def _read_approval(self, token: str) -> dict:
        path = self._approvals_ready()
        try:
            with open(path, "rb") as f:  # read-only: the server never writes this file
                data = f.read(MAX_APPROVALS_BYTES + 1)
        except FileNotFoundError:
            raise ToolError("ARGUMENT_INVALID", "the approvals file does not exist")
        except OSError as exc:
            raise ToolError("INPUT_UNREADABLE", f"cannot read the approvals file: {exc.strerror or exc}")
        if len(data) > MAX_APPROVALS_BYTES:
            raise ToolError("RESOURCE_LIMIT", "the approvals file is larger than 1 MiB")
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise ToolError("ARGUMENT_INVALID", "the approvals file is not UTF-8; refusing")
        found = None
        for n, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            try:
                e = json.loads(line)
            except ValueError:
                raise ToolError("ARGUMENT_INVALID", f"approvals file line {n} is not JSON; refusing")
            if not isinstance(e, dict) or e.get("schema") != APPROVAL_SCHEMA:
                raise ToolError("ARGUMENT_INVALID", f"approvals file line {n} is not an approval; refusing")
            t = e.get("token")
            if isinstance(t, str) and hmac.compare_digest(t.encode(), token.encode()):
                found = e
        if found is None:
            raise ToolError("ARGUMENT_INVALID", "approval_token is not in the approvals file (unknown or revoked)")
        b = found.get("budget_images")
        if not isinstance(b, int) or isinstance(b, bool) or b < 0 or not isinstance(found.get("plan_hash"), str):
            raise ToolError("ARGUMENT_INVALID", "the approval entry is malformed; refusing")
        return found

    def _read_ledger(self) -> tuple[list[dict], str]:
        """Verify the hash chain; return (entries, hash of the last line)."""
        if not os.path.exists(self.ledger):
            if self._written:
                raise ToolError("EVIDENCE_TAMPERED", "the budget ledger was deleted while the server was running; refusing")
            self._chain_hashes = set()
            return [], GENESIS
        try:
            with open(self.ledger, "rb") as f:
                data = f.read(MAX_LEDGER_BYTES + 1)
        except OSError as exc:
            raise ToolError("INPUT_UNREADABLE", f"cannot read the ledger: {exc.strerror or exc}")
        if len(data) > MAX_LEDGER_BYTES:
            raise ToolError("RESOURCE_LIMIT", "the ledger is larger than 16 MiB")
        prev = GENESIS
        entries: list[dict] = []
        hashes: set[str] = set()
        lines = data.split(b"\n")
        if lines and lines[-1] == b"":
            lines.pop()
        for n, raw in enumerate(lines, 1):
            try:
                e = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise ToolError("EVIDENCE_TAMPERED", f"ledger line {n} is not valid JSON; refusing")
            if not isinstance(e, dict) or e.get("schema") != LEDGER_SCHEMA or e.get("prev") != prev \
                    or e.get("seq") != n or not isinstance(e.get("images"), int):
                raise ToolError("EVIDENCE_TAMPERED", f"ledger chain broken at line {n}; refusing")
            prev = hashlib.sha256(raw).hexdigest()
            hashes.add(prev)
            entries.append(e)
        self._chain_hashes = hashes
        missing = [h for h in self._written if h not in hashes]
        if missing:
            raise ToolError("EVIDENCE_TAMPERED", "the ledger lost entries this server wrote; refusing")
        return entries, prev

    # ------------------------------------------------------------------ spend record (approvals sidecar)
    @property
    def spend_path(self) -> str:
        return (self.approvals or "") + ".spent.jsonl"

    def _read_spend(self) -> list[dict]:
        p = self.spend_path
        if not os.path.exists(p):
            return []
        try:
            with open(p, "rb") as f:
                data = f.read(MAX_LEDGER_BYTES + 1)
        except OSError as exc:
            raise ToolError("INPUT_UNREADABLE", f"cannot read the spend record: {exc.strerror or exc}")
        out = []
        for n, raw in enumerate(data.splitlines(), 1):
            if not raw.strip():
                continue
            try:
                e = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise ToolError("EVIDENCE_TAMPERED", f"spend record line {n} is not valid JSON; refusing")
            if not isinstance(e, dict) or e.get("schema") != SPEND_SCHEMA or not isinstance(e.get("images"), int):
                raise ToolError("EVIDENCE_TAMPERED", f"spend record line {n} is malformed; refusing")
            out.append(e)
        return out

    def _append_spend(self, entry: dict) -> None:
        try:
            fd = os.open(self.spend_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
            try:
                os.write(fd, canonical(entry) + b"\n")
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError as exc:
            raise ToolError("OUTPUT_UNSAFE", f"cannot write the spend record next to the approvals file: "
                                             f"{exc.strerror or exc}")

    def _append_ledger(self, entry: dict) -> str:
        raw = canonical(entry)
        os.makedirs(os.path.dirname(self.ledger) or ".", exist_ok=True)
        try:
            fd = os.open(self.ledger, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
            try:
                os.write(fd, raw + b"\n")
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError as exc:
            raise ToolError("OUTPUT_UNSAFE", f"cannot write the ledger: {exc.strerror or exc}")
        h = hashlib.sha256(raw).hexdigest()
        self._written.append(h)
        return h

    # ------------------------------------------------------------------ the tool
    def __call__(self, settings: Settings, sandbox, args: dict, ctx: CallContext) -> dict:
        self._gate_ready()
        with sandbox.open_input(args.get("path")) as vi:
            return self._run(settings, sandbox, vi, args, ctx)

    def _run(self, settings: Settings, sandbox, vi, args: dict, ctx: CallContext) -> dict:
        real = vi.path
        plan = self.build_plan(vi, args, ctx)
        ph = plan_hash(plan)
        if args["mode"] == "plan":
            return {"schema": "tig.video-mcp-describe/v0", "mode": "plan", "plan": plan, "plan_hash": ph,
                    "approve_with": f"python -m video_mcp approve {ph} --budget-images {plan['image_count']} --approvals <FILE>"}
        token = args.get("approval_token")
        if not isinstance(token, str) or not token:
            raise ToolError("ARGUMENT_INVALID", "mode run needs approval_token")
        token_id = hashlib.sha256(token.encode()).hexdigest()
        ledger_id = os.path.normcase(os.path.realpath(self.ledger))
        try:
            os.makedirs(os.path.dirname(self.ledger) or ".", exist_ok=True)
        except OSError as exc:
            raise ToolError("OUTPUT_UNSAFE", f"cannot create the ledger folder: {exc.strerror or exc}")
        # in-process lock + OS locks (approvals, then ledger): several servers cannot overspend
        with self._lock, FileLock(self._approvals_ready() + ".lock"), FileLock(self.ledger + ".lock"):
            approval = self._read_approval(token)
            if not hmac.compare_digest(approval["plan_hash"], ph):
                raise ToolError("ARGUMENT_INVALID", "the plan hash differs from the approved plan; refusing",
                                {"plan_hash": ph, "approved_plan_hash": approval["plan_hash"]})
            entries, prev = self._read_ledger()
            spend = self._read_spend()
            ledger_hashes = set(self._chain_hashes)
            lost = [e for e in spend if e.get("ledger") == ledger_id and e.get("ledger_line_sha256") not in ledger_hashes]
            if lost:
                raise ToolError("EVIDENCE_TAMPERED", "the ledger lost entries recorded in the spend record next to the "
                                                     "approvals file (deleted or rolled back?); refusing")
            spent_ledger = sum(e["images"] for e in entries if e.get("token_sha256") == token_id)
            spent_record = sum(e["images"] for e in spend if e.get("token_sha256") == token_id)
            spent = max(spent_ledger, spent_record)
            remaining = approval["budget_images"] - spent
            if plan["image_count"] > remaining:
                raise ToolError("RESOURCE_LIMIT", "the approved image budget is exhausted; refusing",
                                {"budget_images": approval["budget_images"], "spent": spent,
                                 "needed": plan["image_count"]})
            line_hash = self._append_ledger({"schema": LEDGER_SCHEMA, "seq": len(entries) + 1, "prev": prev,
                                             "time": _now(), "token_sha256": token_id, "plan_hash": ph,
                                             "images": plan["image_count"]})
            self._append_spend({"schema": SPEND_SCHEMA, "time": _now(), "token_sha256": token_id,
                                "images": plan["image_count"], "ledger": ledger_id, "ledger_line_sha256": line_hash})
        # frames for the plan's exact times
        out_dir = sandbox.new_out_dir("describe")
        ok = False
        try:
            times = ",".join(repr(t) for t in plan["frame_times"])
            _, fr = _mc(settings, "frames", [real, "--no-hash", "--times", times, "--out", out_dir,
                                              "--width", str(plan["image_size"][0])], ctx)
            vi.verify()
            images = []
            frames = []
            for f in fr["result"].get("frames", []):
                name = f.get("file")
                frames.append({"requested": f.get("requested"), "t": f.get("t"), "file": name})
                if not name or os.path.basename(name) != name:
                    continue
                with open(os.path.join(out_dir, name), "rb") as fh:
                    images.append(base64.b64encode(fh.read()).decode("ascii"))
            if not images:
                raise ToolError("INPUT_NO_STREAM", "no frame exists at the planned times", {"frames": frames})
            ok = True
        finally:
            if not ok:
                shutil.rmtree(out_dir, ignore_errors=True)
        answer, field, usage = self._call_model(plan, images, ctx)
        return {"schema": "tig.video-mcp-describe/v0", "mode": "run", "plan_hash": ph,
                "model": plan["model"], "answer": answer, "answer_field": field,
                "model_output_untrusted": True, "usage": usage, "frames": frames,
                "images_charged": plan["image_count"], "budget_images": approval["budget_images"],
                "budget_remaining": remaining - plan["image_count"], "out_dir": out_dir}

    def _call_model(self, plan: dict, images: list[str], ctx: CallContext) -> tuple[str, str, Any]:
        scheme, ip, port, base = check_loopback_url(self.model_url or "")
        content: list[dict] = [{"type": "text", "text": plan["prompt"]}]
        for b64 in images:
            content.append({"type": "image_url", "image_url": {"url": "data:image/png;base64," + b64}})
        body = json.dumps({"model": self.model_name, "messages": [{"role": "user", "content": content}],
                           "max_tokens": plan["max_tokens"], "temperature": 0, "stream": False}).encode("utf-8")
        host = f"[{ip}]" if ":" in ip else ip
        conn_cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
        conn = conn_cls(ip, port, timeout=self.model_timeout)
        try:
            conn.request("POST", base + "/chat/completions", body=body,
                         headers={"Content-Type": "application/json", "Host": f"{host}:{port}"})
            resp = conn.getresponse()
            data = resp.read(MAX_RESPONSE_BYTES + 1)
        except (OSError, http.client.HTTPException) as exc:
            raise ToolError("DEPENDENCY_MISSING", f"the local model endpoint failed: {exc}")
        finally:
            conn.close()
        if len(data) > MAX_RESPONSE_BYTES:
            raise ToolError("RESOURCE_LIMIT", "the model response is larger than 8 MiB")
        if resp.status != 200:
            raise ToolError("DEPENDENCY_MISSING", f"the local model endpoint answered HTTP {resp.status}",
                            {"body_head": data[:300].decode("utf-8", errors="replace")})
        try:
            obj = json.loads(data.decode("utf-8"))
            msg = obj["choices"][0]["message"]
        except (ValueError, UnicodeDecodeError, KeyError, IndexError, TypeError):
            raise ToolError("DEPENDENCY_MISSING", "the model response is not an OpenAI-compatible chat completion")

        def text_of(v: Any) -> str:
            if isinstance(v, str):
                return v
            if isinstance(v, list):
                return "".join(p.get("text", "") for p in v if isinstance(p, dict) and isinstance(p.get("text"), str))
            return ""

        content_text = text_of(msg.get("content"))
        if content_text.strip():
            return content_text, "content", obj.get("usage")
        reasoning = text_of(msg.get("reasoning_content"))
        if reasoning.strip():
            return reasoning, "reasoning_content", obj.get("usage")
        raise ToolError("DEPENDENCY_MISSING", "the model returned neither content nor reasoning_content")


class FileLock:
    """An exclusive OS lock on `path` (created if missing): msvcrt.locking on Windows, fcntl.flock elsewhere."""

    def __init__(self, path: str, timeout: float = LOCK_TIMEOUT_S) -> None:
        self.path = path
        self.timeout = timeout
        self.fd = -1

    def __enter__(self) -> "FileLock":
        try:
            self.fd = os.open(self.path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
        except OSError as exc:
            raise ToolError("OUTPUT_UNSAFE", f"cannot create the lock file {self.path}: {exc.strerror or exc}")
        deadline = time.monotonic() + self.timeout
        while True:
            try:
                if sys.platform == "win32":
                    import msvcrt
                    os.lseek(self.fd, 0, os.SEEK_SET)
                    msvcrt.locking(self.fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except OSError:
                if time.monotonic() > deadline:
                    os.close(self.fd)
                    self.fd = -1
                    raise ToolError("RESOURCE_LIMIT", f"the lock {self.path} stayed busy for {self.timeout} s")
                time.sleep(0.02)

    def __exit__(self, *exc) -> None:
        try:
            if sys.platform == "win32":
                import msvcrt
                os.lseek(self.fd, 0, os.SEEK_SET)
                msvcrt.locking(self.fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fd, fcntl.LOCK_UN)
        finally:
            os.close(self.fd)
            self.fd = -1


def _mc(settings: Settings, cmd: str, args: list[str], ctx: CallContext) -> tuple[int, dict]:
    try:
        return run_media_core(settings, cmd, args, ctx)
    except MediaCoreError as e:
        o = e.obj
        raise ToolError(o.get("code", "INTERNAL"), f"media-core {cmd}: {o.get('message')}",
                        {"media_core_error": o}, exit_code=o.get("exit_code"))


def approve_main(argv: list[str]) -> int:
    """`python -m video_mcp approve <plan_hash> --budget-images N --approvals FILE` (run by a human)."""
    import argparse
    import secrets

    ap = argparse.ArgumentParser(prog="python -m video_mcp approve",
                                 description="Approve a describe_frames plan: append an approval to FILE and print its token.")
    ap.add_argument("plan_hash", help="the plan_hash returned by describe_frames mode=plan")
    ap.add_argument("--budget-images", type=int, required=True, help="images this approval may spend in total")
    ap.add_argument("--approvals", required=True, help="the approvals file the server reads (--approvals)")
    ap.add_argument("--note", default="", help="optional note stored with the approval")
    a = ap.parse_args(argv)
    h = a.plan_hash.lower()
    if len(h) != 64 or any(c not in "0123456789abcdef" for c in h):
        ap.error("plan_hash must be 64 hex characters")
    if a.budget_images < 1:
        ap.error("--budget-images must be >= 1")
    parent = os.path.dirname(os.path.abspath(a.approvals))
    if not os.path.isdir(parent):
        ap.error(f"the folder of --approvals does not exist: {parent}")
    token = secrets.token_hex(16)
    entry = {"schema": APPROVAL_SCHEMA, "plan_hash": h, "budget_images": a.budget_images, "token": token,
             "created": _now(), "note": a.note}
    with open(a.approvals, "ab") as f:
        f.write(json.dumps(entry, sort_keys=True, ensure_ascii=False).encode("utf-8") + b"\n")
    print(token)
    return 0
