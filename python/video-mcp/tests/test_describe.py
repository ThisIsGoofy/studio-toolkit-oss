"""describe_frames: disabled by default; plan -> approve -> budget gate against a fake local
OpenAI-compatible server (http.server on 127.0.0.1 in a thread). No network beyond loopback."""
from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from conftest import child_env
from mcp_client import Client, assert_protocol_only, text_json

pytestmark = pytest.mark.needs_ffmpeg


class FakeModel:
    """Answers chat completions with an empty `content` and the text in `reasoning_content`."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                n = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(n).decode("utf-8"))
                outer.requests.append({"path": self.path, "body": body})
                out = json.dumps({"id": "x", "object": "chat.completion", "model": body.get("model"),
                                  "choices": [{"index": 0, "finish_reason": "stop",
                                               "message": {"role": "assistant", "content": "",
                                                           "reasoning_content": "A grey test picture."}}],
                                  "usage": {"prompt_tokens": 10, "completion_tokens": 5}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def log_message(self, *a):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/v1"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def fake():
    f = FakeModel()
    yield f
    f.close()


def approve(approvals, plan_hash: str, budget: int) -> str:
    r = subprocess.run([sys.executable, "-m", "video_mcp", "approve", plan_hash, "--budget-images", str(budget),
                        "--approvals", str(approvals)], capture_output=True, env=child_env())
    assert r.returncode == 0, r.stderr
    return r.stdout.decode().strip()


def canonical_hash(plan: dict) -> str:
    raw = json.dumps(plan, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def test_describe_disabled_by_default(media, fake):
    for extra in ([], ["--model-url", fake.url], ["--model-name", "m"]):
        with Client(["--root", str(media["root"]), *extra]) as c:
            c.initialize()
            names = [t["name"] for t in c.request("tools/list")["result"]["tools"]]
            assert "describe_frames" in names
            for mode in ("plan", "run"):
                res = c.call("describe_frames", {"path": "segments.mkv", "mode": mode, "times": [1.0],
                                                 "approval_token": "x"})
                assert res["isError"] is True
                e = text_json(res)
                assert e["code"] == "DEPENDENCY_MISSING" and "disabled" in e["message"]
    assert fake.requests == []


def test_describe_gate(media, fake, tmp_path):
    human = tmp_path / "human"
    human.mkdir()
    approvals = human / "approvals.jsonl"
    approvals.write_text("")
    out = tmp_path / "out"
    args = ["--root", str(media["root"]), "--out", str(out), "--model-url", fake.url, "--model-name", "fake-vlm",
            "--approvals", str(approvals)]
    req = {"path": "segments.mkv", "times": [3.5], "width": 128, "prompt": "What is shown?"}
    with Client(args) as c:
        c.initialize()
        plan_res = c.call("describe_frames", {**req, "mode": "plan"})
        assert plan_res["isError"] is False
        p = text_json(plan_res)
        plan, ph = p["plan"], p["plan_hash"]
        # plan_hash binds the canonical plan JSON
        assert ph == canonical_hash(plan)
        assert plan["image_count"] == 1 and plan["frame_times"] == [3.5]
        assert plan["model"] == {"url": fake.url, "name": "fake-vlm"}
        assert plan["input"]["sha256"] and plan["estimated_tokens"]["input"] > 0
        # planning again is deterministic
        assert text_json(c.call("describe_frames", {**req, "mode": "plan"}))["plan_hash"] == ph

        # no token / unknown token -> refused, model never called
        for extra in ({}, {"approval_token": "0" * 32}):
            res = c.call("describe_frames", {**req, "mode": "run", **extra})
            assert res["isError"] is True
        assert fake.requests == []

        token = approve(approvals, ph, 2)
        os.chmod(approvals, stat.S_IREAD)  # read-only: the server must never need to write it
        before = approvals.read_bytes()
        run = {**req, "mode": "run", "approval_token": token}

        r1 = c.call("describe_frames", run)
        assert r1["isError"] is False, r1
        d1 = text_json(r1)
        assert d1["answer"] == "A grey test picture." and d1["answer_field"] == "reasoning_content"
        assert d1["budget_remaining"] == 1 and d1["plan_hash"] == ph
        assert len(fake.requests) == 1
        body = fake.requests[0]["body"]
        assert fake.requests[0]["path"] == "/v1/chat/completions" and body["model"] == "fake-vlm"
        parts = body["messages"][0]["content"]
        assert parts[0] == {"type": "text", "text": "What is shown?"}
        assert parts[1]["image_url"]["url"].startswith("data:image/png;base64,")

        assert c.call("describe_frames", run)["isError"] is False
        # budget exhausted
        r3 = c.call("describe_frames", run)
        assert r3["isError"] is True and "budget" in text_json(r3)["message"]
        assert len(fake.requests) == 2

        # a different plan (prompt changed) with the same token -> hash mismatch, refused
        r4 = c.call("describe_frames", {**run, "prompt": "Something else"})
        assert r4["isError"] is True and "plan hash" in text_json(r4)["message"]
        assert len(fake.requests) == 2

        # the approvals file was never written; the ledger is a valid chain in the out dir
        assert approvals.read_bytes() == before
        ledger = out / "describe-ledger.jsonl"
        lines = ledger.read_bytes().splitlines()
        assert len(lines) == 2
        prev = "0" * 64
        for raw in lines:
            e = json.loads(raw)
            assert e["prev"] == prev and e["images"] == 1 and e["plan_hash"] == ph
            assert token not in raw.decode()  # only the token's hash is stored
            prev = hashlib.sha256(raw).hexdigest()
        assert c.close() == 0
    assert_protocol_only(c.lines)
    os.chmod(approvals, stat.S_IREAD | stat.S_IWRITE)


def _setup(media, fake, tmp_path, budget=5):
    human = tmp_path / "human"
    human.mkdir()
    approvals = human / "approvals.jsonl"
    approvals.write_text("")
    out = tmp_path / "out"
    args = ["--root", str(media["root"]), "--out", str(out), "--model-url", fake.url, "--model-name", "m",
            "--approvals", str(approvals)]
    req = {"path": "segments.mkv", "times": [0.5], "width": 64}
    return approvals, out, args, req


def test_describe_approval_file_edited_mid_run(media, fake, tmp_path):
    approvals, out, args, req = _setup(media, fake, tmp_path)
    with Client(args) as c:
        c.initialize()
        ph = text_json(c.call("describe_frames", {**req, "mode": "plan"}))["plan_hash"]
        token = approve(approvals, ph, 5)
        run = {**req, "mode": "run", "approval_token": token}
        assert c.call("describe_frames", run)["isError"] is False
        # the human edits the approved hash: the server re-reads the file on every run
        txt = approvals.read_text()
        approvals.write_text(txt.replace(ph, "f" * 64))
        r = c.call("describe_frames", run)
        assert r["isError"] is True and "plan hash" in text_json(r)["message"]
        # the human revokes it (removes the line)
        approvals.write_text("")
        r = c.call("describe_frames", run)
        assert r["isError"] is True and "revoked" in text_json(r)["message"]
        # garbage in the approvals file -> fail closed
        approvals.write_text(txt + "not json\n")
        assert c.call("describe_frames", run)["isError"] is True
        approvals.write_text(txt)
        assert c.call("describe_frames", run)["isError"] is False
        assert len(fake.requests) == 2


def test_describe_ledger_tampering(media, fake, tmp_path):
    approvals, out, args, req = _setup(media, fake, tmp_path)
    with Client(args) as c:
        c.initialize()
        ph = text_json(c.call("describe_frames", {**req, "mode": "plan"}))["plan_hash"]
        token = approve(approvals, ph, 10)
        run = {**req, "mode": "run", "approval_token": token}
        assert c.call("describe_frames", run)["isError"] is False
        assert c.call("describe_frames", run)["isError"] is False
        ledger = out / "describe-ledger.jsonl"
        good = ledger.read_bytes()
        # lowering a spent count breaks the chain
        ledger.write_bytes(good.replace(b'"images":1', b'"images":0', 1))
        r = c.call("describe_frames", run)
        assert r["isError"] is True and text_json(r)["code"] == "EVIDENCE_TAMPERED"
        # dropping the last line (a consistent but shorter chain) is caught: the server remembers what it wrote
        ledger.write_bytes(good.splitlines(keepends=True)[0])
        assert text_json(c.call("describe_frames", run))["code"] == "EVIDENCE_TAMPERED"
        # deleting the ledger is caught too
        ledger.unlink()
        assert text_json(c.call("describe_frames", run))["code"] == "EVIDENCE_TAMPERED"
        ledger.write_bytes(good)
        assert c.call("describe_frames", run)["isError"] is False
        assert len(fake.requests) == 3


def test_describe_refuses_non_loopback_and_unsafe_config(media, fake, tmp_path):
    for url in ("http://example.com/v1", "http://192.0.2.1:9/v1", "http://user:pw@127.0.0.1:1/v1",
                "ftp://127.0.0.1/v1", "http://localhost.example.com/v1"):
        with Client(["--root", str(media["root"]), "--model-url", url, "--model-name", "m"]) as c:
            c.initialize()
            for mode in ("plan", "run"):
                res = c.call("describe_frames", {"path": "segments.mkv", "mode": mode, "times": [1.0],
                                                 "approval_token": "x"})
                assert res["isError"] is True
                assert text_json(res)["code"] in ("OUTPUT_UNSAFE", "ARGUMENT_INVALID"), url
    # an approvals file inside the server's own output directory is refused
    out = tmp_path / "out"
    out.mkdir()
    inside = out / "approvals.jsonl"
    inside.write_text("")
    with Client(["--root", str(media["root"]), "--out", str(out), "--model-url", fake.url, "--model-name", "m",
                 "--approvals", str(inside)]) as c:
        c.initialize()
        ph = text_json(c.call("describe_frames", {"path": "segments.mkv", "mode": "plan", "times": [1.0]}))["plan_hash"]
        token = approve(inside, ph, 1)
        res = c.call("describe_frames", {"path": "segments.mkv", "mode": "run", "times": [1.0], "approval_token": token})
        assert res["isError"] is True and "write scope" in text_json(res)["message"]
        assert text_json(res)["code"] == "ARGUMENT_INVALID"  # an input file, not an output (DX item 11)
    assert fake.requests == []


def test_approve_cli_validation(tmp_path):
    for argv in (["approve", "abc", "--budget-images", "1", "--approvals", str(tmp_path / "a")],
                 ["approve", "a" * 64, "--budget-images", "0", "--approvals", str(tmp_path / "a")],
                 ["approve", "a" * 64, "--budget-images", "1", "--approvals", str(tmp_path / "no" / "a")]):
        r = subprocess.run([sys.executable, "-m", "video_mcp", *argv], capture_output=True, env=child_env())
        assert r.returncode == 2
