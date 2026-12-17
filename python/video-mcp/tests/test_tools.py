"""Tool behaviour on generated media with known ground truth."""
from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess

import pytest

from conftest import MC_SRC, media_core_cmd, media_core_env, require_audio_commands
from mcp_client import Client, assert_protocol_only, text_json

pytestmark = pytest.mark.needs_ffmpeg

FRAME = 1 / 30


@pytest.fixture(scope="module")
def srv(media):
    c = Client(["--root", str(media["root"]), "--log-level", "INFO"])
    c.initialize()
    yield c
    assert c.close() == 0
    assert_protocol_only(c.lines)


def ok_json(res: dict) -> dict:
    assert res["isError"] is False, res["content"][0]["text"][:2000]
    return text_json(res)


def err_json(res: dict) -> dict:
    assert res["isError"] is True, res["content"][0]["text"][:2000]
    e = text_json(res)
    assert e["schema"] == "tig.error/v0"
    return e


# ------------------------------------------------------------------------ ffmpeg filter tools
def test_scenes_known_cuts(srv, media):
    truth = media["cuts"]
    env = ok_json(srv.call("scenes", {"path": "cuts.mp4"}))
    assert env["schema"] == "tig.media-result/v0" and env["command"] == "scenes" and env["status"] == "ok"
    r = env["result"]
    ts = [s["t"] for s in r["scenes"]]
    assert len(ts) == len(truth["cuts"]), r["scenes"]
    for got, want in zip(ts, truth["cuts"]):
        assert abs(got - want) <= truth["frame"], (got, want)
    for s in r["scenes"]:
        assert 0 < s["score"] <= 1 and s["pts"] is not None
    # container time is kept (not re-zeroed)
    assert abs(r["first_t"] - truth["offset"]) < 1e-9
    assert r["parsed_lines"] > 0 and r["unparsed_relevant_count"] == 0
    # a threshold above every score finds nothing: empty, still reports what was examined
    env = ok_json(srv.call("scenes", {"path": "cuts.mp4", "threshold": 1.0}))
    assert env["status"] == "empty" and env["result"]["frames"] == 120


def test_black_frozen_silence_known_segments(srv, media):
    t = media["segments"]
    fr = t["frame"]
    env = ok_json(srv.call("black_frames", {"path": "segments.mkv"}))
    segs = env["result"]["segments"]
    assert len(segs) == len(t["black"]), segs
    for s, (a, b) in zip(segs, t["black"]):
        assert abs(s["start"] - a) <= fr and abs(s["end_exclusive"] - b) <= fr
        assert abs(s["end"] - (b - fr)) <= fr           # last black frame
        assert abs(s["duration"] - (b - a)) <= fr
    env = ok_json(srv.call("frozen_frames", {"path": "segments.mkv", "min_duration": 0.5}))
    segs = env["result"]["segments"]
    assert len(segs) == len(t["frozen"]), segs
    for s, (a, b) in zip(segs, t["frozen"]):
        assert abs(s["start"] - a) <= fr and abs(s["end_exclusive"] - b) <= fr
        assert s["end"] <= s["end_exclusive"] and s["end"] >= s["start"]
    env = ok_json(srv.call("silences", {"path": "segments.mkv"}))
    segs = env["result"]["segments"]
    assert len(segs) == len(t["silence"]), segs
    for s, (a, b) in zip(segs, t["silence"]):
        assert abs(s["start"] - a) <= 0.010 and abs(s["end_exclusive"] - b) <= 0.010
        assert abs(s["duration"] - (b - a)) <= 0.010
    # no segments -> empty
    env = ok_json(srv.call("black_frames", {"path": "tone.mkv"}))
    assert env["status"] == "empty" and env["result"]["segments"] == [] and env["result"]["frames"] > 0
    # audio tool on a video-only file -> INPUT_NO_STREAM
    assert err_json(srv.call("silences", {"path": "noaudio.mp4"}))["code"] == "INPUT_NO_STREAM"


def test_segment_at_end_is_open_ended(srv, media, tmp_path):
    """A freeze that lasts to the end of the clip is reported, flagged open_ended (ffmpeg prints no end)."""
    env = ok_json(srv.call("frozen_frames", {"path": "cuts.mp4", "min_duration": 0.5}))
    segs = env["result"]["segments"]
    last = segs[-1]
    assert last["open_ended"] is True
    assert abs(last["start"] - (media["cuts"]["offset"] + 3.0)) <= FRAME
    assert abs(last["end"] - env["result"]["last_t"]) < 1e-9


# ------------------------------------------------------------------------ qc
def test_qc_targets_and_not_measured(srv, media):
    env = ok_json(srv.call("qc", {"path": "noaudio.mp4"}))
    checks = {c["check"]: c for c in env["result"]["checks"]}
    for name in ("loudness", "true_peak", "silence"):
        assert checks[name]["status"] == "not_measured" and checks[name]["measured"] is None
        assert "no audio" in checks[name]["reason"]
    assert env["result"]["verdict"] != "pass"
    assert checks["integrity"]["status"] == "pass"
    for c in checks.values():
        assert c["status"] in ("pass", "fail", "not_measured")

    require_audio_commands()
    loud = ok_json(srv.call("loudness", {"path": "tone.mkv"}))["result"]["integrated_lufs"]
    tp = ok_json(srv.call("true_peak", {"path": "tone.mkv"}))["result"]["true_peak_dbtp"]
    env = ok_json(srv.call("qc", {"path": "tone.mkv", "target_lufs": loud, "lufs_tolerance": 0.5,
                                  "max_true_peak_dbtp": tp + 0.5}))
    checks = {c["check"]: c for c in env["result"]["checks"]}
    assert checks["loudness"]["status"] == "pass" and abs(checks["loudness"]["measured"] - loud) < 1e-9
    assert checks["true_peak"]["status"] == "pass" and abs(checks["true_peak"]["measured"] - tp) < 1e-9
    assert env["result"]["verdict"] == "pass", checks
    # targets are honoured: a far-away loudness target and a strict peak fail with the same numbers
    env = ok_json(srv.call("qc", {"path": "tone.mkv", "target_lufs": loud - 10, "max_true_peak_dbtp": tp - 3}))
    checks = {c["check"]: c for c in env["result"]["checks"]}
    assert checks["loudness"]["status"] == "fail" and checks["true_peak"]["status"] == "fail"
    assert env["result"]["verdict"] == "fail"
    # the segments clip: black 1 s > 0 s allowed, silence 1.2 s > 1 s allowed
    env = ok_json(srv.call("qc", {"path": "segments.mkv"}))
    checks = {c["check"]: c for c in env["result"]["checks"]}
    assert checks["black"]["status"] == "fail" and abs(checks["black"]["measured"] - 1.0) <= FRAME
    assert checks["silence"]["status"] == "fail" and abs(checks["silence"]["measured"] - 1.2) <= 0.01
    env = ok_json(srv.call("qc", {"path": "segments.mkv", "max_black_s": 2, "max_silence_s": 2, "max_frozen_s": 2}))
    checks = {c["check"]: c for c in env["result"]["checks"]}
    assert checks["black"]["status"] == "pass" and checks["silence"]["status"] == "pass"


def test_qc_never_passes_unmeasured_loudness(srv, media, tmp_path):
    """Audio too short for integrated loudness -> not_measured, never pass."""
    require_audio_commands()
    ff = os.environ.get("TIG_FFMPEG") or shutil.which("ffmpeg")
    out = media["root"] / "short.mkv"
    subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=160x120:r=30:d=0.2",
                    "-f", "lavfi", "-i", "sine=f=1000:d=0.2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "pcm_s16le", str(out)], check=True)
    env = ok_json(srv.call("qc", {"path": "short.mkv"}))
    checks = {c["check"]: c for c in env["result"]["checks"]}
    assert checks["loudness"]["status"] == "not_measured"
    assert env["result"]["verdict"] != "pass"


# ------------------------------------------------------------------------ media-core delegation
def _direct(cmd: str, *args: str) -> dict:
    r = subprocess.run(media_core_cmd(cmd, *args, "--json"), capture_output=True, env=media_core_env(), timeout=600)
    return json.loads(r.stdout.decode("utf-8"))


def _same(mcp_env: dict, direct_env: dict) -> None:
    a, b = dict(mcp_env), dict(direct_env)
    pa, pb = dict(a.pop("params")), dict(b.pop("params"))
    pa.pop("out", None)
    pb.pop("out", None)
    assert pa == pb
    assert a == b


def test_media_core_delegation(srv, media, tmp_path):
    if not MC_SRC.is_dir():
        pytest.skip("media-core source not found")
    seg = os.path.realpath(media["segments"]["path"])
    av = os.path.realpath(media["av"]["path"])
    region = media["av"]["region"]
    cases = [
        ("probe", "probe", {"path": seg}, [seg]),
        ("scan", "scan", {"path": seg}, [seg]),
        ("motion_events", "motion-events", {"path": av, "region": region, "threshold": 10, "grid": 2},
         [av, "--region", ",".join(repr(float(v)) for v in region), "--threshold", "10.0", "--grid", "2"]),
        ("frames", "frames", {"path": seg, "times": [0.5, 1.5, 4.0]},
         [seg, "--times", "0.5,1.5,4.0", "--out", str(tmp_path / "fr")]),
        ("sheet", "sheet", {"path": seg, "every": 1.0, "cols": 2, "rows": 2},
         [seg, "--out", str(tmp_path / "sh"), "--cols", "2", "--rows", "2", "--every", "1.0",
          "--max-sheets", "20"]),  # the server caps max_sheets at 20 by default (review fix 6)
    ]
    from conftest import media_core_has
    if all(media_core_has(c) for c in ("loudness", "true-peak", "av-offset")):
        cases += [
            ("loudness", "loudness", {"path": seg}, [seg]),
            ("true_peak", "true-peak", {"path": seg}, [seg]),
            ("av_offset", "av-offset", {"path": av, "visual_times": [1.0, 2.5]}, [av, "--visual-times", "1.0,2.5"]),
        ]
    else:
        pytest.skip("media-core audio commands not available on this branch")
    for tool, cmd, args, argv in cases:
        mine = ok_json(srv.call(tool, args))
        theirs = _direct(cmd, *argv)
        assert theirs["schema"] == "tig.media-result/v0", theirs
        _same(mine, theirs)
    # media-core's own errors are passed through verbatim
    e = err_json(srv.call("motion_events", {"path": av, "region": [0.5, 0.5, 0.2, 0.9]}))
    assert e["tool"] == "tig-media" and e["code"] == "ARGUMENT_INVALID"


def test_av_offset_chain(srv, media):
    require_audio_commands()
    t = media["av"]
    me = ok_json(srv.call("motion_events", {"path": "av.mkv", "region": t["region"]}))
    starts = [e["start"] for e in me["result"]["events"]]
    assert len(starts) == len(t["flashes"])
    for got, want in zip(starts, t["flashes"]):
        assert abs(got - want) < 0.001
    av = ok_json(srv.call("av_offset", {"path": "av.mkv", "visual_events": me}))
    pairs = av["result"]["pairs"]
    assert len(pairs) == len(t["flashes"])
    for p in pairs:
        assert abs(p["offset"] - t["offset"]) <= 0.001, p
    # the result dict alone and the events list are accepted too
    av2 = ok_json(srv.call("av_offset", {"path": "av.mkv", "visual_events": me["result"]["events"]}))
    assert av2["result"]["pairs"] == pairs
    assert err_json(srv.call("av_offset", {"path": "av.mkv", "visual_events": {"result": {"events": []}}}))["code"] == "ARGUMENT_INVALID"
    assert err_json(srv.call("av_offset", {"path": "av.mkv"}))["code"] == "ARGUMENT_INVALID"


# ------------------------------------------------------------------------ images
def test_image_caps(media, tmp_path):
    root = str(media["root"])
    times = [0.2, 0.7, 1.2, 2.2, 3.2, 4.2]
    with Client(["--root", root, "--out", str(tmp_path / "o1")]) as c:
        c.initialize()
        res = c.call("frames", {"path": "segments.mkv", "times": times, "include_images": True})
        assert res["isError"] is False
        imgs = [x for x in res["content"] if x["type"] == "image"]
        assert len(imgs) == 4  # default cap
        for im in imgs:
            assert im["mimeType"] == "image/png"
            assert base64.b64decode(im["data"]).startswith(b"\x89PNG\r\n\x1a\n")
        note = text_json(res, 1)
        assert len(note["included"]) == 4 and len(note["skipped"]) == 2
        assert all("images per call" in s["reason"] for s in note["skipped"])
        # without include_images there are no image items
        res = c.call("frames", {"path": "segments.mkv", "times": times})
        assert [x["type"] for x in res["content"]] == ["text"]
        res = c.call("sheet", {"path": "segments.mkv", "every": 0.5, "include_images": True})
        assert len([x for x in res["content"] if x["type"] == "image"]) <= 4
    with Client(["--root", root, "--out", str(tmp_path / "o2"), "--max-image-bytes", "50", "--max-images", "2"]) as c:
        c.initialize()
        res = c.call("frames", {"path": "segments.mkv", "times": times, "include_images": True})
        assert [x for x in res["content"] if x["type"] == "image"] == []
        note = text_json(res, 1)
        assert note["limits"] == {"max_images": 2, "max_image_bytes": 50}
        assert len(note["skipped"]) == len(times)
    with Client(["--root", root, "--out", str(tmp_path / "o3"), "--max-images", "2"]) as c:
        c.initialize()
        res = c.call("frames", {"path": "segments.mkv", "times": times, "include_images": True})
        assert len([x for x in res["content"] if x["type"] == "image"]) == 2


# ------------------------------------------------------------------------ paths
def test_roots_enforced(media, tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    shutil.copy(media["segments"]["path"], outside / "secret.mkv")
    shutil.copy(media["segments"]["path"], root / "ok.mkv")
    (root / "sub").mkdir()
    links: list[str] = []
    try:
        os.symlink(outside / "secret.mkv", root / "link.mkv")
        links.append("link.mkv")
    except (OSError, NotImplementedError):
        pass
    try:
        os.symlink(outside, root / "dirlink", target_is_directory=True)
        links.append("dirlink/secret.mkv")
    except (OSError, NotImplementedError):
        if os.name == "nt":  # a directory junction needs no special privilege on Windows
            r = subprocess.run(["cmd", "/c", "mklink", "/J", str(root / "dirlink"), str(outside)],
                               capture_output=True)
            if r.returncode == 0:
                links.append("dirlink/secret.mkv")
    with Client(["--root", str(root)]) as c:
        c.initialize()
        assert c.call("probe", {"path": "ok.mkv"})["isError"] is False
        assert c.call("probe", {"path": str(root / "sub" / ".." / "ok.mkv")})["isError"] is False
        for p in (str(outside / "secret.mkv"), "../outside/secret.mkv", str(root / ".." / "outside" / "secret.mkv"),
                  "sub/../../outside/secret.mkv"):
            for tool, extra in (("probe", {}), ("scenes", {}), ("silences", {}), ("qc", {})):
                e = err_json(c.call(tool, {"path": p, **extra}))
                # an input path outside the roots is an INPUT error (DX item 11; was OUTPUT_UNSAFE)
                assert e["code"] == "ARGUMENT_INVALID" and e["details"]["reason"] == "outside_roots", (p, e)
        assert links, "no symlink or junction could be created to test an escape"
        if links:
            for p in links:
                e = err_json(c.call("probe", {"path": p}))
                assert e["code"] == "ARGUMENT_INVALID" and e["details"]["reason"] == "outside_roots"
        assert err_json(c.call("probe", {"path": "a\x00b.mkv"}))["code"] == "ARGUMENT_INVALID"
        assert err_json(c.call("probe", {"path": "sub"}))["code"] == "INPUT_NOT_A_FILE"
        assert err_json(c.call("probe", {"path": "nope.mkv"}))["code"] == "INPUT_NOT_FOUND"
        if os.name == "nt":
            assert err_json(c.call("probe", {"path": "ok.mkv:stream"}))["code"] == "ARGUMENT_INVALID"
            e = err_json(c.call("probe", {"path": "\\\\.\\NUL"}))
            assert e["code"] == "ARGUMENT_INVALID" and e["details"]["reason"] == "device_path"
        # outputs go only under the default out dir inside the first root
        env = ok_json(c.call("frames", {"path": "ok.mkv", "times": [1.0]}))
        out = env["params"]["out"]
        assert os.path.realpath(out).startswith(os.path.realpath(root / ".video-mcp-out"))


def test_output_write_error_is_exit2_class(media, tmp_path):
    blocker = tmp_path / "out-is-a-file"
    blocker.write_text("x")
    with Client(["--root", str(media["root"]), "--out", str(blocker)]) as c:
        c.initialize()
        e = err_json(c.call("frames", {"path": "segments.mkv", "times": [1.0]}))
        assert e["code"] == "OUTPUT_UNSAFE" and e["exit_code"] == 2


def test_non_ascii_paths(media, tmp_path):
    root = tmp_path / "جذر الوسائط"
    d = root / "فيديو تجربة"
    d.mkdir(parents=True)
    name = "مقطع ١ %d 100%.mkv"
    shutil.copy(media["segments"]["path"], d / name)
    rel = f"فيديو تجربة/{name}"
    with Client(["--root", str(root)]) as c:
        c.initialize()
        for tool, args in (("scenes", {}), ("black_frames", {}), ("frozen_frames", {}), ("silences", {})):
            env = ok_json(c.call(tool, {"path": rel, **args}))
            assert env["input"]["path"] == rel
        env = ok_json(c.call("probe", {"path": rel}))
        assert os.path.normcase(env["input"]["path"]) == os.path.normcase(os.path.realpath(d / name))
        env = ok_json(c.call("frames", {"path": rel, "times": [1.5], "include_images": True}))
        assert env["result"]["frames"][0]["t"] is not None
        env = ok_json(c.call("qc", {"path": rel}))
        assert env["input"]["path"] == rel and env["result"]["verdict"] in ("pass", "fail", "incomplete")
        assert c.close() == 0
    assert_protocol_only(c.lines)


def test_damaged_and_unsupported_inputs(media, tmp_path):
    root = tmp_path
    (root / "random.mp4").write_bytes(os.urandom(5000))
    (root / "empty.mp4").write_bytes(b"")
    with Client(["--root", str(root)]) as c:
        c.initialize()
        for tool in ("scenes", "black_frames", "silences", "qc", "probe"):
            for p in ("random.mp4", "empty.mp4"):
                e = err_json(c.call(tool, {"path": p}))
                assert e["exit_code"] == 2 and e["code"].startswith("INPUT_"), (tool, p, e)


def test_ffmpeg_missing_is_dependency_error(media, tmp_path):
    with Client(["--root", str(media["root"]), "--ffmpeg", str(tmp_path / "no-ffmpeg.exe")]) as c:
        c.initialize()
        e = err_json(c.call("scenes", {"path": "cuts.mp4"}))
        assert e["code"] == "DEPENDENCY_MISSING" and e["exit_code"] == 4


def test_resource_limit_and_partial_passthrough(srv, media, tmp_path):
    """media-core's exit 6 (RESOURCE_LIMIT) is an isError result that keeps its partial result."""
    e = err_json(srv.call("scan", {"path": "segments.mkv", "max_frames": 5}))
    assert e["code"] == "RESOURCE_LIMIT" and e["exit_code"] == 6
    assert "partial_result" in e["details"]


def test_truncated_input_never_crashes(srv, media):
    data = media["segments"]["path"].read_bytes()
    trunc = media["root"] / "truncated.mkv"
    trunc.write_bytes(data[: int(len(data) * 0.6)])
    for tool in ("scenes", "black_frames", "frozen_frames", "silences", "qc"):
        res = srv.call(tool, {"path": "truncated.mkv"})
        env = text_json(res)
        if res["isError"]:
            assert env["exit_code"] == 2, env
            continue
        assert env["status"] in ("ok", "partial", "empty")
        for s in (env["result"].get("segments") or []) if tool != "qc" else []:
            assert s["end"] is None or s["end"] >= s["start"]


@pytest.mark.slow
def test_qc_measurement_60s_1080p(tmp_path):
    """The qc measurement (docs/measurements/video-mcp.md): tree peak < 300 MB, flat 10 s vs 60 s."""
    import sys
    from conftest import HERE, child_env
    r = subprocess.run([sys.executable, str(HERE / "perf" / "measure_qc.py"), "10", "60"], capture_output=True,
                       env=child_env({"VIDEO_MCP_PERF_DIR": str(tmp_path)}), timeout=3600)
    assert r.returncode == 0, r.stderr.decode(errors="replace")[-2000:]
    rows = json.loads((tmp_path / "measure_qc.json").read_text())["rows"]
    short, long_ = rows
    assert long_["tree_peak_bytes"] < 300 * 2**20
    assert long_["tree_peak_bytes"] <= short["tree_peak_bytes"] * 1.2
    assert all(c[1] != "not_measured" for c in long_["checks"])
