"""Required acceptance tests for media-core audio (specs/media-core-audio.md section 7).

Every fixture is generated here (audio_gen.py) together with its ground truth.
"""
from __future__ import annotations

import json
import math
import os
import subprocess

import numpy as np
import pytest

import audio_gen as G
from audio_helpers import ffmpeg_ebur128, run_inproc, run_sub, strict_json
from common.measure import cli, cli_env, run_measured
from media_core.audio.analysis import Loudness, TruePeak, channel_weights
from media_core.audio.dsp import kweighting_sections
from media_core.audio.source import WavSource

RATES = (44100, 48000)


def _read_all(path: str, block: int = 1000) -> np.ndarray:
    src = WavSource(path)
    parts = list(src.blocks(block))
    return np.concatenate(parts) if parts else np.zeros((0, src.info.channels))


def _signal(fs: int, seconds: float, channels: int, seed: int) -> np.ndarray:
    """A deterministic multi-tone + noise signal in about [-0.95, 0.95], including exact zeros and -1/+0.95."""
    n = int(seconds * fs)
    t = np.arange(n) / fs
    rng = np.random.default_rng(seed)
    cols = []
    for c in range(channels):
        x = 0.5 * np.sin(2 * np.pi * (220 + 110 * c) * t) + 0.3 * np.sin(2 * np.pi * 3001 * t + c)
        x += 0.1 * rng.standard_normal(n)
        x = np.clip(x, -0.95, 0.95)
        x[:3] = [0.0, -1.0, 0.95]
        cols.append(x)
    return np.stack(cols, axis=1)


# ------------------------------------------------------------------------------------------------ reading

def _wav_cases():
    cases = [(fs, kind, ch, False, None) for fs in RATES for kind in G.KINDS for ch in (1, 2)]
    cases.append((48000, "s24", 2, True, 0x3))
    cases.append((48000, "s16", 6, True, 0x3F))
    cases.append((44100, "f32", 6, True, 0x60F))
    return cases


@pytest.mark.parametrize("fs,kind,ch,ext,mask", _wav_cases())
def test_wav_matrix_reads(tmp_path, fs, kind, ch, ext, mask):
    x = _signal(fs, 0.25, ch, seed=fs + ch)
    p = str(tmp_path / f"m_{fs}_{kind}_{ch}.wav")
    G.write_wav(p, x, fs, kind, extensible=ext, mask=mask)
    src = WavSource(p)
    assert (src.info.sample_rate, src.info.channels, src.info.sample_format) == (fs, ch, kind)
    assert src.info.frames == x.shape[0]
    y = _read_all(p, block=997)
    assert y.shape == x.shape
    if kind in ("f32",):
        tol = 1e-7
    elif kind == "f64":
        tol = 0.0
    else:
        tol = G.lsb(kind)
    err = np.abs(y - x)
    # u8 cannot store -1.0 + exact; every other value must be within 1 LSB of the generating signal
    assert err.max() <= tol + 1e-12, (kind, float(err.max()), tol)
    if ext:
        assert src.info.channel_mask == mask
        w, pos, assumed = channel_weights(src.info.positions, ch)
        assert not assumed


# ------------------------------------------------------------------------------------------------- onsets

def _onset_fixture(fs: int, ch: int, kind: str, seed: int):
    """0.2 s digital silence, -35 dBFS noise pre-roll from 0.2 s, step to a -6 dBFS 1 kHz tone (phase 0) at a
    non-block-aligned sample, then 0.3 s of tone."""
    pre_start = int(0.2 * fs)
    step = int(0.5 * fs) + 17
    n = step + int(0.3 * fs)
    x = np.zeros(n)
    x[pre_start:] = G.noise(n - pre_start, G.db_amp(-35.0), seed)
    k = np.arange(n - step)
    x[step:] += G.db_amp(-6.0) * np.sin(2 * np.pi * 1000.0 * k / fs)
    return np.repeat(x[:, None], ch, axis=1), pre_start, step


@pytest.mark.parametrize("fs", RATES)
@pytest.mark.parametrize("kind", G.KINDS)
@pytest.mark.parametrize("ch", (1, 2))
def test_onset_matrix(tmp_path, capsys, fs, kind, ch):
    x, pre_start, step = _onset_fixture(fs, ch, kind, seed=fs + ch)
    p = str(tmp_path / f"on_{fs}_{kind}_{ch}.wav")
    G.write_wav(p, x, fs, kind)
    code, out = run_inproc(capsys, "onsets", p)
    assert code == 0 and out["status"] == "ok", out
    onset = out["result"]["onset"]
    assert abs(onset - step / fs) <= 0.001, (onset, step / fs)
    assert out["result"]["resolution"] <= 0.001 + 1e-12
    code, out = run_inproc(capsys, "first-sound", p)
    assert code == 0 and out["status"] == "ok", out
    assert abs(out["result"]["first_sound"] - pre_start / fs) <= 0.0005, (out["result"], pre_start / fs)
    assert out["result"]["leading_silence"] == pytest.approx(out["result"]["first_sound"])


def test_antiphase_stereo_not_cancelled(tmp_path, capsys):
    fs = 48000
    x, pre_start, step = _onset_fixture(fs, 1, "f32", seed=3)
    st = np.concatenate([x, -x], axis=1)
    assert np.abs(st.sum(axis=1)).max() == 0.0  # a signed sum would see digital silence
    p = str(tmp_path / "anti.wav")
    G.write_wav(p, st, fs, "f32")
    code, out = run_inproc(capsys, "onsets", p)
    assert code == 0 and out["status"] == "ok"
    assert abs(out["result"]["onset"] - step / fs) <= 0.001
    code, out = run_inproc(capsys, "first-sound", p)
    assert abs(out["result"]["first_sound"] - pre_start / fs) <= 0.0005
    code, out = run_inproc(capsys, "loudness", p)
    assert out["result"]["integrated_lufs"] is not None


# ----------------------------------------------------------------------------------------------- loudness

def test_kweighting_48k_table():
    # ITU-R BS.1770-4, Annex 1, Tables 1 and 2 (48 kHz)
    table1_b = (1.53512485958697, -2.69169618940638, 1.19839281085285)
    table1_a = (1.0, -1.69065929318241, 0.73248077421585)
    table2_b = (1.0, -2.0, 1.0)
    table2_a = (1.0, -1.99004745483398, 0.99007225036621)
    (b1, a1), (b2, a2) = kweighting_sections(48000)
    for got, want in ((b1, table1_b), (a1, table1_a), (b2, table2_b), (a2, table2_a)):
        assert np.max(np.abs(np.asarray(got) - np.asarray(want))) < 1e-9, (got, want)


@pytest.mark.parametrize("fs", RATES)
@pytest.mark.parametrize("freq", (997.0, 1000.0))
def test_lufs_theory(tmp_path, capsys, fs, freq):
    x = G.tone(fs, 10.0, freq, G.db_amp(-20.0))
    pm = str(tmp_path / "mono.wav")
    ps = str(tmp_path / "stereo.wav")
    G.write_wav(pm, x, fs, "f32")
    G.write_wav(ps, np.stack([x, x], axis=1), fs, "f32")
    _, out = run_inproc(capsys, "loudness", ps)
    assert out["result"]["integrated_lufs"] == pytest.approx(-20.0, abs=0.05), out["result"]
    _, out = run_inproc(capsys, "loudness", pm)
    assert out["result"]["integrated_lufs"] == pytest.approx(-23.0, abs=0.05), out["result"]
    assert out["result"]["momentary_max_lufs"] == pytest.approx(-23.0, abs=0.05)
    assert out["result"]["short_term_max_lufs"] == pytest.approx(-23.0, abs=0.05)
    assert out["result"]["lra_lu"] == pytest.approx(0.0, abs=0.05)


def _ref_signals(root):
    """(name, path) of >= 6 varied signals for the ffmpeg comparisons."""
    out = []

    def put(name, x, fs, kind="f32", **kw):
        p = os.path.join(root, name + ".wav")
        G.write_wav(p, x, fs, kind, **kw)
        out.append((name, p))

    fs = 48000
    t100 = G.tone(fs, 6.0, 100.0, G.db_amp(-18.0))
    put("tone100_48k_st", np.stack([t100, 0.5 * t100], 1), fs)
    t1k = G.tone(fs, 6.0, 1000.0, G.db_amp(-23.0), phase=0.3)
    put("tone1k_48k_st", np.stack([t1k, t1k], 1), fs, "s24")
    t10k = G.tone(44100, 6.0, 10000.0, G.db_amp(-12.0), phase=1.1)
    put("tone10k_44k_st", np.stack([t10k, -t10k], 1), 44100, "s16")
    nz = G.noise(fs * 8, G.db_amp(-22.0), 11)
    nz2 = G.noise(fs * 8, G.db_amp(-25.0), 12)
    put("noise_48k_st", np.clip(np.stack([nz, nz2], 1), -1, 1), fs)
    # gated bursts: 0.5 s on / 0.5 s off of -16 dBFS noise, plus a long quiet section that the relative gate
    # drops. Not clipped (see test_true_peak_clipped_noise_vs_ideal for the clipped case).
    put("bursts_48k_st", _bursts(fs, -16.0), fs)
    m = G.tone(32000, 5.0, 1500.0, G.db_amp(-15.0)) + G.noise(32000 * 5, G.db_amp(-30.0), 40)
    put("mix_32k_mono", m, 32000)
    # 5.1 (WAVE_FORMAT_EXTENSIBLE mask 0x3F): different level per channel, LFE loud (must be excluded)
    six = np.stack([G.tone(fs, 5.0, 300.0 + 200 * c, G.db_amp(-30.0 + 3 * c), phase=c) for c in range(6)], 1)
    six[:, 3] = G.tone(fs, 5.0, 60.0, G.db_amp(-6.0))
    put("six_51_48k", six, fs, "s24", extensible=True, mask=0x3F)
    return out


def _bursts(fs, level_db):
    n = fs * 10
    g = np.zeros(n)
    for k in range(5):
        a = k * fs
        g[a:a + fs // 2] = G.noise(fs // 2, G.db_amp(level_db), 20 + k)
    g[5 * fs:] = G.noise(5 * fs, G.db_amp(-45.0), 30)
    return np.clip(np.stack([g, g * 0.7], 1), -1, 1)


@pytest.fixture(scope="module")
def ref_signals(tmp_path_factory):
    return _ref_signals(str(tmp_path_factory.mktemp("refsig")))


@pytest.mark.needs_ffmpeg
def test_lufs_vs_ffmpeg(ref_signals, capsys, ffmpeg):
    rows = []
    for name, p in ref_signals:
        ref_i, _ = ffmpeg_ebur128(ffmpeg, p)
        _, out = run_inproc(capsys, "loudness", p)
        mine = out["result"]["integrated_lufs"]
        rows.append((name, mine, ref_i))
    for name, mine, ref_i in rows:
        assert mine is not None and abs(mine - ref_i) <= 0.1, rows


def _streamed(x, fs, block):
    w, _, _ = channel_weights(None, x.shape[1])
    lu = Loudness(fs, x.shape[1], w)
    tp = TruePeak(fs, x.shape[1])
    for s in range(0, x.shape[0], block):
        lu.feed(x[s:s + block])
        tp.feed(x[s:s + block])
    return lu.finish(), tp.finish()


def test_streaming_equals_whole():
    fs = 44100
    n = int(7.3 * fs)
    x = np.stack([G.noise(n, 0.1, 1) + G.tone(fs, 7.3, 440.0, 0.3)[:n],
                  G.noise(n, 0.05, 2) * np.linspace(0, 1, n)], 1)
    whole_l, whole_t = _streamed(x, fs, x.shape[0])
    keys = ("integrated_lufs", "momentary_max_lufs", "short_term_max_lufs", "lra_lu", "relative_gate_lufs")
    for block in (997, 4093, 65537, 256, 257, 1 << 16, 31):
        sl, st = _streamed(x, fs, block)
        for k in keys:
            assert sl[k] is not None and abs(sl[k] - whole_l[k]) <= 1e-9, (block, k, sl[k], whole_l[k])
        assert sl["blocks_400ms"] == whole_l["blocks_400ms"]
        assert abs(st["true_peak_dbtp"] - whole_t["true_peak_dbtp"]) <= 1e-6, block
        for a, b in zip(st["true_peak_per_channel_dbtp"], whole_t["true_peak_per_channel_dbtp"]):
            assert abs(a - b) <= 1e-6
        assert st["sample_peak_dbfs"] == whole_t["sample_peak_dbfs"]


# ---------------------------------------------------------------------------------------------- true peak

@pytest.mark.parametrize("fs", RATES)
def test_true_peak_theory(tmp_path, capsys, fs):
    x = G.tone(fs, 1.0, fs / 4.0, 1.0, phase=math.pi / 4)  # samples are +-0.7071; peaks fall between samples
    p = str(tmp_path / "fs4.wav")
    G.write_wav(p, np.stack([x, x], 1), fs, "f32")
    code, out = run_inproc(capsys, "true-peak", p)
    r = out["result"]
    assert code == 0
    assert r["sample_peak_dbfs"] == pytest.approx(-3.01, abs=0.05), r
    assert r["true_peak_dbtp"] == pytest.approx(0.0, abs=0.1), r


@pytest.mark.needs_ffmpeg
def test_true_peak_vs_ffmpeg(ref_signals, capsys, ffmpeg):
    rows = []
    for name, p in ref_signals:
        _, ref_tp = ffmpeg_ebur128(ffmpeg, p)
        _, out = run_inproc(capsys, "true-peak", p)
        rows.append((name, out["result"]["true_peak_dbtp"], ref_tp))
    for name, mine, ref in rows:
        assert abs(mine - ref) <= 0.2, rows


def _ideal_true_peak_db(x: np.ndarray, up: int = 16) -> float:
    """Band-limited (brick-wall) reconstruction by FFT zero-padding, the signal zero-extended at both ends."""
    n = x.shape[0]
    X = np.fft.rfft(np.concatenate([x, np.zeros_like(x)]), axis=0)
    Y = np.zeros((n * up + 1, x.shape[1]), complex)
    Y[:X.shape[0]] = X
    y = np.fft.irfft(Y, n=2 * n * up, axis=0) * up
    return 20 * math.log10(np.abs(y).max())


@pytest.mark.needs_ffmpeg
def test_true_peak_clipped_noise_vs_ideal(tmp_path, capsys, ffmpeg):
    """Hard-clipped full-band noise bursts (sample peak 0 dBFS): interpolators disagree near Nyquist, so this case
    is compared with an ideal band-limited reconstruction instead of a 0.2 dB match to ffmpeg. Ours must be at
    least as close to the ideal value as ffmpeg's, and never below the sample peak."""
    fs = 48000
    x = _bursts(fs, -10.0)
    p = str(tmp_path / "clipped_bursts.wav")
    G.write_wav(p, x, fs, "f32")
    _, ref_tp = ffmpeg_ebur128(ffmpeg, p)
    _, out = run_inproc(capsys, "true-peak", p)
    mine = out["result"]["true_peak_dbtp"]
    ideal = _ideal_true_peak_db(x)
    assert mine >= out["result"]["sample_peak_dbfs"]
    assert abs(mine - ideal) <= 0.4, (mine, ideal)          # review fix 6: absolute band around the ideal value
    assert abs(mine - ideal) <= abs(ref_tp - ideal) + 0.05, (mine, ref_tp, ideal)


# ------------------------------------------------------------------------------------------------- edges

ALL_CMDS = ("audio-info", "first-sound", "onsets", "loudness", "true-peak")


def test_edge_files(tmp_path, capsys):
    fs = 48000
    zero = str(tmp_path / "zero.wav")
    G.write_wav(zero, np.zeros((0, 2)), fs, "s16")
    for c in ALL_CMDS:
        code, out = run_inproc(capsys, c, zero)
        assert code == 0 and out["status"] == "empty", (c, out)
    code, out = run_inproc(capsys, "av-offset", zero, "--visual-times", "0.1")
    assert code == 3 and out["result"]["pairs"][0]["audio_t"] is None

    silent = str(tmp_path / "silent.wav")
    G.write_wav(silent, np.zeros((fs, 2)), fs, "s16")
    _, out = run_inproc(capsys, "first-sound", silent)
    assert out["status"] == "empty" and out["result"]["first_sound"] is None and out["result"]["leading_silence"] is None
    _, out = run_inproc(capsys, "onsets", silent)
    assert out["status"] == "empty" and out["result"]["onset"] is None
    _, out = run_inproc(capsys, "loudness", silent)
    assert out["status"] == "empty" and out["result"]["integrated_lufs"] is None
    _, out = run_inproc(capsys, "true-peak", silent)
    assert out["status"] == "empty" and out["result"]["true_peak_dbtp"] is None

    short = str(tmp_path / "tone50ms.wav")
    x = G.tone(fs, 0.05, 1000.0, 0.5)
    G.write_wav(short, np.concatenate([np.zeros(480), x]), fs, "s16")
    code, out = run_inproc(capsys, "onsets", short)
    assert code == 0 and out["result"]["onset"] == pytest.approx(0.01, abs=0.001)
    code, out = run_inproc(capsys, "loudness", short)
    assert code == 0 and out["result"]["integrated_lufs"] is None
    assert "TOO_SHORT_FOR_INTEGRATED" in [w["code"] for w in out["warnings"]]
    assert out["result"]["short_term_max_lufs"] is None

    one = str(tmp_path / "one.wav")
    G.write_wav(one, np.array([[0.5]]), fs, "s16")
    for c in ALL_CMDS:
        code, out = run_inproc(capsys, c, one)
        assert code == 0, (c, out)
        assert out["result"]["frames"] == 1
    _, out = run_inproc(capsys, "first-sound", one)
    assert out["result"]["first_sound"] == 0.0
    _, out = run_inproc(capsys, "true-peak", one)
    assert out["result"]["sample_peak_dbfs"] == pytest.approx(20 * math.log10(0.5))


def test_truncated_data_partial(tmp_path, capsys):
    fs = 48000
    x = G.tone(fs, 0.5, 440.0, 0.5)
    p = str(tmp_path / "trunc.wav")
    truth = G.write_wav(p, np.stack([x, x], 1), fs, "s16", declared_data=10 * len(x) * 4)
    for c in ALL_CMDS:
        code, out = run_inproc(capsys, c, p)
        assert code == 3 and out["status"] == "partial", (c, out)
        assert "TRUNCATED" in [w["code"] for w in out["warnings"]]
        assert out["result"]["frames"] == len(x)
    y = _read_all(p)
    assert np.array_equal(y, truth)


def _unsupported_files(root):
    fs = 8000
    x = np.zeros((100, 1))
    files = {}

    def fmt_with_tag(tag):
        import struct
        return struct.pack("<HHIIHH", tag, 1, fs, fs, 1, 8) + struct.pack("<H", 0)

    p = os.path.join(root, "mulaw.wav")
    G.write_wav(p, x, fs, "u8", fmt=fmt_with_tag(7))
    files["mulaw"] = (p, "mu-law")
    p = os.path.join(root, "alaw.wav")
    G.write_wav(p, x, fs, "u8", fmt=fmt_with_tag(6))
    files["alaw"] = (p, "A-law")
    p = os.path.join(root, "adpcm.wav")
    G.write_wav(p, x, fs, "u8", fmt=fmt_with_tag(2))
    files["adpcm"] = (p, "ADPCM")
    p = os.path.join(root, "ext_mulaw.wav")
    G.write_wav(p, x, fs, "u8", fmt=G.fmt_body("u8", 1, fs, extensible=True, sub_tag=7))
    files["ext_mulaw"] = (p, "mu-law")
    p = os.path.join(root, "nofmt.wav")
    G.write_wav(p, x, fs, "s16", omit_fmt=True)
    files["nofmt"] = (p, "fmt")
    p = os.path.join(root, "random.wav")
    with open(p, "wb") as f:
        f.write(np.random.default_rng(5).integers(0, 256, 4096, dtype=np.uint8).tobytes())
    files["random"] = (p, "RIFF/WAVE")
    p = os.path.join(root, "rf64.wav")
    G.write_wav(p, x, fs, "s16", riff_id=b"RF64")
    files["rf64"] = (p, "RF64")
    p = os.path.join(root, "zero_ch.wav")
    import struct
    G.write_wav(p, x, fs, "s16", fmt=struct.pack("<HHIIHH", 1, 0, fs, 0, 0, 16))
    files["zero_channels"] = (p, "zero channels")
    p = os.path.join(root, "bad_align.wav")
    G.write_wav(p, np.zeros((100, 2)), fs, "s16", fmt=G.fmt_body("s16", 2, fs, block_align=3))
    files["bad_block_align"] = (p, "block_align")
    return files


def test_unsupported_formats_exit_2(tmp_path, capsys):
    for name, (p, needle) in _unsupported_files(str(tmp_path)).items():
        for c in ("audio-info", "loudness"):
            code, out = run_inproc(capsys, c, p)
            assert code == 2, (name, out)
            assert out["schema"] == "tig.error/v0" and out["code"] == "INPUT_UNSUPPORTED", (name, out)
            assert needle.lower() in out["message"].lower(), (name, out["message"])


# ------------------------------------------------------------------------------------------------- A/V

VIS_FRAMES = (30, 60, 90, 120, 150, 180)       # flash frames at 30 fps -> 1.0 .. 6.0 s
OFFSETS_MS = (0.0, 13.0, 27.0, 40.0, -23.0, -40.0)


def _probe(ffprobe, path, sel, entries):
    p = subprocess.run([ffprobe, "-v", "error", "-select_streams", sel, "-show_entries", entries, "-of", "json",
                        path], capture_output=True, timeout=120)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


@pytest.fixture(scope="module")
def av_clip(tmp_path_factory, ffmpeg, ffprobe):
    if not (ffmpeg and ffprobe):
        pytest.skip("ffmpeg/ffprobe not available")
    d = tmp_path_factory.mktemp("av")
    fs = 48000
    vis = [f / 30.0 for f in VIS_FRAMES]
    x, idx = G.beep_track(fs, 7.0, [v + o / 1000.0 for v, o in zip(vis, OFFSETS_MS)])
    wav = str(d / "beeps.wav")
    G.write_wav(wav, x, fs, "s16")
    mp4 = str(d / "flashes.mp4")
    G.make_av_clip(ffmpeg, mp4, wav, 7.0, VIS_FRAMES)
    # Independent checks of the fixture: flash frame PTS and the audio stream start time.
    frames = _probe(ffprobe, mp4, "v:0", "frame=pts_time")["frames"]
    for f, v in zip(VIS_FRAMES, vis):
        assert abs(float(frames[f]["pts_time"]) - v) < 1e-9
    a_start = float(_probe(ffprobe, mp4, "a:0", "stream=start_time")["streams"][0]["start_time"])
    truth = [a_start + i / fs - v for i, v in zip(idx, vis)]
    return mp4, vis, truth, a_start


@pytest.mark.needs_ffmpeg
def test_av_offset_exact(av_clip, capsys, tmp_path):
    mp4, vis, truth, a_start = av_clip
    code, out = run_inproc(capsys, "av-offset", mp4, "--visual-times", ",".join(repr(v) for v in vis))
    assert code == 0 and out["status"] == "ok", out
    r = out["result"]
    assert r["start_time"] == pytest.approx(a_start, abs=1e-9)
    assert len(r["pairs"]) == len(vis)
    for pair, want, nominal in zip(r["pairs"], truth, OFFSETS_MS):
        assert abs(pair["offset"] - want) <= 0.0005, (pair, want)
        assert abs(pair["offset"] - nominal / 1000.0) <= 0.0005 + abs(a_start), (pair, nominal)
    assert r["min"] <= r["mean"] <= r["max"]
    # the same through a motion-events style JSON file
    ev = tmp_path / "events.json"
    ev.write_text(json.dumps({"schema": "tig.media-result/v0", "command": "motion-events", "status": "ok",
                              "result": {"events": [{"start": v, "end": v} for v in vis]}}), encoding="utf-8")
    code, out2 = run_inproc(capsys, "av-offset", mp4, "--visual-events", str(ev))
    assert code == 0
    assert [p["offset"] for p in out2["result"]["pairs"]] == [p["offset"] for p in r["pairs"]]


def test_av_offset_missing_onset_partial(tmp_path, capsys):
    fs = 48000
    x, idx = G.beep_track(fs, 5.0, [1.0, 2.0])
    p = str(tmp_path / "two_beeps.wav")
    G.write_wav(p, x, fs, "s16")
    code, out = run_inproc(capsys, "av-offset", p, "--visual-times", "1.0,2.01,4.0")
    assert code == 3 and out["status"] == "partial", out
    pairs = out["result"]["pairs"]
    assert pairs[2]["audio_t"] is None and pairs[2]["offset"] is None
    assert abs(pairs[0]["offset"] - 0.0) <= 0.0005
    assert abs(pairs[1]["offset"] - (-0.01)) <= 0.0005
    assert "ONSET_NOT_FOUND" in [w["code"] for w in out["warnings"]]


# -------------------------------------------------------------------------------------------- CLI process

def test_non_ascii_path_piped_stdout(tmp_path):
    d = tmp_path / "مجلد الصوت تجربة"
    d.mkdir()
    p = str(d / "ملف صوت.wav")
    x, pre, step = _onset_fixture(48000, 2, "s16", seed=9)
    G.write_wav(p, x, 48000, "s16")
    env = cli_env()
    env.pop("PYTHONIOENCODING", None)   # the CLI itself must switch stdout to UTF-8 (CONTRACTS 4)
    env.pop("PYTHONUTF8", None)
    r = subprocess.run(cli("onsets", p, "--json"), capture_output=True, env=env, timeout=120)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    out = strict_json(r.stdout.decode("utf-8"))
    assert out["input"]["path"] == p
    assert abs(out["result"]["onset"] - step / 48000) <= 0.001
    r = subprocess.run(cli("first-sound", p), capture_output=True, env=env, timeout=120)  # human output, piped
    assert r.returncode == 0 and b"first sound" in r.stdout
    r = subprocess.run(cli("first-sound", p + ".missing", "--json"), capture_output=True, env=env, timeout=120)
    assert r.returncode == 2
    err = strict_json(r.stdout.decode("utf-8"))
    assert err["code"] == "INPUT_NOT_FOUND" and "ملف صوت" in err["message"]


def _fake_mp4(path):
    import struct
    with open(path, "wb") as f:
        f.write(struct.pack(">I4s4sI4s4s", 24, b"ftyp", b"isom", 512, b"isom", b"mp41") + b"\x00" * 64)


def test_ffmpeg_missing_exit_4(tmp_path, ffmpeg):
    missing = str(tmp_path / "no_such_ffmpeg.exe")
    env = {"TIG_FFMPEG": missing, "TIG_FFPROBE": missing}
    mp4 = str(tmp_path / "clip.mp4")
    _fake_mp4(mp4)
    targets = [mp4]
    if ffmpeg:  # also a real MP4 with audio
        x, _ = G.beep_track(48000, 1.0, [0.5])
        wav = str(tmp_path / "b.wav")
        G.write_wav(wav, x, 48000, "s16")
        real = str(tmp_path / "real.mp4")
        G.make_av_clip(ffmpeg, real, wav, 1.0, [15])
        targets.append(real)
    for t in targets:
        for c in ("audio-info", "onsets"):
            r = run_sub(c, t, "--json", env_extra=env)
            assert r.returncode == 4, (t, c, r.stdout, r.stderr)
            out = strict_json(r.stdout.decode("utf-8"))
            assert out["code"] == "DEPENDENCY_MISSING"
    wav = str(tmp_path / "still.wav")
    G.write_wav(wav, G.tone(48000, 0.5, 440.0, 0.5), 48000, "s16")
    r = run_sub("loudness", wav, "--json", env_extra=env)
    assert r.returncode == 0, r.stderr
    assert strict_json(r.stdout.decode("utf-8"))["status"] == "ok"


def test_help_without_numpy_import():
    code = (
        "import sys, json\n"
        "from media_core.cli import main\n"
        "codes = [main(['--help'])]\n"
        "for c in ['audio-info','first-sound','onsets','loudness','true-peak','av-offset']:\n"
        "    codes.append(main([c, '--help']))\n"
        "codes.append(main(['loudness', '--json']))\n"
        "sys.stderr.write('RESULT ' + json.dumps({'codes': codes, 'numpy': 'numpy' in sys.modules}) + '\\n')\n"
    )
    import sys
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, env=cli_env(), timeout=120)
    err = r.stderr.decode("utf-8", "replace")
    line = [ln for ln in err.splitlines() if ln.startswith("RESULT ")]
    assert line, err
    res = json.loads(line[-1][7:])
    assert res["codes"][:7] == [0] * 7, res
    assert res["codes"][7] == 2, res          # missing input: argparse error, exit 2
    assert res["numpy"] is False, res
    out = r.stdout.decode("utf-8", "replace")
    for c in ("audio-info", "first-sound", "onsets", "loudness", "true-peak", "av-offset"):
        assert c in out
    assert '"schema": "tig.error/v0"' in out


# -------------------------------------------------------------------------------------------- memory

def long_wav(minutes: int) -> str:
    """48 kHz stereo float WAV (cached under tests/audio/_generated)."""
    fs = 48000
    path = os.path.join(G.generated_dir("long"), f"long_{minutes}min_48k_f32_st.wav")
    frames = minutes * 60 * fs
    want = 44 + frames * 8
    if not (os.path.exists(path) and os.path.getsize(path) == want):
        def block(s, n):
            t = (s + np.arange(n)) / fs
            base = 0.2 * np.sin(2 * np.pi * 440.0 * t) * (0.5 + 0.5 * np.sin(2 * np.pi * 0.1 * t))
            nz = np.random.default_rng(s).standard_normal((n, 2)) * 0.02
            beep = ((t % 1.0) < 0.05) * 0.4 * np.sin(2 * np.pi * 1000.0 * t)
            return np.stack([base + beep, base - beep], 1) + nz
        G.write_wav_stream(path, fs, 2, "f32", frames, block)
    return path


MEASURED = (("audio-info", []), ("first-sound", []), ("onsets", ["--all"]), ("loudness", []),
            ("true-peak", []), ("av-offset", ["--visual-times", "1.0,30.0,59.0"]))


def measure_commands(path: str):
    rows = []
    for c, extra in MEASURED:
        m = run_measured(cli(c, path, "--json", *extra), env=cli_env())
        rows.append((c, m))
    return rows


@pytest.mark.slow
def test_memory_flat_10min():
    one, ten = long_wav(1), long_wav(10)
    r1 = measure_commands(one)
    r10 = measure_commands(ten)
    report = []
    for (c, a), (_, b) in zip(r1, r10):
        assert a.returncode == 0, (c, a.stderr[-2000:])
        assert b.returncode == 0, (c, b.stderr[-2000:])
        report.append({"command": c, "rss_1min_mb": a.peak_rss_bytes / 1e6, "rss_10min_mb": b.peak_rss_bytes / 1e6,
                       "wall_1min_s": a.wall_s, "wall_10min_s": b.wall_s})
    with open(os.path.join(G.generated_dir("long"), "memory_report.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, indent=1)
    for row in report:
        assert row["rss_10min_mb"] < 200.0, report
        # Flat means "does not grow with the length": decoding 10 minutes whole would add hundreds of MB.
        # Allowed growth: 20% or 16 MB, whichever is larger (macOS, Python 3.10, CI 2026-12-17: av-offset
        # 40.2 -> 51.1 MB, +27%; Windows: within 20%).
        assert abs(row["rss_10min_mb"] - row["rss_1min_mb"]) <= max(0.2 * row["rss_1min_mb"], 16.0), report
