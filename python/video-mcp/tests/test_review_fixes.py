"""Regression tests for the independent review's defects (one or more per fix, numbered as in
an internal stream report, not published "Review fixes")."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from conftest import child_env, ffmpeg_path
from mcp_client import Client, assert_protocol_only, text_json

FFMPEG = pytest.mark.needs_ffmpeg


@pytest.fixture(scope="module")
def damaged(tmp_path_factory):
    import gen
    ff = ffmpeg_path()
    if not ff:
        pytest.skip("ffmpeg not found")
    return gen.make_damaged(ff, tmp_path_factory.mktemp("damaged"))


def _ok(res: dict) -> dict:
    assert res["isError"] is False, res["content"][0]["text"][:2000]
    return text_json(res)


def _err(res: dict) -> dict:
    assert res["isError"] is True, res["content"][0]["text"][:2000]
    return text_json(res)


# ---------------------------------------------------------------------- fix 0: fresh checkout
def test_fix0_conftest_creates_generated_dir(tmp_path, monkeypatch):
    import conftest
    target = tmp_path / "a" / "b" / "_generated"
    monkeypatch.setattr(conftest, "GEN", target)

    class Opt:
        basetemp = None

    class Cfg:
        option = Opt()

    conftest.pytest_configure(Cfg())
    assert target.is_dir() and Cfg.option.basetemp == str(target / "tmp")


# ---------------------------------------------------------------------- fix 1/2: surrogates, send
def test_fix1_lone_surrogates_rejected_server_survives(tmp_path):
    with Client(["--root", str(tmp_path)]) as c:
        c.initialize()
        # a lone surrogate in the id: parse error with id null
        c.send_raw(b'{"jsonrpc":"2.0","id":"\\ud800","method":"ping"}\n')
        r = c.recv()
        assert r["error"]["code"] == -32700 and r["id"] is None
        # a lone surrogate in params with a usable id: invalid request for that id
        c.send_raw(b'{"jsonrpc":"2.0","id":7,"method":"tools/call","params":{"name":"probe",'
                   b'"arguments":{"path":"\\udfff.mp4"}}}\n')
        r = c.recv()
        assert r["id"] == 7 and r["error"]["code"] == -32600
        # in a method name and an object key, and in a notification
        c.send_raw(b'{"jsonrpc":"2.0","id":8,"method":"\\ud83d"}\n')
        assert c.recv()["error"]["code"] in (-32600, -32700)
        c.send_raw(b'{"jsonrpc":"2.0","method":"notifications/x","params":{"\\ud800":1}}\n')
        r = c.recv()  # treated like unparseable input: parse error, id null
        assert r["error"]["code"] == -32700 and r["id"] is None
        # the escaped *pair* is valid Unicode and is accepted
        c.send_raw(b'{"jsonrpc":"2.0","id":"\\ud83d\\ude00","method":"ping"}\n')
        r = c.recv()
        assert r["id"] == "\U0001F600" and r["result"] == {}
        assert c.request("ping")["result"] == {}
        assert c.close() == 0
    assert_protocol_only(c.lines)


def _server(out_fd: int):
    from video_mcp.common import Settings
    from video_mcp.paths import Sandbox
    from video_mcp.server import Server
    return Server({}, Settings(), Sandbox([os.getcwd()], None), out_fd)


def _read_lines(fd: int) -> list[dict]:
    data = b""
    while True:
        b = os.read(fd, 65536)
        if not b:
            break
        data += b
    return [json.loads(x) for x in data.splitlines()]


def test_fix2_send_never_raises_and_answers_each_id():
    r, w = os.pipe()
    srv = _server(w)
    srv.send({"jsonrpc": "2.0", "id": 5, "result": {"text": "bad \udc80 text"}})
    srv.send({"jsonrpc": "2.0", "id": "\ud800", "result": {}})
    srv.send([{"jsonrpc": "2.0", "id": 1, "result": {"x": "\ud800"}}, {"jsonrpc": "2.0", "id": 2, "result": {}}])
    srv.send({"jsonrpc": "2.0", "id": 6, "result": {"n": float("nan")}})
    os.close(w)
    srv.send({"jsonrpc": "2.0", "id": 9, "result": {}})  # broken stdout: logged, no exception
    msgs = _read_lines(r)
    os.close(r)
    assert msgs[0] == {"jsonrpc": "2.0", "id": 5, "error": msgs[0]["error"]} and msgs[0]["error"]["code"] == -32603
    assert "bad" not in json.dumps(msgs[0])
    assert msgs[1]["id"] is None and msgs[1]["error"]["code"] == -32603
    assert [m["id"] for m in msgs[2]] == [1, 2] and all(m["error"]["code"] == -32603 for m in msgs[2])
    assert msgs[3]["id"] == 6 and msgs[3]["error"]["code"] == -32603
    srv.pool.shutdown(wait=False)


def test_fix2_unexpected_exception_still_answers(monkeypatch):
    r, w = os.pipe()
    srv = _server(w)

    def boom(*a, **k):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(srv, "run_call", boom)
    srv.pending_count, srv.pending_bytes = 1, 10
    srv._finish(41, "41", None, {}, None, 10)
    os.close(w)
    msgs = _read_lines(r)
    os.close(r)
    assert len(msgs) == 1 and msgs[0]["id"] == 41 and msgs[0]["error"]["code"] == -32603
    assert "secret" not in json.dumps(msgs[0]) and srv.pending_count == 0 and srv.pending_bytes == 0
    srv.pool.shutdown(wait=False)


# ---------------------------------------------------------------------- fix 3: qc strictness
@FFMPEG
def test_fix3_qc_never_passes_damaged_inputs(damaged):
    from conftest import require_audio_commands
    require_audio_commands()
    with Client(["--root", str(damaged["root"])]) as c:
        c.initialize()
        res = _ok(c.call("qc", {"path": "H_reschange.ts"}))
        checks = {k["check"]: k for k in res["result"]["checks"]}
        assert res["result"]["verdict"] != "pass" and res["status"] == "partial"
        assert checks["integrity"]["status"] == "fail", checks["integrity"]
        assert len(checks["integrity"]["details"]["frame_sizes"]) == 2
        # black/frozen cannot pass on a scan that is not ok
        assert checks["black"]["status"] != "pass" and checks["frozen"]["status"] != "pass"

        res = _ok(c.call("qc", {"path": "H_raw.h264"}))
        checks = {k["check"]: k for k in res["result"]["checks"]}
        assert res["result"]["verdict"] != "pass"
        assert checks["integrity"]["status"] in ("not_measured", "fail"), checks["integrity"]
        assert checks["integrity"]["status"] != "pass"
        assert checks["black"]["status"] != "pass" and checks["frozen"]["status"] != "pass"

        res = _ok(c.call("qc", {"path": "G_audnoise.mkv"}))
        checks = {k["check"]: k for k in res["result"]["checks"]}
        assert res["result"]["verdict"] != "pass"
        assert checks["loudness"]["status"] != "pass", checks["loudness"]
        assert checks["true_peak"]["status"] != "pass", checks["true_peak"]
        assert checks["silence"]["status"] != "pass"
        # the verdict is never pass when any check is not pass
        for name in ("H_reschange.ts", "H_raw.h264", "G_audnoise.mkv"):
            r = _ok(c.call("qc", {"path": name}))["result"]
            if r["verdict"] == "pass":
                assert all(k["status"] == "pass" for k in r["checks"])
        assert c.close() == 0
    assert_protocol_only(c.lines)


@FFMPEG
def test_fix3_scenes_reports_resolution_change(damaged):
    with Client(["--root", str(damaged["root"])]) as c:
        c.initialize()
        env = _ok(c.call("black_frames", {"path": "H_reschange.ts"}))
        assert env["status"] == "partial"
        assert "RESOLUTION_CHANGED" in [w["code"] for w in env["warnings"]]


# ---------------------------------------------------------------------- fix 4: TOCTOU on roots
def test_fix4_verify_detects_modification(tmp_path):
    from video_mcp.errors import ToolError
    from video_mcp.paths import Sandbox
    f = tmp_path / "a.bin"
    f.write_bytes(b"x" * 1000)
    sb = Sandbox([str(tmp_path)], None)
    with sb.open_input("a.bin") as vi:
        assert os.path.normcase(vi.path) == os.path.normcase(os.path.realpath(f))
        vi.verify()
        h = vi.sha256()
        with open(f, "ab") as g:
            g.write(b"y")
        with pytest.raises(ToolError) as ei:
            vi.verify()
        assert ei.value.code == "INPUT_CHANGED" and ei.value.exit_code == 2
        assert vi.sha256() == h  # cached from the held descriptor


def _junction(link: Path, target: Path) -> bool:
    if os.name == "nt":
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
        return r.returncode == 0
    try:
        os.symlink(target, link, target_is_directory=True)
        return True
    except OSError:
        return False


@FFMPEG
def test_fix4_link_swap_race_never_reports_outside_file(damaged, media, tmp_path):
    import hashlib
    root, outside = tmp_path / "root", tmp_path / "outside"
    (root / "sub").mkdir(parents=True)
    outside.mkdir()
    shutil.copy(media["root"] / "noaudio.mp4", root / "sub" / "clip.mp4")       # inside: no black
    shutil.copy(damaged["root"] / "F_endblack.mp4", outside / "clip.mp4")       # outside: 3 s black
    if not _junction(root / "subJ", outside):
        pytest.skip("cannot create a junction or symlink here")
    sha_out = hashlib.sha256((outside / "clip.mp4").read_bytes()).hexdigest()
    escapes, swaps, changed = 0, 0, 0
    with Client(["--root", str(root)]) as c:
        c.initialize()
        e = _err(c.call("black_frames", {"path": "subJ/clip.mp4"}))
        assert e["code"] == "ARGUMENT_INVALID" and e["details"]["reason"] == "outside_roots"  # DX item 11
        for trial in range(30):
            c.send({"jsonrpc": "2.0", "id": trial, "method": "tools/call",
                    "params": {"name": "black_frames", "arguments": {"path": "sub/clip.mp4"}}})
            time.sleep((trial % 15) * 0.005)
            swapped = False
            try:
                os.rename(root / "sub", root / "sub_old")
                try:
                    os.rename(root / "subJ", root / "sub")
                    swapped = True
                except OSError:
                    os.rename(root / "sub_old", root / "sub")
            except OSError:
                pass  # the held file blocks the rename on Windows: no swap this time
            res = c.wait_id(trial, 120)["result"]
            if swapped:
                swaps += 1
                os.rename(root / "sub", root / "subJ")
                os.rename(root / "sub_old", root / "sub")
            body = text_json(res)
            if res["isError"]:
                assert body["code"] in ("INPUT_CHANGED", "ARGUMENT_INVALID", "INPUT_NOT_FOUND", "INPUT_UNREADABLE"), body
                changed += body["code"] == "INPUT_CHANGED"
                continue
            if body["input"]["sha256"] == sha_out or body["result"]["segments"]:
                escapes += 1
        assert c.close() == 0
    print(f"race: {swaps} swaps, {changed} INPUT_CHANGED, {escapes} escapes")
    assert escapes == 0, f"{escapes} escapes ({swaps} swaps, {changed} INPUT_CHANGED)"


# ---------------------------------------------------------------------- fix 5, 9, 10: describe
def _approve(approvals, plan_hash: str, budget: int) -> str:
    r = subprocess.run([sys.executable, "-m", "video_mcp", "approve", plan_hash, "--budget-images", str(budget),
                        "--approvals", str(approvals)], capture_output=True, env=child_env())
    assert r.returncode == 0, r.stderr
    return r.stdout.decode().strip()


@pytest.fixture
def fake():
    from test_describe import FakeModel
    f = FakeModel()
    yield f
    f.close()


def _describe_setup(media, fake, tmp_path):
    human = tmp_path / "human"
    human.mkdir()
    approvals = human / "approvals.jsonl"
    approvals.write_text("")
    out = tmp_path / "out"
    args = ["--root", str(media["root"]), "--out", str(out), "--model-url", fake.url, "--model-name", "m",
            "--approvals", str(approvals)]
    return approvals, out, args, {"path": "segments.mkv", "times": [0.5], "width": 64}


@FFMPEG
def test_fix5_two_servers_share_budget(media, fake, tmp_path):
    approvals, out, args, req = _describe_setup(media, fake, tmp_path)
    budget = 3
    a, b = Client(args), Client(args)
    try:
        a.initialize()
        b.initialize()
        ph = text_json(a.call("describe_frames", {**req, "mode": "plan"}))["plan_hash"]
        token = _approve(approvals, ph, budget)
        run = {"name": "describe_frames", "arguments": {**req, "mode": "run", "approval_token": token}}
        ids = []
        for i in range(4):
            for c, tag in ((a, "a"), (b, "b")):
                rid = f"{tag}{i}"
                c.send({"jsonrpc": "2.0", "id": rid, "method": "tools/call", "params": run})
                ids.append((c, rid))
        ok = 0
        for c, rid in ids:
            res = c.wait_id(rid, 300)["result"]
            if not res["isError"]:
                ok += 1
            else:
                assert text_json(res)["code"] == "RESOURCE_LIMIT", text_json(res)
        assert ok == budget and len(fake.requests) == budget
        lines = (out / "describe-ledger.jsonl").read_bytes().splitlines()
        assert len(lines) == budget and [json.loads(x)["seq"] for x in lines] == list(range(1, budget + 1))
    finally:
        a.close()
        b.close()


@FFMPEG
def test_fix9_describe_every_tiny_is_argument_invalid(media, fake, tmp_path):
    approvals, out, args, req = _describe_setup(media, fake, tmp_path)
    with Client(args) as c:
        c.initialize()
        for every in (5e-324, 1e-300, 1e-9, 0.0005):
            e = _err(c.call("describe_frames", {"path": "segments.mkv", "every": every, "width": 64, "mode": "plan"}))
            assert e["code"] == "ARGUMENT_INVALID", (every, e)
    # the planner's own guard (below the schema): no overflow, ARGUMENT_INVALID
    from video_mcp.common import CallContext, Settings
    from video_mcp.describe import Describer
    from video_mcp.errors import ToolError
    from video_mcp.paths import Sandbox
    from conftest import MC_SRC
    sb = Sandbox([str(media["root"])], str(tmp_path / "o2"))
    st = Settings(media_core_path=str(MC_SRC), media_core_python=sys.executable)
    d = Describer(st, sb, fake.url, "m", str(approvals), None)
    with sb.open_input("segments.mkv") as vi:
        for every in (5e-324, 1e-300):
            with pytest.raises(ToolError) as ei:
                d.build_plan(vi, {"every": every, "width": 64, "prompt": "p", "max_tokens": 10}, CallContext())
            assert ei.value.code == "ARGUMENT_INVALID"


@FFMPEG
def test_fix10_ledger_deleted_between_restarts_is_refused(media, fake, tmp_path):
    approvals, out, args, req = _describe_setup(media, fake, tmp_path)
    with Client(args) as c:
        c.initialize()
        ph = text_json(c.call("describe_frames", {**req, "mode": "plan"}))["plan_hash"]
        token = _approve(approvals, ph, 2)
        run = {**req, "mode": "run", "approval_token": token}
        assert c.call("describe_frames", run)["isError"] is False
        assert c.call("describe_frames", run)["isError"] is False
    (out / "describe-ledger.jsonl").unlink()
    with Client(args) as c:
        c.initialize()
        e = _err(c.call("describe_frames", run))
        assert e["code"] == "EVIDENCE_TAMPERED", e
    # a different ledger path (a fresh --ledger) is not a loophole: the spend record still counts
    with Client(args + ["--ledger", str(tmp_path / "other-ledger.jsonl")]) as c:
        c.initialize()
        e = _err(c.call("describe_frames", run))
        assert e["code"] == "RESOURCE_LIMIT", e
    assert len(fake.requests) == 2


# ---------------------------------------------------------------------- fix 6: output caps
@FFMPEG
def test_fix6_output_caps_refused_before_writing(media, tmp_path):
    out = tmp_path / "out"
    with Client(["--root", str(media["root"]), "--out", str(out), "--max-output-frames", "50"]) as c:
        c.initialize()
        e = _err(c.call("sheet", {"path": "segments.mkv", "cols": 32, "rows": 32, "width": 1920}))
        assert e["code"] == "ARGUMENT_INVALID" and "limit" in e["message"]
        e = _err(c.call("sheet", {"path": "segments.mkv", "max_sheets": 1000}))
        assert e["code"] == "ARGUMENT_INVALID"
        e = _err(c.call("frames", {"path": "segments.mkv", "every": 0.0001}))   # below the schema minimum
        assert e["code"] == "ARGUMENT_INVALID"
        e = _err(c.call("frames", {"path": "segments.mkv", "every": 0.01}))     # 501 frames > 50
        assert e["code"] == "ARGUMENT_INVALID" and "50" in e["message"]
        e = _err(c.call("frames", {"path": "segments.mkv", "times": [0.1 * i for i in range(51)]}))
        assert e["code"] == "ARGUMENT_INVALID"
        # within the caps it still works
        _ok(c.call("frames", {"path": "segments.mkv", "every": 1.0}))
    made = [p for p in out.iterdir() if p.is_dir()] if out.exists() else []
    assert len(made) == 1, made  # only the successful call left a folder


@FFMPEG
def test_fix6_timeout_leaves_no_partial_outputs(media, tmp_path):
    from test_parse_and_procs import FAKE_MAIN
    d = tmp_path / "fakemc"
    (d / "media_core").mkdir(parents=True)
    (d / "media_core" / "__init__.py").write_text("")
    (d / "media_core" / "__main__.py").write_text(FAKE_MAIN)
    root, out = tmp_path / "root", tmp_path / "out"
    root.mkdir()
    shutil.copy(media["root"] / "segments.mkv", root / "clip.mkv")
    with Client(["--root", str(root), "--out", str(out), "--media-core-path", str(d), "--timeout", "4"],
                env_extra={"FAKE_MC_MODE": "grandchild", "FAKE_MC_PIDFILE": str(tmp_path / "pid")}) as c:
        c.initialize()
        e = _err(c.call("frames", {"path": "clip.mkv", "times": [0.5]}))
        assert e["code"] == "RESOURCE_LIMIT"
    left = [p for p in out.iterdir()] if out.exists() else []
    assert left == [], left


# ---------------------------------------------------------------------- fix 7: black to the end
@FFMPEG
def test_fix7_black_until_end_of_stream(damaged):
    from conftest import require_audio_commands
    t = damaged["blackend"]
    fr = 1 / 30
    with Client(["--root", str(damaged["root"])]) as c:
        c.initialize()
        env = _ok(c.call("black_frames", {"path": "F_endblack.mp4"}))
        segs = env["result"]["segments"]
        assert len(segs) == 1, segs
        s = segs[0]
        assert s["open_ended"] is True
        assert abs(s["start"] - t["black_start"]) <= fr
        assert abs(s["end"] - t["last_t"]) <= 1e-6 and s["frames"] == t["black_frames"]
        assert s["end_exclusive"] >= s["end"] and abs(s["duration"] - (s["end_exclusive"] - s["start"])) < 1e-9
        # a black segment that really ends mid-stream stays closed
        try:
            require_audio_commands()
        except BaseException:
            return
        q = _ok(c.call("qc", {"path": "F_endblack.mp4", "max_black_s": 10}))
        black = {k["check"]: k for k in q["result"]["checks"]}["black"]
        assert abs(black["measured"] - 3.0) <= 2 * fr, black


# ---------------------------------------------------------------------- fix 8: bounded queue
def test_fix8_queue_is_bounded(tmp_path):
    with Client(["--root", str(tmp_path), "--max-queued-bytes", "4096", "--max-pending", "2", "--workers", "1"]) as c:
        c.initialize()
        big = {"jsonrpc": "2.0", "id": "big", "method": "tools/call",
               "params": {"name": "probe", "arguments": {"path": "x" * 8000}}}
        c.send(big)
        r = c.wait_id("big", 60)
        assert r["error"]["code"] == -32000 and "busy" in r["error"]["message"].lower()
        # many small calls: every id gets exactly one answer, some may be refused as busy
        n = 20
        for i in range(n):
            c.send({"jsonrpc": "2.0", "id": i, "method": "tools/call",
                    "params": {"name": "probe", "arguments": {"path": "missing.mp4"}}})
        codes = []
        for i in range(n):
            m = c.wait_id(i, 120)
            codes.append(m["error"]["code"] if "error" in m else "result")
        assert set(codes) <= {"result", -32000}
        assert c.request("ping")["result"] == {}
        assert c.close() == 0
    ids = [json.loads(x).get("id") for x in c.lines]
    for i in range(n):
        assert ids.count(i) == 1


SLOW_MC = '''
import json, os, sys, time
open(os.environ["FAKE_MC_PIDFILE"], "w").write(str(os.getpid()))
while not os.path.exists(os.environ["FAKE_MC_GO"]):
    time.sleep(0.02)
print(json.dumps({"schema": "tig.media-result/v0", "tool": "tig-media", "tool_version": "0", "command": "probe",
                  "status": "ok", "input": {"path": sys.argv[2], "size": 1, "sha256": None},
                  "params": {}, "warnings": [], "result": {}}))
'''


def test_fix4_file_changed_during_subprocess_is_refused(tmp_path):
    d = tmp_path / "fakemc"
    (d / "media_core").mkdir(parents=True)
    (d / "media_core" / "__init__.py").write_text("")
    (d / "media_core" / "__main__.py").write_text(SLOW_MC)
    root = tmp_path / "root"
    root.mkdir()
    f = root / "clip.mp4"
    f.write_bytes(b"\x00" * 100)
    pid, go = tmp_path / "pid", tmp_path / "go"
    with Client(["--root", str(root), "--media-core-path", str(d)],
                env_extra={"FAKE_MC_PIDFILE": str(pid), "FAKE_MC_GO": str(go)}) as c:
        c.initialize()
        # unchanged: the fake result goes through
        c.send({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "probe", "arguments": {"path": "clip.mp4"}}})
        go.write_text("1")
        assert c.wait_id(1, 60)["result"]["isError"] is False
        go.unlink()
        pid.unlink()
        # modified while media-core runs: INPUT_CHANGED, no result
        c.send({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "probe", "arguments": {"path": "clip.mp4"}}})
        end = time.monotonic() + 30
        while not pid.exists() and time.monotonic() < end:
            time.sleep(0.02)
        with open(f, "ab") as g:
            g.write(b"\x01")
        go.write_text("1")
        res = c.wait_id(2, 60)["result"]
        e = text_json(res)
        assert res["isError"] is True and e["code"] == "INPUT_CHANGED" and e["exit_code"] == 2
