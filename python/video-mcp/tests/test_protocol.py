"""MCP / JSON-RPC protocol behaviour (no media needed except where marked)."""
from __future__ import annotations

import json
import sys
import time

import pytest

from mcp_client import Client, assert_protocol_only, text_json
from conftest import SRC

SUPPORTED = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
ALL_TOOLS = {"probe", "scan", "motion_events", "frames", "sheet", "scenes", "black_frames", "frozen_frames",
             "silences", "loudness", "true_peak", "av_offset", "qc", "describe_frames"}


@pytest.fixture
def client(tmp_path):
    c = Client(["--root", str(tmp_path)])
    yield c
    c.close()


def _check_schema(s: dict, where: str) -> None:
    """Structural validity of a published JSON Schema (the subset the server uses)."""
    assert isinstance(s, dict), where
    t = s.get("type")
    types = t if isinstance(t, list) else [t]
    assert all(x in {"object", "array", "number", "integer", "string", "boolean", "null"} for x in types), where
    if "object" in types and "properties" in s:
        assert isinstance(s["properties"], dict), where
        for k, sub in s["properties"].items():
            _check_schema(sub, f"{where}.{k}")
        for r in s.get("required", []):
            assert r in s["properties"], f"{where}: required {r} not in properties"
    if "items" in s:
        _check_schema(s["items"], where + "[]")
    if "enum" in s:
        assert isinstance(s["enum"], list) and s["enum"], where
    for k in ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"):
        if k in s:
            assert isinstance(s[k], (int, float)) and not isinstance(s[k], bool), where
    if "default" in s:
        # a default must itself satisfy the schema's type
        d = s["default"]
        ok = {"number": isinstance(d, (int, float)), "integer": isinstance(d, int), "string": isinstance(d, str),
              "boolean": isinstance(d, bool)}
        assert any(ok.get(x, True) for x in types), where


def test_initialize_and_tools_list(tmp_path):
    # every supported version is echoed back
    for v in SUPPORTED:
        with Client(["--root", str(tmp_path)]) as c:
            r = c.initialize(v)
            assert r["result"]["protocolVersion"] == v
            assert r["result"]["serverInfo"]["name"] == "video-mcp"
            assert "tools" in r["result"]["capabilities"]
    # an unsupported version gets the latest supported one
    with Client(["--root", str(tmp_path)]) as c:
        r = c.request("initialize", {"protocolVersion": "1999-01-01", "capabilities": {},
                                     "clientInfo": {"name": "x", "version": "0"}})
        assert r["result"]["protocolVersion"] == SUPPORTED[0]
        c.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        lst = c.request("tools/list")["result"]["tools"]
        assert {t["name"] for t in lst} == ALL_TOOLS
        for t in lst:
            assert t["description"] and isinstance(t["description"], str)
            s = t["inputSchema"]
            assert s["type"] == "object" and s.get("additionalProperties") is False
            assert "path" in s["required"]
            _check_schema(s, t["name"])
            json.dumps(s)  # serialisable
        assert c.request("ping")["result"] == {}
        assert c.close() == 0
        assert_protocol_only(c.lines)


def test_jsonrpc_errors(tmp_path):
    with Client(["--root", str(tmp_path)]) as c:
        # before initialize: ping works, other requests are refused
        assert c.request("ping")["result"] == {}
        assert c.request("tools/list")["error"]["code"] == -32002
        c.initialize()
        c.send_raw(b'{"jsonrpc": "2.0", "id": 1, "method": \n')
        r = c.recv()
        assert r["error"]["code"] == -32700 and r["id"] is None
        assert c.request("no/such/method")["error"]["code"] == -32601
        assert c.request("tools/call", {"name": 5})["error"]["code"] == -32602
        assert c.request("tools/call", {"name": "nope", "arguments": {}})["error"]["code"] == -32602
        assert c.request("tools/call", {"name": "probe", "arguments": [1]})["error"]["code"] == -32602
        assert c.request("initialize", {"protocolVersion": 1})["error"]["code"] in (-32602, -32600)
        # params that are not an object
        c.send({"jsonrpc": "2.0", "id": 77, "method": "tools/list", "params": [1, 2]})
        assert c.wait_id(77)["error"]["code"] == -32602
        # tool failures are results with isError and a tig.error/v0 body
        res = c.call("probe", {"path": "missing.mp4"})
        assert res["isError"] is True
        err = text_json(res)
        assert err["schema"] == "tig.error/v0" and err["code"] == "INPUT_NOT_FOUND" and err["exit_code"] == 2
        # schema violations are tool errors too (ARGUMENT_INVALID), with the problems listed
        res = c.call("scenes", {"path": "x.mp4", "threshold": 7, "bogus": 1})
        assert res["isError"] is True and text_json(res)["code"] == "ARGUMENT_INVALID"
        assert c.close() == 0
    assert_protocol_only(c.lines)


def test_stray_print_cannot_reach_stdout(tmp_path):
    """A handler that prints (and writes straight to fd 1) must not corrupt the protocol stream."""
    code = (
        "import os, sys, runpy\n"
        "import video_mcp.tools as t\n"
        "orig = t.call_tool\n"
        "def noisy(*a, **k):\n"
        "    print('STRAY PRINT')\n"
        "    os.write(1, b'STRAY FD1\\n')\n"
        "    sys.__stdout__.write('STRAY __stdout__\\n'); sys.__stdout__.flush()\n"
        "    return orig(*a, **k)\n"
        "t.call_tool = noisy\n"
        "import video_mcp.server as s\n"
        "s.call_tool = noisy\n"
        "sys.argv = ['video_mcp'] + sys.argv[1:]\n"
        "from video_mcp.__main__ import main\n"
        "sys.exit(main())\n"
    )
    c = Client(["--root", str(tmp_path)], argv0=[sys.executable, "-c", code])
    c.initialize()
    res = c.call("probe", {"path": "nothing.mp4"})
    assert res["isError"] is True
    assert c.close() == 0
    assert_protocol_only(c.lines)
    assert any("STRAY PRINT" in line for line in c.stderr)


# ------------------------------------------------------------------------ adversarial
def test_oversized_message_rejected_and_server_survives(tmp_path):
    with Client(["--root", str(tmp_path), "--max-message-bytes", "4096"]) as c:
        c.initialize()
        big = {"jsonrpc": "2.0", "id": 5, "method": "ping", "params": {"pad": "x" * 100_000}}
        c.send(big)
        r = c.recv()
        assert r["error"]["code"] == -32600 and r["id"] is None
        assert c.request("ping")["result"] == {}
        # an oversized message split across many writes, then a normal one
        c.send_raw(b'{"jsonrpc":"2.0","id":6,"method":"ping","params":{"pad":"' + b"y" * 50_000)
        c.send_raw(b'"}}\n')
        assert c.recv()["error"]["code"] == -32600
        assert c.request("ping")["result"] == {}


def test_batches(tmp_path):
    with Client(["--root", str(tmp_path)]) as c:
        c.initialize("2025-11-25")
        c.send([{"jsonrpc": "2.0", "id": 1, "method": "ping"}, {"jsonrpc": "2.0", "id": 2, "method": "ping"}])
        r = c.recv()
        assert isinstance(r, dict) and r["error"]["code"] == -32600
    with Client(["--root", str(tmp_path)]) as c:
        c.initialize("2025-03-26")  # the one revision with JSON-RPC batching
        c.send([{"jsonrpc": "2.0", "id": 1, "method": "ping"},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "nope"},
                {"jsonrpc": "2.0", "id": 3, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
                5])
        r = c.recv()
        assert isinstance(r, list)
        by = {json.dumps(m.get("id")): m for m in r}
        assert by["1"]["result"] == {}
        assert by["2"]["error"]["code"] == -32601
        assert by["3"]["error"]["code"] == -32600
        assert by["null"]["error"]["code"] == -32600
        assert len(r) == 4  # the notification got no response
        c.send([])
        assert c.recv()["error"]["code"] == -32600


def test_ids_and_notifications(tmp_path):
    with Client(["--root", str(tmp_path)]) as c:
        c.initialize()
        # a notification method carrying an id is an invalid request
        c.send({"jsonrpc": "2.0", "id": 9, "method": "notifications/initialized"})
        r = c.recv()
        assert r["id"] == 9 and r["error"]["code"] == -32600
        # unknown notifications are ignored silently; client responses are ignored
        c.send({"jsonrpc": "2.0", "method": "notifications/whatever", "params": {}})
        c.send({"jsonrpc": "2.0", "id": 42, "result": {}})
        # null, bool, float and object ids are invalid
        for bad in (None, True, 1.5, {"a": 1}):
            c.send({"jsonrpc": "2.0", "id": bad, "method": "ping"})
            r = c.recv()
            assert r["error"]["code"] == -32600 and r["id"] is None
        # wrong jsonrpc version, missing method, non-object message
        c.send({"jsonrpc": "1.0", "id": 3, "method": "ping"})
        assert c.recv()["error"]["code"] == -32600
        c.send({"jsonrpc": "2.0", "id": 4})
        assert c.recv()["error"]["code"] == -32600
        c.send("hello")
        assert c.recv()["error"]["code"] == -32600
        # string and integer ids are distinct and echoed exactly
        assert c.request("ping")["result"] == {}
        c.send({"jsonrpc": "2.0", "id": "7", "method": "ping"})
        c.send({"jsonrpc": "2.0", "id": 7, "method": "ping"})
        got = [c.recv(), c.recv()]
        assert sorted(json.dumps(m["id"]) for m in got) == ['"7"', "7"]
        # initialize twice is refused
        assert c.request("initialize", {"protocolVersion": "2025-11-25"})["error"]["code"] == -32600
        assert c.close() == 0
    assert_protocol_only(c.lines)


def test_invalid_utf8_nan_and_deep_nesting(tmp_path):
    with Client(["--root", str(tmp_path)]) as c:
        c.initialize()
        c.send_raw(b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{"x":"\xff\xfe"}}\n')
        r = c.recv()
        assert r["error"]["code"] == -32700 and r["id"] is None
        c.send_raw(b'{"jsonrpc":"2.0","id":2,"method":"ping","params":{"x":NaN}}\n')
        assert c.recv()["error"]["code"] == -32700
        c.send_raw(b"[" * 100_000 + b"]" * 100_000 + b"\n")
        assert c.recv()["error"]["code"] in (-32700, -32600)
        c.send_raw(b"\n\r\n   \n")  # blank lines are ignored
        assert c.request("ping")["result"] == {}


def test_concurrent_requests(tmp_path):
    """Many calls in flight at once; every response matches its id; ping answers meanwhile."""
    (tmp_path / "f.bin").write_bytes(b"not media")
    with Client(["--root", str(tmp_path), "--workers", "4"]) as c:
        c.initialize()
        ids = []
        for i in range(12):
            id_ = c.new_id()
            ids.append(id_)
            c.send({"jsonrpc": "2.0", "id": id_, "method": "tools/call",
                    "params": {"name": "probe", "arguments": {"path": "f.bin" if i % 2 else f"missing{i}.mp4"}}})
        p = c.request("ping")
        assert p["result"] == {}
        for id_ in ids:
            r = c.wait_id(id_)
            assert r["result"]["isError"] is True
        assert c.close() == 0
    assert_protocol_only(c.lines)


def test_help_and_bad_root_exit_codes(tmp_path):
    import subprocess
    from conftest import child_env
    r = subprocess.run([sys.executable, "-m", "video_mcp", "--help"], capture_output=True, env=child_env())
    assert r.returncode == 0 and b"--root" in r.stdout
    r = subprocess.run([sys.executable, "-m", "video_mcp", "--root", str(tmp_path / "nope")],
                       capture_output=True, env=child_env(), stdin=subprocess.DEVNULL)
    assert r.returncode == 2 and r.stdout == b""
