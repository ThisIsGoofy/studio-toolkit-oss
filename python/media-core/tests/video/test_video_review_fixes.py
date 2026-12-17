"""Regression tests for the independent review of Stream A (see an internal stream report, not published, "Review fixes")."""
from __future__ import annotations

import hashlib
import os
import shutil

import numpy as np
import pytest

import video_gen as gen
from video_helpers import read_png, run_cli

pytestmark = pytest.mark.needs_ffmpeg
REGION = ",".join(str(v) for v in gen.REGION)
VP9 = ["-c:v", "libvpx-vp9", "-b:v", "0", "-crf", "30", "-deadline", "realtime", "-cpu-used", "8",
       "-pix_fmt", "yuv420p"]


def _api():
    from media_core.video import api
    return api


# 1 -------------------------------------------------------------------------------------- resolution change
def test_resolution_change_pixels_and_count():
    path = gen.resolution_change_ts()
    frames = list(_api().iter_frames(path))
    assert len(frames) == 60, "every frame of both segments, no silent short read"
    ids = []
    for f in frames:
        assert f.luma.shape == (240, 320), "frames pinned to the first decoded size"
        n = gen.read_identity(f.luma)
        if n is None:  # second segment: identity blocks were drawn at 640x480, now half size
            n = gen.read_identity(f.luma, scale=0.5)
        ids.append(n)
    assert ids == list(range(60)), "pixels stay paired with their own frame"
    assert all(b.t > a.t for a, b in zip(frames, frames[1:]))
    rc, js, err, _ = run_cli("scan", path, "--json")
    assert rc == 3, err
    r = js["result"]
    assert r["frames"] == 60
    codes = {w["code"]: w for w in js["warnings"]}
    assert "RESOLUTION_CHANGED" in codes and "640x480" in codes["RESOLUTION_CHANGED"]["message"]
    assert "FRAME_PIPE" not in codes
    assert not any("muxer" in s.lower() for s in r["error_samples"]), "muxer messages are not input damage"
    rc, js, err, _ = run_cli("motion-events", path, "--region", "0,0,0.05,0.05", "--json")
    assert rc == 3 and js["result"]["frames"] == 60, err


def test_log_line_with_two_context_prefixes():
    from media_core.video import _ff
    line = ("[vist#0:0/vp9 @ 000002409172ed80] [dec:vp9 @ 0000024091735900] [error] Error submitting packet to "
            "decoder: Invalid data found when processing input")
    m = _ff._LINE_RE.match(line)
    assert m and m.group("lvl") == "error"
    assert _ff._CTX_RE.findall(m.group("ctxs")) == ["vist#0:0/vp9", "dec:vp9"]
    m = _ff._LINE_RE.match("[error] Conversion failed!")
    assert m and m.group("lvl") == "error" and m.group("ctxs") == ""


# 2 -------------------------------------------------------------------------------------- corrupt VP9 / qtrle
@pytest.mark.parametrize("codec,ext,start", [("vp9", "webm", 16), ("qtrle", "mov", 0)])
def test_corrupt_packet_counted(codec, ext, start):
    opts = VP9 if codec == "vp9" else ["-c:v", "qtrle", "-pix_fmt", "rgb24"]
    clip = gen.cfr_clip("30", 40, gen.standard_scene(30, 40), ext=ext, name=codec, codec=opts)
    rc, js, err, _ = run_cli("scan", clip.path, "--json")
    assert rc == 0 and js["result"]["decode_errors"] == 0, err
    bad = gen.corrupt_packet(clip.path, "badpkt", 20, start=start, length=16)
    for cmd in (["scan", bad], ["motion-events", bad, "--region", REGION]):
        rc, js, err, _ = run_cli(*cmd, "--json")
        assert rc == 3, (cmd, err)
        assert js["result"]["decode_errors"] > 0 and js["status"] == "partial"
        assert any(w["code"] == "DECODE_ERRORS" for w in js["warnings"])


# 3 -------------------------------------------------------------------------------------- edit list
def test_edit_list_cut_not_truncated(faststart_clip):
    cut = gen.edit_list_cut(faststart_clip.path, 1.05)
    rc, js, err, _ = run_cli("scan", cut, "--json")
    assert rc == 0, err
    r = js["result"]
    assert r["truncated"] is False and js["status"] == "ok"
    assert r["declared_frames"] is not None and r["frames"] < r["declared_frames"], \
        "fixture must really hide pre-roll frames behind an edit list"
    # the real truncation case still fires
    trunc = gen.derived(faststart_clip.path, "trunc", gen.truncate_at(0.6))
    rc, js, err, _ = run_cli("scan", trunc, "--json")
    assert rc == 3 and js["result"]["truncated"] is True


# 4 -------------------------------------------------------------------------------------- literal paths
def test_percent_path_is_literal(tmp_path, clip30):
    d = tmp_path / "pat"
    d.mkdir()
    # decoys that an image2 printf pattern would pick up
    for i in (1, 2):
        shutil.copyfile(gen.cfr_clip("30", 1, gen.Scene([], static=True), name="decoy1").path, d / f"shot{i}.mp4")
    from media_core.video.png import write_png
    img = np.zeros((24, 40, 3), dtype=np.uint8)
    img[:, :, 1] = 200
    write_png(str(d / "shot1.png"), np.zeros((48, 64, 3), dtype=np.uint8))
    write_png(str(d / "shot2.png"), np.zeros((48, 64, 3), dtype=np.uint8))
    lit = d / "shot%d.png"
    write_png(str(lit), img)
    rc, js, err, _ = run_cli("probe", str(lit), "--json")
    assert rc == 0, err
    v = js["result"]["streams"][0]
    assert (v["width"], v["height"]) == (40, 24), "describes the named file, not shot1.png"
    assert js["input"]["sha256"] == hashlib.sha256(lit.read_bytes()).hexdigest()
    rc, js, err, _ = run_cli("scan", str(lit), "--json")
    assert rc == 0 and js["result"]["frames"] == 1, err
    f = next(iter(_api().iter_frames(str(lit))))
    assert f.luma.shape == (24, 40)
    # a video file whose name contains %d
    p = d / "clip %d 100%.mp4"
    shutil.copyfile(clip30.path, p)
    rc, js, err, _ = run_cli("scan", str(p), "--json")
    assert rc == 0 and js["result"]["frames"] == clip30.n_frames, err


# 5 -------------------------------------------------------------------------------------- vfr rule
def test_vfr_flag_uses_interval_range():
    # intervals cycle 2990, 3010, 3000 ticks (1/90000): median 3000, every interval within 10 ticks of the
    # median (< 1 + 0.5 % = 16), but max - min = 20 > 16 -> VFR by the spec's rule
    path = gen.setpts_clip("vfr_range", 60, "3000*N-10*eq(mod(N,3),1)")
    rc, js, err, _ = run_cli("scan", path, "--json")
    assert rc == 0, err
    fi = js["result"]["frame_interval"]
    assert abs(fi["max"] - fi["min"] - 20 / 90000) < 1e-9
    assert js["result"]["vfr"] is True
    # intervals alternate 3000 / 3010 ticks: range 10 <= 16 -> not VFR
    path = gen.setpts_clip("vfr_small", 60, "3000*N+10*floor(N/2)")
    rc, js, err, _ = run_cli("scan", path, "--json")
    assert rc == 0 and js["result"]["vfr"] is False, err


# 6 -------------------------------------------------------------------------------------- output errors
def test_output_in_the_way_is_output_unsafe(clip30, tmp_path):
    out = tmp_path / "o"
    (out / "frame_0001.png").mkdir(parents=True)
    rc, js, err, _ = run_cli("frames", clip30.path, "--times", "0.5,1", "--out", str(out), "--overwrite", "--json")
    assert rc == 2 and js["code"] == "OUTPUT_UNSAFE" and "Traceback" not in err, err
    assert not (out / "frame_0002.png").exists(), "nothing written when the problem is known up front"
    out2 = tmp_path / "s"
    (out2 / "sheet.json").mkdir(parents=True)
    rc, js, err, _ = run_cli("sheet", clip30.path, "--out", str(out2), "--every", "1", "--overwrite", "--json")
    assert rc == 2 and js["code"] == "OUTPUT_UNSAFE" and "Traceback" not in err, err
    assert not list(out2.glob("sheet_*.png"))


def test_write_failure_mid_run_reports_written(clip30, tmp_path, monkeypatch):
    from media_core._contracts import MediaError
    from media_core.video import core
    calls = {"n": 0}
    real = core.write_png

    def flaky(path, img, overwrite=False):
        calls["n"] += 1
        if calls["n"] == 2:
            raise PermissionError(13, "Permission denied")
        real(path, img, overwrite=overwrite)
    monkeypatch.setattr(core, "write_png", flaky)
    with pytest.raises(MediaError) as ei:
        core.run_sheet(clip30.path, str(tmp_path / "s"), cols=1, rows=1, every=1.0)
    e = ei.value
    assert e.code == "OUTPUT_UNSAFE" and e.exit_code == 2
    assert e.details["written"] == ["sheet_001.png"]
    calls["n"] = 0
    with pytest.raises(MediaError) as ei:
        core.run_frames(clip30.path, str(tmp_path / "f"), times="0.5,1.0,1.5")
    assert ei.value.code == "OUTPUT_UNSAFE" and ei.value.details["written"] == ["frame_0001.png"]


# 7 -------------------------------------------------------------------------------------- no source PTS
def test_elementary_stream_pts_null(tmp_path):
    clip = gen.cfr_clip("30", 30, gen.standard_scene(30, 30), ext="h264", name="raw_es")
    ref = gen.ffprobe_frame_times(clip.path)
    assert ref == [], "fixture: ffprobe reports no frame timestamps"
    rc, js, err, _ = run_cli("scan", clip.path, "--json")
    assert rc == 3, err
    r = js["result"]
    assert r["frames"] == 30 and r["kept_frames"] == 0 and r["first_t"] is None
    assert any(w["code"] == "NO_PTS" and w["count"] == 30 for w in js["warnings"])
    assert list(_api().iter_frames(clip.path)) == [], "no invented timestamps are presented"
    rc, js, err, _ = run_cli("frames", clip.path, "--times", "0.5", "--out", str(tmp_path / "f"), "--json")
    assert rc == 3 and js["result"]["frames"][0]["t"] is None


# 8 -------------------------------------------------------------------------------------- demuxer damage
def test_demuxer_damage_counts_in_decode_errors():
    ts = gen.cfr_clip("30", 90, gen.standard_scene(30, 90), ext="ts", name="ts90")
    bad = gen.derived(ts.path, "badsync", gen.ts_break_sync())
    for cmd in (["scan", bad], ["motion-events", bad, "--region", REGION]):
        rc, js, err, _ = run_cli(*cmd, "--json")
        assert rc == 3, err
        r = js["result"]
        assert r["container_errors"] > 0
        assert r["decode_errors"] >= r["container_errors"] > 0, "decode_errors includes demuxer damage"
