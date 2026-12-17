"""Acceptance tests for media-core video (specs/media-core-video.md section 7) plus adversarial tests."""
from __future__ import annotations

import json
import math
import os
import shutil
import sys

import pytest

import video_gen as gen
from common.measure import cli_env
from video_helpers import read_png, run_cli

pytestmark = pytest.mark.needs_ffmpeg
TOL = 0.001  # 1 ms
REGION = ",".join(str(v) for v in gen.REGION)


def _api():
    from media_core.video import api
    return api


def _check_identity_times(clip):
    frames = list(_api().iter_frames(clip.path))
    ids = []
    for fr in frames:
        n = gen.read_identity(fr.luma)
        assert n is not None, f"frame {fr.index}: identity unreadable"
        ids.append(n)
        assert abs(fr.t - float(clip.times[n])) <= TOL, f"frame id {n}: t={fr.t} truth={float(clip.times[n])}"
        assert fr.pts is not None and fr.time_base
    assert ids == list(range(clip.n_frames)), "every frame present, once, in order"
    ts = [f.t for f in frames]
    assert all(b > a for a, b in zip(ts, ts[1:]))


def _check_events(clip, js, region_px=gen.REGION_PX):
    truth = clip.truth_events(region_px)
    assert truth, "fixture must contain events"
    ev = js["result"]["events"]
    assert len(ev) == len(truth), f"events {[(e['start'], e['end']) for e in ev]} truth {truth}"
    for e, (ts, te) in zip(ev, truth):
        assert abs(e["start"] - float(ts)) <= TOL, (e, float(ts))
        assert abs(e["end"] - float(te)) <= TOL, (e, float(te))
        assert e["end"] >= e["start"] and e["start"] <= e["peak_t"] <= e["end"]
        assert e["t_resolution"] > 0


# ---------------------------------------------------------------------------------------------- timing
def test_vfr_frame_times_match_identity(vfr_clip):
    gaps = [float(b - a) for a, b in zip(vfr_clip.times, vfr_clip.times[1:])]
    assert min(gaps) < 0.008 and max(gaps) > 0.09, "fixture spans ~4..100 ms intervals"
    _check_identity_times(vfr_clip)


@pytest.mark.parametrize("rate", gen.RATES)
def test_cfr_frame_times_all_rates(cfr_clips, rate):
    _check_identity_times(cfr_clips[rate])


def test_motion_events_vfr(vfr_clip):
    rc, js, err, _ = run_cli("motion-events", vfr_clip.path, "--region", REGION, "--json")
    assert rc == 0, err
    assert js["status"] == "ok" and js["result"]["region_px"] == list(gen.REGION_PX)
    _check_events(vfr_clip, js)


@pytest.mark.parametrize("rate", gen.RATES)
def test_motion_events_cfr_all_rates(cfr_clips, rate):
    clip = cfr_clips[rate]
    rc, js, err, _ = run_cli("motion-events", clip.path, "--region", REGION, "--json")
    assert rc == 0, err
    _check_events(clip, js)
    assert js["result"]["decode_errors"] == 0 and js["result"]["discontinuities"] == 0


def test_motion_events_api_matches_cli(clip30):
    res = _api().motion_events(clip30.path, gen.REGION)
    rc, js, _, _ = run_cli("motion-events", clip30.path, "--region", REGION, "--json")
    assert rc == 0 and res["events"] == js["result"]["events"]


def test_motion_events_empty(static_clip):
    rc, js, err, _ = run_cli("motion-events", static_clip.path, "--region", REGION, "--json")
    assert rc == 0, err
    assert js["status"] == "empty" and js["result"]["events"] == []
    assert js["result"]["frames"] == static_clip.n_frames and js["result"]["duration"] > 0
    rc, js, _, _ = run_cli("motion-events", static_clip.path, "--region", REGION, "--json", "--fail-empty")
    assert rc == 5 and js["status"] == "empty"


# ---------------------------------------------------------------------------------------------- bad inputs
def _assert_error(rc, js, err, exit_code, code=None):
    assert rc == exit_code, (rc, js, err)
    assert js is not None and js["schema"] == "tig.error/v0" and js["exit_code"] == exit_code
    if code:
        assert js["code"] == code, js
    assert "Traceback" not in err
    assert err.strip() and len(err.strip().splitlines()) == 1, f"one-line message expected: {err!r}"


def test_bad_inputs_exit_2(tmp_path, moov_at_end_clip):
    zero = tmp_path / "zero.mp4"
    zero.write_bytes(b"")
    cut = gen.derived(moov_at_end_clip.path, "cutindex", gen.truncate_at(0.6))
    cases = {"missing": str(tmp_path / "nope.mp4"), "zero": str(zero), "random": gen.random_bytes_file(),
             "cut_index": cut, "directory": str(tmp_path)}
    for name, path in cases.items():
        for cmd in (["motion-events", path, "--region", REGION], ["scan", path], ["probe", path]):
            rc, js, err, _ = run_cli(*cmd, "--json")
            _assert_error(rc, js, err, 2)
            assert js["code"].startswith("INPUT_"), (name, js)
    rc, js, err, _ = run_cli("scan", cases["missing"], "--json")
    assert js["code"] == "INPUT_NOT_FOUND"
    rc, js, err, _ = run_cli("scan", cases["directory"], "--json")
    assert js["code"] == "INPUT_NOT_A_FILE"
    rc, js, err, _ = run_cli("scan", cut, "--json")
    assert js["code"] == "INPUT_UNREADABLE" and js["details"].get("reason")


def test_truncated_partial_exit_3(faststart_clip):
    path = gen.derived(faststart_clip.path, "trunc", gen.truncate_at(0.6))
    rc, js, err, _ = run_cli("scan", path, "--json")
    assert rc == 3, err
    r = js["result"]
    assert js["status"] == "partial" and r["truncated"] is True
    assert 0 < r["frames"] < r["declared_frames"] == faststart_clip.n_frames
    assert any(w["code"] == "TRUNCATED" for w in js["warnings"])
    rc, js, err, _ = run_cli("motion-events", path, "--region", REGION, "--json")
    assert rc == 3 and js["status"] == "partial" and 0 < js["result"]["frames"] < faststart_clip.n_frames
    assert js["warnings"]


def test_corrupt_middle_reported(faststart_clip):
    path = gen.derived(faststart_clip.path, "corrupt", gen.corrupt_middle())
    rc, js, err, _ = run_cli("motion-events", path, "--region", REGION, "--json")
    assert rc == 3, err
    r = js["result"]
    assert r["decode_errors"] > 0 or r["discontinuities"] > 0
    assert js["warnings"]
    for e in r["events"]:
        assert e["end"] >= e["start"]
    starts = [e["start"] for e in r["events"]]
    assert starts == sorted(starts)
    ts = [f.t for f in _api().iter_frames(path)]
    assert ts and all(b > a for a, b in zip(ts, ts[1:])), "times monotonic"
    rc, js, err, _ = run_cli("scan", path, "--json")
    assert rc == 3 and (js["result"]["decode_errors"] > 0 or js["result"]["discontinuity_count"] > 0)


@pytest.mark.parametrize("n", [1, 2, 3])
def test_short_clips(n):
    clip = gen.cfr_clip("30", n, gen.Scene([], static=True), name=f"short{n}")
    rc, js, err, _ = run_cli("scan", clip.path, "--json")
    assert rc == 0, err
    assert js["result"]["frames"] == n and js["result"]["decode_errors"] == 0
    rc, js, err, _ = run_cli("motion-events", clip.path, "--region", REGION, "--json")
    assert rc == 0, err
    assert js["status"] == "empty" and js["result"]["frames"] == n
    assert js["result"]["scored_frames"] == n - 1
    ids = [gen.read_identity(f.luma) for f in _api().iter_frames(clip.path)]
    assert ids == list(range(n))


def test_non_ascii_path_piped_stdout(tmp_path, clip30):
    d = tmp_path / "مجلد تجربة"
    d.mkdir()
    p = d / "فيديو قصير.mp4"
    shutil.copyfile(clip30.path, p)
    env = cli_env()
    env.pop("PYTHONIOENCODING", None)  # the tool must set UTF-8 itself
    env.pop("PYTHONUTF8", None)
    rc, js, err, _ = run_cli("motion-events", str(p), "--region", REGION, "--json", env=env)
    assert rc == 0, err
    assert js["input"]["path"] == str(p)
    assert len(js["result"]["events"]) == len(clip30.truth_events())
    rc, _, err, out = run_cli("probe", str(p), env=env)
    assert rc == 0, err
    rc, js, err, _ = run_cli("frames", str(p), "--times", "0.5", "--out", str(d / "إطارات"), "--json", env=env)
    assert rc == 0, err
    assert os.path.exists(os.path.join(str(d / "إطارات"), js["result"]["frames"][0]["file"]))


def test_no_video_stream():
    path = gen.audio_only_file()
    for cmd in (["motion-events", path, "--region", REGION], ["scan", path]):
        rc, js, err, _ = run_cli(*cmd, "--json")
        _assert_error(rc, js, err, 2, "INPUT_NO_STREAM")
    rc, js, err, _ = run_cli("probe", path, "--json")
    assert rc == 0 and js["result"]["has_video"] is False and js["result"]["has_audio"] is True


def test_ffmpeg_missing_exit_4(clip30, tmp_path):
    missing = str(tmp_path / "no-ffmpeg-here.exe")
    for cmd in (["motion-events", clip30.path, "--region", REGION], ["scan", clip30.path]):
        rc, js, err, _ = run_cli(*cmd, "--json", env_extra={"TIG_FFMPEG": missing})
        _assert_error(rc, js, err, 4, "DEPENDENCY_MISSING")
    rc, js, err, _ = run_cli("scan", clip30.path, "--json", "--ffprobe", missing)
    _assert_error(rc, js, err, 4, "DEPENDENCY_MISSING")


def test_help_without_ffmpeg(tmp_path):
    env = cli_env()
    for k in ("TIG_FFMPEG", "TIG_FFPROBE"):
        env.pop(k, None)
    env["PATH"] = str(tmp_path)  # nothing on PATH
    for args in (["--help"], ["motion-events", "--help"], ["scan", "--help"], ["frames", "--help"],
                 ["sheet", "--help"], ["probe", "--help"]):
        rc, _, err, out = run_cli(*args, env=env)
        assert rc == 0, (args, err)
        assert "usage" in out.lower()
    rc, js, err, _ = run_cli("motion-events", "x.mp4", "--region", "0.5,0.5,0.1,0.9", "--json", env=env)
    _assert_error(rc, js, err, 2, "ARGUMENT_INVALID")


@pytest.mark.parametrize("region", ["0.5,0.5,0.4,0.9", "0.1,0.6,0.9,0.6", "a,b,c,d", "0,0,1", "0,0,1,1,1",
                                    "-0.1,0,1,1", "0,0,1.5,1", "nan,0,1,1", "", "0.2;0.2;0.4;0.4"])
def test_region_argument_validation(clip30, region):
    # "--region=<value>" so a leading "-" reaches the region parser instead of argparse's option parsing
    rc, js, err, _ = run_cli("motion-events", clip30.path, f"--region={region}", "--json")
    _assert_error(rc, js, err, 2, "ARGUMENT_INVALID")
    # the space-separated form also exits 2 with an ARGUMENT_INVALID object (argparse may print its usage)
    rc, js, err, _ = run_cli("motion-events", clip30.path, "--region", region, "--json")
    assert rc == 2 and js["code"] == "ARGUMENT_INVALID" and "Traceback" not in err


# ---------------------------------------------------------------------------------------------- outputs
def test_frames_exact_selection(vfr_clip, tmp_path):
    clip = vfr_clip
    t = [float(x) for x in clip.times]
    picks = [5, 6, 40, 41, 77, clip.n_frames - 1]
    reqs, expect = [], []
    for n in picks:
        reqs.append(t[n]); expect.append(n)                       # exactly at a frame
        if n + 1 < clip.n_frames:
            mid = (t[n] + t[n + 1]) / 2
            reqs.append(mid); expect.append(n)                    # between frames -> the earlier one
            reqs.append(t[n + 1] - 2e-5); expect.append(n)        # just before the next frame
    reqs += [t[0] - 0.5, t[-1] + 0.5]
    expect += [None, None]
    out = tmp_path / "frames"
    rc, js, err, _ = run_cli("frames", clip.path, "--times", ",".join(repr(x) for x in reqs), "--out", str(out),
                             "--json")
    assert rc == 0, err
    res = js["result"]["frames"]
    assert len(res) == len(reqs)
    for req, exp, item in zip(reqs, expect, res):
        assert item["requested"] == req
        if exp is None:
            assert item["t"] is None and item["file"] is None and item["index"] is None
            continue
        assert item["t"] <= req
        assert abs(item["t"] - t[exp]) <= TOL
        img = read_png(os.path.join(str(out), item["file"]))
        assert img.shape == (gen.H, gen.W, 3)
        assert gen.read_identity(img) == exp, (req, item)
    assert any(w["code"] == "OUT_OF_RANGE" and w["count"] == 2 for w in js["warnings"])
    # the tool's own reported times select exactly their frame
    frames = list(_api().iter_frames(clip.path))
    sel = [frames[i] for i in (0, 9, 50, len(frames) - 1)]
    out2 = tmp_path / "frames2"
    rc, js, err, _ = run_cli("frames", clip.path, "--times", ",".join(repr(f.t) for f in sel), "--out", str(out2),
                             "--width", "160", "--json")
    assert rc == 0, err
    for f, item in zip(sel, js["result"]["frames"]):
        assert item["index"] == f.index and item["t"] == f.t
        img = read_png(os.path.join(str(out2), item["file"]))
        assert img.shape[1] == 160
        assert gen.read_identity(img, scale=0.5) == gen.read_identity(f.luma)


def test_frames_every(clip30, tmp_path):
    rc, js, err, _ = run_cli("frames", clip30.path, "--every", "0.5", "--out", str(tmp_path / "e"), "--json")
    assert rc == 0, err
    items = js["result"]["frames"]
    last = float(clip30.times[-1])
    assert len(items) == math.floor(last / 0.5) + 1
    for k, it in enumerate(items):
        assert abs(it["requested"] - 0.5 * k) < 1e-9 and it["t"] <= it["requested"]
        img = read_png(os.path.join(str(tmp_path / "e"), it["file"]))
        n = gen.read_identity(img)
        assert float(clip30.times[n]) <= it["requested"] < float(clip30.times[n]) + 1 / 30 + 1e-9


def test_sheet_cells_labeled(clip30, tmp_path):
    out = tmp_path / "sheet"
    rc, js, err, _ = run_cli("sheet", clip30.path, "--out", str(out), "--cols", "3", "--rows", "2",
                             "--every", "0.25", "--width", "160", "--json")
    assert rc == 0, err
    r = js["result"]
    last = float(clip30.times[-1])
    n_cells = math.floor(last / 0.25) + 1
    assert len(r["cells"]) == n_cells
    assert len(r["sheets"]) == math.ceil(n_cells / 6)
    with open(out / "sheet.json", encoding="utf-8") as f:
        sj = json.load(f)
    assert sj["cells"] == r["cells"] and sj["sheets"] == r["sheets"]
    images = {s["file"]: read_png(os.path.join(str(out), s["file"])) for s in r["sheets"]}
    for s in r["sheets"]:
        assert images[s["file"]].shape[:2] == (s["height"], s["width"])
    for i, c in enumerate(r["cells"]):
        assert c["sheet"] == r["sheets"][i // 6]["file"]
        assert (c["row"], c["col"]) == divmod(i % 6, 3)
        img = images[c["sheet"]]
        x0, y0, x1, y1 = c["label_box"]
        band = img[y0:y1, x0:x1]
        assert (band == 255).any(axis=2).sum() > 20, f"cell {i}: timestamp block blank"
        cell = img[c["y"]:c["y"] + c["h"], c["x"]:c["x"] + c["w"]]
        n = gen.read_identity(cell, scale=c["w"] / gen.W)
        assert n is not None and c["t"] <= c["requested"]
        assert abs(float(clip30.times[n]) - c["t"]) <= TOL
    # labels differ between cells with different times
    labels = [c["label"] for c in r["cells"]]
    assert len(set(labels)) == len(labels)


def test_sheet_all_frames_spill(static_clip, tmp_path):
    rc, js, err, _ = run_cli("sheet", static_clip.path, "--out", str(tmp_path / "s"), "--cols", "4", "--rows", "4",
                             "--start", "0.5", "--end", "1.0", "--json")
    assert rc == 0, err
    cells = js["result"]["cells"]
    expect = [n for n in range(static_clip.n_frames) if 0.5 <= float(static_clip.times[n]) <= 1.0]
    assert len(cells) == len(expect) and len(js["result"]["sheets"]) == math.ceil(len(expect) / 16)


def test_scan_vfr_flag(vfr_clip, cfr_clips):
    rc, js, err, _ = run_cli("scan", vfr_clip.path, "--json")
    assert rc == 0, err
    assert js["result"]["vfr"] is True and js["result"]["frames"] == vfr_clip.n_frames
    assert js["result"]["decode_errors"] == 0
    fi = js["result"]["frame_interval"]
    assert fi["min"] < 0.008 and fi["max"] > 0.09
    for rate, clip in cfr_clips.items():
        rc, js, err, _ = run_cli("scan", clip.path, "--json")
        assert rc == 0, (rate, err)
        r = js["result"]
        assert r["vfr"] is False, rate
        assert r["frames"] == clip.n_frames and r["decode_errors"] == 0 and r["truncated"] is False
        assert abs(r["frame_interval"]["median"] - float(clip.times[1])) <= 1e-4


def test_max_frames_resource_limit(clip30):
    for cmd in (["motion-events", clip30.path, "--region", REGION], ["scan", clip30.path]):
        rc, js, err, _ = run_cli(*cmd, "--max-frames", "10", "--json")
        _assert_error(rc, js, err, 6, "RESOURCE_LIMIT")
        assert js["details"]["partial_result"]["frames"] == 10
    rc, js, err, _ = run_cli("scan", clip30.path, "--max-frames", str(clip30.n_frames), "--json")
    assert rc == 0, "a cap equal to the frame count is not reached"


def test_output_never_overwrites(clip30, tmp_path):
    out = str(tmp_path / "o")
    rc, js, err, _ = run_cli("frames", clip30.path, "--times", "0.5,1.0", "--out", out, "--json")
    assert rc == 0, err
    f = os.path.join(out, js["result"]["frames"][0]["file"])
    before = os.path.getmtime(f), os.path.getsize(f)
    rc, js, err, _ = run_cli("frames", clip30.path, "--times", "0.7,1.0", "--out", out, "--json")
    _assert_error(rc, js, err, 2, "OUTPUT_EXISTS")
    assert (os.path.getmtime(f), os.path.getsize(f)) == before
    rc, js, err, _ = run_cli("frames", clip30.path, "--times", "0.7,1.0", "--out", out, "--overwrite", "--json")
    assert rc == 0, err
    rc, js, err, _ = run_cli("sheet", clip30.path, "--out", out, "--every", "1", "--json")
    assert rc == 0, err
    rc, js, err, _ = run_cli("sheet", clip30.path, "--out", out, "--every", "1", "--json")
    _assert_error(rc, js, err, 2, "OUTPUT_EXISTS")
    rc, js, err, _ = run_cli("sheet", clip30.path, "--out", out, "--every", "1", "--overwrite", "--json")
    assert rc == 0, err
    rc, js, err, _ = run_cli("frames", clip30.path, "--times", "0.5", "--out", f, "--json")
    _assert_error(rc, js, err, 2, "OUTPUT_UNSAFE")


# ---------------------------------------------------------------------------------------------- adversarial
def test_absurd_thresholds(clip30):
    rc, js, err, _ = run_cli("motion-events", clip30.path, "--region", REGION, "--threshold", "1e9", "--json")
    assert rc == 0 and js["status"] == "empty", err
    for bad in ("-1", "nan", "inf"):
        rc, js, err, _ = run_cli("motion-events", clip30.path, "--region", REGION, "--threshold", bad, "--json")
        _assert_error(rc, js, err, 2, "ARGUMENT_INVALID")
    rc, js, err, _ = run_cli("motion-events", clip30.path, "--region", REGION, "--threshold", "0", "--json")
    assert rc == 0, err
    ev = js["result"]["events"]
    assert len(ev) == 1 and ev[0]["frames"] == clip30.n_frames - 1
    assert abs(ev[0]["start"] - float(clip30.times[1])) <= TOL and abs(ev[0]["end"] - float(clip30.times[-1])) <= TOL
    for args in (["--gap", "-1"], ["--grid", "0"], ["--grid", "17"], ["--min-frames", "0"], ["--max-frames", "0"]):
        rc, js, err, _ = run_cli("motion-events", clip30.path, "--region", REGION, *args, "--json")
        _assert_error(rc, js, err, 2, "ARGUMENT_INVALID")


def test_min_frames_drops_short(clip30):
    rc, js, err, _ = run_cli("motion-events", clip30.path, "--region", REGION, "--min-frames", "100", "--json")
    assert rc == 0 and js["status"] == "empty" and js["result"]["dropped_short"] == len(clip30.truth_events())


def test_one_pixel_region(clip30):
    px = (150, 150, 151, 151)
    region = f"{150 / 320},{150 / 240},{150.4 / 320},{150.3 / 240}"
    rc, js, err, _ = run_cli("motion-events", clip30.path, "--region", region, "--grid", "16", "--json")
    assert rc == 0, err
    assert js["result"]["region_px"] == list(px) and js["result"]["grid"] == [1, 1]
    _check_events(clip30, js, px)


@pytest.mark.parametrize("grid,threshold", [(1, 2.0), (16, 8.0)])
def test_grid_extremes(clip30, grid, threshold):
    rc, js, err, _ = run_cli("motion-events", clip30.path, "--region", REGION, "--grid", str(grid),
                             "--threshold", str(threshold), "--json")
    assert rc == 0, err
    assert js["result"]["grid"] == [grid, grid]
    _check_events(clip30, js)


def test_region_on_edge(clip30):
    rc, js, err, _ = run_cli("motion-events", clip30.path, "--region", "0.9,0.9,1,1", "--json")
    assert rc == 0 and js["result"]["region_px"] == [288, 216, 320, 240] and js["status"] == "empty", err
    rc, js, err, _ = run_cli("motion-events", clip30.path, "--region", "0.999,0.999,1,1", "--json")
    assert rc == 0 and js["result"]["region_px"] == [319, 239, 320, 240], err
    # the identity code along the top edge changes every frame: a top-left edge region sees it
    rc, js, err, _ = run_cli("motion-events", clip30.path, "--region", "0,0,0.05,0.05", "--json")
    assert rc == 0 and js["result"]["region_px"] == [0, 0, 16, 12], err
    assert len(js["result"]["events"]) == 1


def test_pts_backwards_discontinuity():
    path, na, nb = gen.backwards_pts_ts()
    rc, js, err, _ = run_cli("scan", path, "--json")
    assert rc == 3, err
    r = js["result"]
    assert js["status"] == "partial" and r["frames"] == na + nb
    assert r["discontinuity_count"] == nb and r["kept_frames"] == na
    d0 = r["discontinuities"][0]
    assert d0["t"] < d0["prev_t"]
    assert any(w["code"] == "DISCONTINUITY" and w["count"] == nb for w in js["warnings"])
    frames = list(_api().iter_frames(path))
    assert [gen.read_identity(f.luma) for f in frames] == list(range(na))
    assert all(b.t > a.t for a, b in zip(frames, frames[1:]))
    rc, js, err, _ = run_cli("motion-events", path, "--region", REGION, "--json")
    assert rc == 3 and js["result"]["discontinuities"] == nb


def test_times_match_ffprobe_and_not_rezeroed():
    """MPEG-TS starts at a non-zero time (muxer delay + 5 s setpts shift): times are not re-zeroed and equal
    ffprobe's own per-frame timestamps."""
    clip = gen.cfr_clip("30", 30, gen.Scene([], static=True), ext="ts", name="seg_a",
                        extra=["-vf", "setpts=PTS+5/TB"])
    ref = gen.ffprobe_frame_times(clip.path)
    ts = [f.t for f in _api().iter_frames(clip.path)]
    assert len(ts) == len(ref) == 30
    assert ts[0] > 5.0
    assert all(abs(a - b) < 1e-6 for a, b in zip(ts, ref))
    pr = _api().probe(clip.path)
    assert abs(pr["streams"][0]["start_time"] - ts[0]) < 1e-6


def test_bframes_presentation_order():
    clip = gen.cfr_clip("30", 60, gen.standard_scene(30, 60), name="bframes",
                        codec=["-c:v", "libx264", "-preset", "medium", "-crf", "16", "-bf", "3",
                               "-pix_fmt", "yuv420p"])
    frames = list(_api().iter_frames(clip.path))
    ids = [gen.read_identity(f.luma) for f in frames]
    assert ids == list(range(60))
    off = frames[0].t - float(clip.times[0])
    for f, n in zip(frames, ids):
        assert abs(f.t - off - float(clip.times[n])) <= TOL


def test_odd_size_and_rotation_metadata():
    path = gen.odd_size_rotated()
    rc, js, err, _ = run_cli("probe", path, "--json")
    assert rc == 0, err
    v = [s for s in js["result"]["streams"] if s["type"] == "video"][0]
    assert (v["width"], v["height"]) == (641, 359) and abs(abs(v["rotation"]) - 90) < 1e-6
    assert js["result"]["rotation_applied"] is False
    rc, js, err, _ = run_cli("motion-events", path, "--region", "0,0,1,1", "--json")
    assert rc == 0, err
    assert js["result"]["region_px"] == [0, 0, 641, 359] and (js["result"]["width"], js["result"]["height"]) == (641, 359)
    rc, js, err, _ = run_cli("motion-events", path, "--region", "0.5,0.5,1,1", "--json")
    assert js["result"]["region_px"] == [320, 179, 641, 359]
    f0 = next(iter(_api().iter_frames(path)))
    assert f0.luma.shape == (359, 641) and gen.read_identity(f0.luma) == 0


def test_probe_fields(vfr_clip, clip30):
    rc, js, err, _ = run_cli("probe", vfr_clip.path, "--json")
    assert rc == 0, err
    r = js["result"]
    assert r["has_video"] and not r["has_audio"] and r["vfr_suspected"] is True
    v = r["streams"][0]
    for k in ("index", "type", "codec", "time_base", "start_time", "r_frame_rate", "avg_frame_rate",
              "declared_frames", "width", "height"):
        assert k in v
    assert js["input"]["sha256"] and js["input"]["size"] == os.path.getsize(vfr_clip.path)
    rc, js, err, _ = run_cli("probe", clip30.path, "--json", "--no-hash")
    assert rc == 0 and js["result"]["vfr_suspected"] is False and js["input"]["sha256"] is None


def test_human_output(clip30):
    rc, js, err, out = run_cli("motion-events", clip30.path, "--region", REGION)
    assert rc == 0 and "event(s)" in out and not out.lstrip().startswith("{")


def test_iter_frames_region_and_width(clip30):
    f = next(iter(_api().iter_frames(clip30.path, region=(0, 0, 0.5, 0.5), width=80)))
    assert f.luma.shape == (60, 80) and f.luma.dtype.name == "uint8"


# ---------------------------------------------------------------------------------------------- memory
@pytest.mark.slow
def test_memory_flat_long_1080p():
    from common.measure import cli, run_measured
    rows = {}
    for secs in (10, 60):
        path = gen.long_1080p60(secs)
        for cmd in ("motion-events", "scan"):
            args = [cmd, path, "--json", "--no-hash"] + (["--region", "0,0,1,1"] if cmd == "motion-events" else [])
            m = run_measured(cli(*args), env=cli_env(), timeout=1800)
            assert m.returncode in (0, 5), m.stderr[-2000:]
            js = json.loads(m.stdout)
            assert js["result"]["frames"] == 60 * secs
            rows[(cmd, secs)] = (m.peak_rss_bytes, m.wall_s)
    os.makedirs(gen.GEN_DIR, exist_ok=True)
    with open(os.path.join(gen.GEN_DIR, "memory-measurements.json"), "w", encoding="utf-8") as f:
        json.dump({f"{c}-{s}s": {"peak_rss_bytes": p, "wall_s": w} for (c, s), (p, w) in rows.items()}, f, indent=1)
    sys.stderr.write(f"memory rows: {rows}\n")
    for cmd in ("motion-events", "scan"):
        p10, p60 = rows[(cmd, 10)][0], rows[(cmd, 60)][0]
        assert p60 < 300 * 1024 * 1024, f"{cmd}: peak {p60 / 2**20:.1f} MB at 60 s"
        assert abs(p60 - p10) <= 0.2 * p10, f"{cmd}: 10 s {p10 / 2**20:.1f} MB vs 60 s {p60 / 2**20:.1f} MB"
