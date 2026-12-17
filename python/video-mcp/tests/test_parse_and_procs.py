"""ffmpeg log parsing (unit) and subprocess handling: timeouts and cancellation kill the whole
process tree; media-core misbehaviour becomes a clean tool error."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import time
from fractions import Fraction

import pytest

from mcp_client import Client, assert_protocol_only, text_json
from video_mcp.ffparse import FilterLog, kv_pairs, strip_prefixes
from video_mcp.filters import Timeline


# ------------------------------------------------------------------------ parsing
def test_prefixes_any_number():
    ctx, payload = strip_prefixes("[out#0/null @ 0x1] [Parsed_blackdetect_3 @ 000001] [x] black_start:1 black_end:2")
    assert len(ctx) == 3 and payload == "black_start:1 black_end:2"
    assert strip_prefixes("no prefix here") == ([], "no prefix here")
    assert strip_prefixes("[unterminated black_start:1")[1] == "[unterminated black_start:1"


def test_filterlog_tolerant_parsing():
    log = FilterLog()
    lines = [
        "[Parsed_showinfo_0 @ 0000] config in time_base: 1/15360, frame_rate: 30/1",
        "[Parsed_showinfo_0 @ 0000] n:   0 pts:      0 pts_time:0       duration:    512 duration_time:0.0333",
        "[Parsed_showinfo_0 @ 0000] color_range:unknown color_space:unknown",
        "[Parsed_showinfo_0 @ 0000] n:   1 pts:    512 pts_time:0.0333  duration:    512",
        "[Parsed_showinfo_0 @ 0000] n:   2 pts:    512 pts_time:0.0333  duration:    512",   # repeated PTS
        "[Parsed_showinfo_0 @ 0000] n:   3 pts:NOPTS pts_time:NOPTS duration: 512",
        "[Parsed_showinfo_0 @ 0000] n:   4 pts:   1024 pts_time:0.0667  duration:    512",
        "[a @ 1] [Parsed_blackdetect_1 @ 0001] black_start:0 black_end:0.0667 black_duration:0.0667",
        "[Parsed_blackdetect_1 @ 0001] black_start:oops black_end:",                             # parse miss
        "[Parsed_freezedetect_2 @ 2] lavfi.freezedetect.freeze_start: 0",
        "[Parsed_freezedetect_2 @ 2] lavfi.freezedetect.freeze_duration: 0.0667",
        "[Parsed_freezedetect_2 @ 2] lavfi.freezedetect.freeze_end: 0.0667",
        "[Parsed_freezedetect_2 @ 2] lavfi.freezedetect.freeze_start: 0.0333",                  # open at EOF
        "[silencedetect @ 3] silence_end: 0.5 | silence_duration: 0.5",                         # no start
        "[silencedetect @ 3] silence_start: 1.25",                                              # open
        "[h264 @ 4] error while decoding MB 1 2",
    ]
    for ln in lines:
        log.feed(ln)
    log.finish()
    assert log.time_base == Fraction(1, 15360)
    assert list(log.pts) == [0, 512, 1024]
    assert len(log.discontinuities) == 1 and log.nopts_frames == 1
    assert log.black_raw == [{"start": 0.0, "end": 0.0667, "duration": 0.0667}]
    assert log.unparsed_count == 1 and "oops" in log.unparsed[0]
    assert log.freeze_raw[0] == {"start": 0.0, "end": 0.0667, "duration": 0.0667}
    assert log.freeze_raw[1]["end"] is None
    assert log.silence_raw[0]["start"] is None and log.silence_raw[0]["end"] == 0.5
    assert log.silence_raw[1] == {"start": 1.25, "end": None, "duration": None}
    assert log.error_lines == 1
    tl = Timeline(log)
    seg = tl.segment(0.0, 0.0667, 0.0667)       # snapped to frames 0..1, first frame after = 2
    assert seg["start"] == 0.0 and seg["end_index"] == 1 and abs(seg["end_exclusive"] - 1024 / 15360) < 1e-12
    seg = tl.segment(0.0333, None, None)        # open-ended to the end of the stream
    assert seg["open_ended"] and seg["end_index"] == 2


def test_parser_linear_on_hostile_lines():
    log = FilterLog()
    hostile = [
        "[" * 200_000,
        "[a @ b]" * 50_000 + " black_start:1 black_end:2",
        "black_start:" + "1:" * 100_000,
        "silence_start: " + " ".join(["x:"] * 100_000),
        "n: " + "pts: " * 100_000,
        "frame:" + "9" * 100_000,
    ]
    t0 = time.perf_counter()
    for ln in hostile:
        log.feed(ln)
    assert time.perf_counter() - t0 < 2.0
    assert kv_pairs("a:1 b: 2 | c:3 d:") == {"a": "1", "b": "2", "c": "3"}


# ------------------------------------------------------------------------ fake media-core
FAKE_MAIN = textwrap.dedent('''
    import json, os, subprocess, sys, time
    mode = os.environ.get("FAKE_MC_MODE", "")
    if mode == "grandchild":
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"])
        with open(os.environ["FAKE_MC_PIDFILE"], "w") as f:
            f.write(str(p.pid))
        time.sleep(300)
    elif mode == "garbage":
        print("this is not json")
    elif mode == "two":
        print(json.dumps({"schema": "tig.media-result/v0"}) + json.dumps({"schema": "tig.media-result/v0"}))
    elif mode == "silent":
        sys.exit(1)
''')


@pytest.fixture
def fake_mc(tmp_path):
    d = tmp_path / "fakemc"
    (d / "media_core").mkdir(parents=True)
    (d / "media_core" / "__init__.py").write_text("")
    (d / "media_core" / "__main__.py").write_text(FAKE_MAIN)
    root = tmp_path / "root"
    root.mkdir()
    (root / "clip.mp4").write_bytes(b"\x00" * 100)
    return d, root


def _alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = ctypes.c_void_p
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        k32.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
        k32.CloseHandle(ctypes.c_void_p(h))
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _wait_dead(pid: int, seconds: float = 10) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if not _alive(pid):
            return True
        time.sleep(0.1)
    return False


def _wait_file(p, seconds=30) -> int:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if p.exists() and p.read_text().strip():
            return int(p.read_text())
        time.sleep(0.05)
    raise TimeoutError("fake media-core did not start")


def test_timeout_kills_process_tree(fake_mc, tmp_path):
    d, root = fake_mc
    pidfile = tmp_path / "gc.pid"
    with Client(["--root", str(root), "--media-core-path", str(d), "--timeout", "3"],
                env_extra={"FAKE_MC_MODE": "grandchild", "FAKE_MC_PIDFILE": str(pidfile)}) as c:
        c.initialize()
        t0 = time.monotonic()
        res = c.call("probe", {"path": "clip.mp4"})
        assert time.monotonic() - t0 < 30
        e = text_json(res)
        assert res["isError"] is True and e["code"] == "RESOURCE_LIMIT" and e["exit_code"] == 6
        gc = int(pidfile.read_text())
        assert _wait_dead(gc), "grandchild survived the timeout"


def test_cancel_kills_tree_and_suppresses_response(fake_mc, tmp_path):
    d, root = fake_mc
    pidfile = tmp_path / "gc.pid"
    with Client(["--root", str(root), "--media-core-path", str(d), "--timeout", "120"],
                env_extra={"FAKE_MC_MODE": "grandchild", "FAKE_MC_PIDFILE": str(pidfile)}) as c:
        c.initialize()
        c.send({"jsonrpc": "2.0", "id": "slow-1", "method": "tools/call",
                "params": {"name": "scan", "arguments": {"path": "clip.mp4"}}})
        gc = _wait_file(pidfile)
        # the server answers other requests while the call runs
        assert c.request("ping")["result"] == {}
        c.send({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": "slow-1", "reason": "test"}})
        assert _wait_dead(gc), "grandchild survived the cancellation"
        time.sleep(1.0)
        assert c.request("ping")["result"] == {}
        assert '"slow-1"' not in c.pending and not any(b"slow-1" in ln for ln in c.lines)
        assert c.close() == 0
    assert_protocol_only(c.lines)


@pytest.mark.parametrize("mode", ["garbage", "two", "silent"])
def test_media_core_misbehaviour_is_internal_error(fake_mc, mode):
    d, root = fake_mc
    with Client(["--root", str(root), "--media-core-path", str(d)], env_extra={"FAKE_MC_MODE": mode}) as c:
        c.initialize()
        res = c.call("probe", {"path": "clip.mp4"})
        e = text_json(res)
        assert res["isError"] is True and e["code"] == "INTERNAL" and e["exit_code"] == 1


def test_media_core_missing_is_dependency_error(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    probe = subprocess.run([sys.executable, "-c", "import media_core"], capture_output=True,
                           env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"})
    if probe.returncode == 0:
        pytest.skip("media_core is installed in this interpreter; cannot simulate it missing")
    (tmp_path / "clip.mp4").write_bytes(b"\x00" * 10)
    with Client(["--root", str(tmp_path), "--media-core-path", str(empty)],
                env_extra={"VIDEO_MCP_MEDIA_CORE_PATH": ""}) as c:
        c.initialize()
        res = c.call("probe", {"path": "clip.mp4"})
        assert text_json(res)["code"] == "DEPENDENCY_MISSING"
