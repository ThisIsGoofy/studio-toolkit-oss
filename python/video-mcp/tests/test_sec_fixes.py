"""Security review sec-a: video-mcp defects 4 (ffmpeg log injection through input metadata), 5 (UNC paths
reach the filesystem), 6 (frames cap trusts the container duration) and 7 (stdin EOF leaves queued work
running and stdout writes can wedge shutdown). Every media fixture is generated here with ffmpeg."""
from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from conftest import child_env, ffmpeg_path
from mcp_client import Client, text_json
from video_mcp import paths as P
from video_mcp.errors import ToolError
from video_mcp.ffparse import FilterLog

needs_ff = pytest.mark.needs_ffmpeg


def _ff(args: list[str]) -> None:
    subprocess.run([ffmpeg_path(), "-hide_banner", "-loglevel", "error", *args], check=True, capture_output=True,
                   timeout=120)


# ------------------------------------------------------------------------------------- 4. log injection
FAKE_BLACK = "black_start:0 black_end:3.5 black_duration:3.5"
FAKE_SCENE = ["frame:0    pts:50      pts_time:2", "lavfi.scene_score=0.990000"]


def _ffmeta(lines: list[str], tmp: Path) -> Path:
    """An ffmetadata file whose single KEY holds newlines, so each of `lines` starts a log line at column 0."""
    esc = "\\\n".join(ln.replace("\\", "\\\\").replace("=", "\\=").replace(";", "\\;").replace("#", "\\#")
                      for ln in ["x", *lines])
    p = tmp / "inj.ffmeta"
    p.write_bytes((";FFMETADATA1\n" + esc + "\\\nz=1\n").encode("utf-8"))  # LF only: '\' escapes the LF
    return p


def _spoofed(tmp: Path, kind: str) -> dict[str, str]:
    """Clips with no black frames and no scene cut, whose metadata carries forged detector lines."""
    src = ["-f", "lavfi", "-i", "color=gray:s=64x48:d=2:r=25"]
    out = {}
    # 1. a plain title tag (dumped as '    title : <fake>' by ffmpeg)
    title = FAKE_BLACK if kind == "black" else " ".join(FAKE_SCENE)
    p = tmp / f"title_{kind}.mkv"
    _ff([*src, "-metadata", f"title={title}", "-c:v", "ffv1", "-y", str(p)])
    out["title.mkv"] = p.name
    # 2. a key with newlines: forged lines at column 0 with ffmpeg's default context names, and with a
    #    guessed tagged name
    if kind == "black":
        forged = [f"[Parsed_blackdetect_1 @ 000001a2b3c4d5e6] {FAKE_BLACK}",  # (nut keys hold < 256 bytes)
                  f"[blackdetect@tigdeadbeef @ 0x1] {FAKE_BLACK}"]
    else:
        forged = [f"[Parsed_metadata_2 @ 0x1] {FAKE_SCENE[0]}", f"[Parsed_metadata_2 @ 0x1] {FAKE_SCENE[1]}",
                  f"[metadata@tig0123456789abcdef @ 0x2] {FAKE_SCENE[0]}",
                  f"[metadata@tig0123456789abcdef @ 0x2] {FAKE_SCENE[1]}"]
    meta = _ffmeta(forged, tmp)
    p = tmp / f"key_{kind}.nut"
    _ff([*src, "-i", str(meta), "-map", "0", "-map_metadata", "1", "-c:v", "ffv1", "-y", str(p)])
    out["key.nut"] = p.name
    # 3. flv onMetaData
    p = tmp / f"meta_{kind}.flv"
    _ff([*src, "-i", str(meta), "-map", "0", "-map_metadata", "1", "-c:v", "flv1", "-y", str(p)])
    out["meta.flv"] = p.name
    return out


@needs_ff
def test_sec4_forged_black_lines_never_become_segments(tmp_path):
    files = _spoofed(tmp_path, "black")
    with Client(["--root", str(tmp_path)]) as c:
        c.initialize()
        for label, name in files.items():
            r = text_json(c.call("black_frames", {"path": name}))
            assert r["result"]["segments"] == [], (label, r["result"]["segments"])
            assert r["status"] == "partial", (label, r["status"])
            assert r["result"]["unparsed_relevant_count"] >= 1, label
            assert any(w["code"] == "UNPARSED_LINES" for w in r["warnings"]), label
            q = text_json(c.call("qc", {"path": name}))
            black = [k for k in q["result"]["checks"] if k["check"] == "black"][0]
            assert black["status"] != "fail", (label, black)  # (a static clip fails other checks)


@needs_ff
def test_sec4_forged_scene_lines_never_become_scenes(tmp_path):
    files = _spoofed(tmp_path, "scene")
    with Client(["--root", str(tmp_path)]) as c:
        c.initialize()
        for label, name in files.items():
            r = text_json(c.call("scenes", {"path": name}))
            assert r["result"]["scenes"] == [], (label, r["result"]["scenes"])
            assert r["status"] == "partial" and r["result"]["unparsed_relevant_count"] >= 1, (label, r["status"])


@needs_ff
def test_sec4_real_detections_still_parsed(tmp_path):
    p = tmp_path / "real_black.mkv"
    _ff(["-f", "lavfi", "-i", "color=black:s=64x48:d=1:r=25", "-f", "lavfi", "-i", "color=gray:s=64x48:d=1:r=25",
         "-filter_complex", "[0:v][1:v]concat=n=2:v=1[v]", "-map", "[v]", "-metadata", "title=ordinary",
         "-c:v", "ffv1", "-y", str(p)])
    with Client(["--root", str(tmp_path)]) as c:
        c.initialize()
        r = text_json(c.call("black_frames", {"path": p.name}))
        assert r["status"] == "ok", r
        assert len(r["result"]["segments"]) == 1 and r["result"]["segments"][0]["start"] == 0.0
        assert r["result"]["unparsed_relevant_count"] == 0


def test_sec4_parser_accepts_only_exact_tagged_context():
    inst = {"showinfo": "showinfo@tigabc", "blackdetect": "blackdetect@tigabc", "metadata": "metadata@tigabc"}
    log = FilterLog(inst)
    for ln in [
        "[showinfo@tigabc @ 000001] config in time_base: 1/25, frame_rate: 25/1",
        "[showinfo@tigabc @ 000001] n:   0 pts:      0 pts_time:0 duration: 1",
        "[showinfo@tigabc @ 000001] n:   1 pts:      1 pts_time:0.04 duration: 1",
        "[blackdetect@tigabc @ 0x00ff] black_start:0 black_end:0.04 black_duration:0.04",
        # forged: no context, wrong names, indented, two prefixes, non-hex address
        "black_start:5 black_end:6 black_duration:1",
        "    title           : black_start:5 black_end:6",
        "[Parsed_blackdetect_1 @ 0x1] black_start:5 black_end:6",
        " [blackdetect@tigabc @ 0x1] black_start:5 black_end:6",
        "[x @ 1] [blackdetect@tigabc @ 0x1] black_start:5 black_end:6",
        "[blackdetect@tigabc @ zz] black_start:5 black_end:6",
        "[Parsed_showinfo_0 @ 0x1] n:   2 pts:      9 pts_time:9",
        "n:   3 pts:     10 pts_time:10",
        "[Parsed_metadata_2 @ 0x1] lavfi.scene_score=0.9",
    ]:
        log.feed(ln)
    log.finish()
    assert list(log.pts) == [0, 1]
    assert log.black_raw == [{"start": 0.0, "end": 0.04, "duration": 0.04}]
    assert log.unparsed_count == 9


def test_sec4_tag_chain_names_every_filter():
    from video_mcp.filters import split_chain, tag_chain
    inst: dict[str, str] = {}
    chain = tag_chain("showinfo=checksum=0,select='gt(scene,0.3)',metadata=mode=print:key=lavfi.scene_score",
                      "tigX", inst)
    assert chain == ("showinfo@tigX=checksum=0,select@tigX='gt(scene,0.3)',"
                     "metadata@tigX=mode=print:key=lavfi.scene_score")
    assert inst == {"showinfo": "showinfo@tigX", "metadata": "metadata@tigX"}
    assert split_chain("a='x,y',b") == ["a='x,y'", "b"]


# ------------------------------------------------------------------------------------- 5. UNC paths
UNC_INPUTS = [r"\\192.0.2.10\share\x.mp4", "//192.0.2.10/share/x.mp4"]
if os.name == "nt":
    UNC_INPUTS += [r"\/192.0.2.10/share/x.mp4", r"/\192.0.2.10\share\x.mp4"]


@pytest.mark.parametrize("path", UNC_INPUTS)
def test_sec5_unc_refused_before_any_filesystem_call(tmp_path, monkeypatch, path):
    sb = P.Sandbox([str(tmp_path)], None)
    calls: list[str] = []

    def spy(name, orig):
        def f(*a, **k):
            calls.append(name)
            return orig(*a, **k)
        return f

    for mod, name in ((P.os.path, "realpath"), (P.os.path, "abspath"), (P.os, "stat"), (P.os, "lstat"),
                      (P.os, "open"), (P.os, "access"), (P.os.path, "exists"), (P.os.path, "isfile")):
        monkeypatch.setattr(mod, name, spy(name, getattr(mod, name)))
    t0 = time.perf_counter()
    with pytest.raises(ToolError) as ei:
        sb.input_file(path)
    assert time.perf_counter() - t0 < 1.0
    assert calls == []
    assert ei.value.code == "ARGUMENT_INVALID" and ei.value.details.get("reason") == "network_path"  # DX item 11


def test_sec5_unc_refused_over_mcp_quickly(tmp_path):
    with Client(["--root", str(tmp_path)]) as c:
        c.initialize()
        t0 = time.monotonic()
        r = c.call("probe", {"path": r"\\192.0.2.10\share\x.mp4"})
        assert time.monotonic() - t0 < 5.0  # includes the round trip; the refusal itself is immediate
        e = text_json(r)
        assert r["isError"] is True and e["code"] == "ARGUMENT_INVALID" and e["details"]["reason"] == "network_path"


def test_sec5_network_share_parsing():
    assert P.network_share("//Host/Share/x") == ("host", "share")
    assert P.network_share("relative/x") is None
    if os.name == "nt":
        assert P.network_share(r"\\HOST\Sh\x") == ("host", "sh")
        assert P.network_share(r"C:\x") is None


# ------------------------------------------------------------------------------------- 6. frames cap
@needs_ff
def test_sec6_frames_cap_holds_when_duration_lies(tmp_path):
    real = tmp_path / "real.mkv"
    _ff(["-f", "lavfi", "-i", "testsrc2=s=64x48:r=25:d=4", "-c:v", "ffv1", "-y", str(real)])
    b = bytearray(real.read_bytes())
    i = b.find(b"\x44\x89\x88")  # Matroska Segment Duration (8-byte float, ms)
    assert i > 0
    b[i + 3:i + 11] = struct.pack(">d", 50.0)  # claims 0.05 s; really 4 s (100 frames)
    (tmp_path / "lie.mkv").write_bytes(bytes(b))
    out = tmp_path / "out"
    with Client(["--root", str(tmp_path), "--out", str(out), "--max-output-frames", "20"]) as c:
        c.initialize()
        r = c.call("frames", {"path": "lie.mkv", "every": 0.04})
        e = text_json(r)
        assert r["isError"] is True and e["code"] == "RESOURCE_LIMIT", e
        assert e["details"]["partial_result"]["written"] == 20
    assert not list(out.rglob("*.png"))  # a failed call leaves no outputs


# ------------------------------------------------------------------------------------- 7. shutdown on EOF
SLEEPY_MC = textwrap.dedent('''
    import os, sys, time
    d = os.environ["SEC7_DIR"]
    n = len([x for x in os.listdir(d) if x.startswith("started")])
    with open(os.path.join(d, "started-%d-%d" % (n, os.getpid())), "w") as f:
        f.write(str(os.getpid()))
    time.sleep(300)
''')


def _sleepy_server(tmp_path: Path, stdout) -> tuple[subprocess.Popen, Path]:
    mc = tmp_path / "fakemc"
    (mc / "media_core").mkdir(parents=True)
    (mc / "media_core" / "__init__.py").write_text("")
    (mc / "media_core" / "__main__.py").write_text(SLEEPY_MC)
    root = tmp_path / "root"
    root.mkdir()
    (root / "clip.mp4").write_bytes(b"\x00" * 100)
    marks = tmp_path / "marks"
    marks.mkdir()
    p = subprocess.Popen([sys.executable, "-m", "video_mcp", "--root", str(root), "--media-core-path", str(mc),
                          "--workers", "1", "--timeout", "120"], stdin=subprocess.PIPE, stdout=stdout,
                         stderr=subprocess.DEVNULL, env=child_env({"SEC7_DIR": str(marks)}))
    return p, marks


def _send(p, obj) -> None:
    p.stdin.write((json.dumps(obj) + "\n").encode())
    p.stdin.flush()


def _wait_started(marks: Path, n: int = 1, seconds: float = 60) -> list[Path]:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        got = sorted(marks.glob("started-*"))
        if len(got) >= n:
            return got
        time.sleep(0.05)
    raise TimeoutError("the fake media-core did not start")


def test_sec7_eof_cancels_queued_and_inflight_calls(tmp_path):
    p, marks = _sleepy_server(tmp_path, subprocess.PIPE)
    try:
        _send(p, {"jsonrpc": "2.0", "id": 0, "method": "initialize",
                  "params": {"protocolVersion": "2025-06-18", "capabilities": {}}})
        assert json.loads(p.stdout.readline())["id"] == 0
        _send(p, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        for i in range(6):
            _send(p, {"jsonrpc": "2.0", "id": 100 + i, "method": "tools/call",
                      "params": {"name": "scan", "arguments": {"path": "clip.mp4"}}})
        first = _wait_started(marks)[0]
        t0 = time.monotonic()
        p.stdin.close()  # the client goes away
        p.wait(timeout=20)
        assert time.monotonic() - t0 < 10.0
        rest = p.stdout.read()
        assert b'"id": 10' not in rest and b'"id":10' not in rest  # cancelled calls send no response
        time.sleep(1.0)
        assert sorted(marks.glob("started-*")) == [first], "a queued call ran after the client left"
        child = int(first.read_text())
        assert not _pid_alive(child), "the in-flight call's process was not killed"
    finally:
        if p.poll() is None:
            p.kill()


def test_sec7_unread_stdout_does_not_wedge_shutdown(tmp_path):
    p, marks = _sleepy_server(tmp_path, subprocess.PIPE)
    try:
        _send(p, {"jsonrpc": "2.0", "id": 0, "method": "initialize",
                  "params": {"protocolVersion": "2025-06-18", "capabilities": {}}})
        # many responses that nobody reads: far more than any pipe buffer. Sent from a thread, because a
        # server wedged on its stdout also stops reading stdin.
        pad = "x" * 900

        def client():
            try:
                for i in range(600):
                    _send(p, {"jsonrpc": "2.0", "id": f"{i}-{pad}", "method": "ping"})
                p.stdin.close()
            except OSError:
                pass

        t0 = time.monotonic()
        th = threading.Thread(target=client, daemon=True)
        th.start()
        p.wait(timeout=30)  # TimeoutExpired = the server wedged
        assert time.monotonic() - t0 < 20.0
    finally:
        if p.poll() is None:
            p.kill()
        p.stdout.close()


def _pid_alive(pid: int) -> bool:
    end = time.monotonic() + 10
    while time.monotonic() < end:
        if os.name == "nt":
            import ctypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.OpenProcess.restype = ctypes.c_void_p
            h = k32.OpenProcess(0x1000, False, pid)
            if not h:
                return False
            code = ctypes.c_ulong()
            k32.GetExitCodeProcess(ctypes.c_void_p(h), ctypes.byref(code))
            k32.CloseHandle(ctypes.c_void_p(h))
            if code.value != 259:
                return False
        else:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return False
        time.sleep(0.1)
    return True
