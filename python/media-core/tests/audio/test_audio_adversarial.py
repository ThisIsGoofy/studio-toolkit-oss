"""Adversarial tests for media-core audio (specs/media-core-audio.md section 7, "Also add adversarial tests",
plus the generic lessons: ffmpeg log prefixes, short pipe reads, literal input paths, argument errors)."""
from __future__ import annotations

import json
import math
import os
import struct

import numpy as np
import pytest

import audio_gen as G
from audio_helpers import run_inproc, run_sub, strict_json
from media_core.audio.analysis import channel_weights
from media_core.audio.source import WavSource, strip_log_prefixes
from test_audio import _ideal_true_peak_db


def _read_all(path, block=4096):
    src = WavSource(path)
    parts = list(src.blocks(block))
    return np.concatenate(parts) if parts else np.zeros((0, src.info.channels))


def test_nan_inf_float_wav_reported(tmp_path, capsys):
    fs = 48000
    x = G.tone(fs, 1.0, 1000.0, 0.25)
    for kind in ("f32", "f64"):
        y = np.stack([x, x], 1)
        y[1000, 0] = np.nan
        y[2000, 1] = np.inf
        y[3000, 0] = -np.inf
        p = str(tmp_path / f"nan_{kind}.wav")
        G.write_wav(p, y, fs, kind)
        for c in ("first-sound", "onsets", "loudness", "true-peak", "av-offset"):
            extra = ["--visual-times", "0.5"] if c == "av-offset" else []
            code, out = run_inproc(capsys, c, p, *extra)   # strict JSON: no NaN/Infinity tokens
            assert code == 3 and out["status"] == "partial", (c, out)
            w = [w for w in out["warnings"] if w["code"] == "NONFINITE_SAMPLES"]
            assert w and w[0]["count"] == 3, (c, out["warnings"])
        _, out = run_inproc(capsys, "true-peak", p)
        assert out["result"]["sample_peak_dbfs"] == pytest.approx(20 * math.log10(0.25), abs=1e-3)
        _, out = run_inproc(capsys, "loudness", p)
        assert out["result"]["integrated_lufs"] == pytest.approx(20 * math.log10(0.25), abs=0.1)  # stereo sine: LUFS ~ dBFS peak


@pytest.mark.parametrize("ch", range(3, 9))
def test_channel_counts_3_to_8(tmp_path, capsys, ch):
    fs = 48000
    n = fs * 2
    cols = [G.tone(fs, 2.0, 200.0 + 50 * c, 0.1, phase=c)[:n] for c in range(ch)]
    x = np.stack(cols, 1)
    plain = str(tmp_path / f"plain_{ch}.wav")
    truth = G.write_wav(plain, x, fs, "s24")
    assert np.array_equal(_read_all(plain, 1001), truth)
    code, out = run_inproc(capsys, "loudness", plain)
    assert code == 0
    assert "CHANNEL_ORDER_ASSUMED" in [w["code"] for w in out["warnings"]]
    assert len(out["result"]["channel_weights"]) == ch
    # with a channel mask: no warning, and weights follow the mask
    mask = {3: 0x7, 4: 0x33, 5: 0x37, 6: 0x60F, 7: 0x70F, 8: 0x63F}[ch]
    ext = str(tmp_path / f"ext_{ch}.wav")
    G.write_wav(ext, x, fs, "s24", extensible=True, mask=mask)
    code, out = run_inproc(capsys, "loudness", ext)
    assert code == 0
    assert "CHANNEL_ORDER_ASSUMED" not in [w["code"] for w in out["warnings"]]
    w = out["result"]["channel_weights"]
    pos = out["result"]["channel_positions"]
    for p_, w_ in zip(pos, w):
        assert w_ == (0.0 if p_ == "LFE" else 1.41 if p_ in ("SL", "SR", "BL", "BR") else 1.0)
    # every channel counts for detection: onset found when only the last channel has the sound
    y = np.zeros((fs, ch))
    y[fs // 2:, ch - 1] = G.tone(fs, 0.5, 1000.0, 0.5)
    p = str(tmp_path / f"last_{ch}.wav")
    G.write_wav(p, y, fs, "s16")
    _, out = run_inproc(capsys, "onsets", p)
    assert out["result"]["onset"] == pytest.approx(0.5, abs=0.001)


def test_channel_weights_rules():
    w, pos, assumed = channel_weights(("FL", "FR", "FC", "LFE", "BL", "BR"), 6)
    assert w == [1.0, 1.0, 1.0, 0.0, 1.41, 1.41] and not assumed
    w, pos, assumed = channel_weights(None, 2)
    assert w == [1.0, 1.0] and not assumed
    # review fix 1: positions from the mask are kept; an unassigned channel is weighted 1.0, nothing is assumed
    w, pos, assumed = channel_weights(("FL", "FR", "UNKNOWN"), 3)
    assert w == [1.0, 1.0, 1.0] and pos == ["FL", "FR", "UNKNOWN"] and not assumed
    w, pos, assumed = channel_weights(("FL", "FR", "LFE", "UNKNOWN"), 4)
    assert w == [1.0, 1.0, 0.0, 1.0] and not assumed


@pytest.mark.parametrize("fs", (8000, 192000))
def test_sample_rates_8k_192k(tmp_path, capsys, fs):
    x = np.zeros(int(1.5 * fs))
    step = int(0.6 * fs) + 3
    x[step:] = G.tone(fs, 1.5, 997.0 if fs == 8000 else 1000.0, 0.1)[: x.size - step]
    p = str(tmp_path / f"r{fs}.wav")
    G.write_wav(p, np.stack([x, x], 1), fs, "s24")
    _, out = run_inproc(capsys, "onsets", p)
    assert abs(out["result"]["onset"] - step / fs) <= 0.001
    tone = G.tone(fs, 10.0, 997.0, G.db_amp(-20.0))
    q = str(tmp_path / f"t{fs}.wav")
    G.write_wav(q, np.stack([tone, tone], 1), fs, "f32")
    _, out = run_inproc(capsys, "loudness", q)
    assert out["result"]["integrated_lufs"] == pytest.approx(-20.0, abs=0.05)
    _, out = run_inproc(capsys, "true-peak", q)
    assert out["result"]["oversampling"] == (8 if fs == 8000 else 4)
    # the abrupt start/end of the tone overshoots slightly after band-limited reconstruction (about 0.06 dB at
    # 8 kHz), so the reference is an ideal FFT reconstruction of the same samples, not the nominal -20 dB
    y = np.stack([tone, tone], 1).astype(np.float32).astype(np.float64)
    assert out["result"]["true_peak_dbtp"] == pytest.approx(_ideal_true_peak_db(y, 8), abs=0.02)
    assert out["result"]["true_peak_dbtp"] == pytest.approx(-20.0, abs=0.1)


def test_list_chunk_before_fmt(tmp_path, capsys):
    fs = 44100
    x = G.tone(fs, 0.5, 440.0, 0.5)
    info = G.chunk(b"LIST", b"INFOINAM" + struct.pack("<I", 5) + b"test\x00\x00")
    p = str(tmp_path / "list.wav")
    truth = G.write_wav(p, x, fs, "s16", before_fmt=[info, G.chunk(b"junk", b"\x00" * 7)])
    assert np.array_equal(_read_all(p), truth)
    code, out = run_inproc(capsys, "audio-info", p)
    assert code == 0 and out["result"]["frames"] == x.size


def test_odd_sized_chunks(tmp_path, capsys):
    fs = 22050
    x = G.tone(fs, 0.1, 440.0, 0.5)[:2205]       # odd frame count of u8 mono -> odd data size + pad byte
    p = str(tmp_path / "odd.wav")
    odd = G.chunk(b"abcd", b"xyz")              # 3-byte body + pad
    trailing = G.chunk(b"zzzz", b"12345")
    truth = G.write_wav(p, x, fs, "u8", after_fmt=[odd], after_data=[trailing])
    y = _read_all(p)
    assert y.shape == (2205, 1) and np.array_equal(y, truth)
    code, out = run_inproc(capsys, "audio-info", p)
    assert code == 0 and out["status"] == "ok" and out["result"]["frames"] == 2205
    # an odd chunk written WITHOUT its pad byte breaks the chunk walk: must not crash or invent data
    bad = str(tmp_path / "odd_nopad.wav")
    G.write_wav(bad, x, fs, "u8", after_fmt=[G.chunk(b"abcd", b"xyz", pad=False)])
    code, out = run_inproc(capsys, "audio-info", bad)
    assert code in (0, 2, 3)
    assert out["schema"] in ("tig.media-result/v0", "tig.error/v0")


def test_corrupt_block_align(tmp_path, capsys):
    fs = 48000
    for kind, ch, ba in (("s16", 2, 2), ("s24", 2, 4), ("f32", 1, 8), ("s16", 1, 0)):
        p = str(tmp_path / f"ba_{kind}_{ba}.wav")
        G.write_wav(p, np.zeros((10, ch)), fs, kind, fmt=G.fmt_body(kind, ch, fs, block_align=ba))
        code, out = run_inproc(capsys, "loudness", p)
        assert code == 2 and out["code"] == "INPUT_UNSUPPORTED" and "block_align" in out["message"], out


def test_other_bad_headers(tmp_path, capsys):
    fs = 48000
    cases = {
        "float16": G.fmt_body("f32", 1, fs, bits=16, block_align=2),
        "rate_low": G.fmt_body("s16", 1, 4000),
        "rate_high": G.fmt_body("s16", 1, 768000),
        "ch9": G.fmt_body("s16", 9, fs),
        "short_fmt": b"\x01\x00\x01\x00",
        "ext_short": struct.pack("<HHIIHH", 0xFFFE, 1, fs, fs * 2, 2, 16),
    }
    for name, fmt in cases.items():
        p = str(tmp_path / f"{name}.wav")
        G.write_wav(p, np.zeros((10, 1)), fs, "s16", fmt=fmt)
        code, out = run_inproc(capsys, "audio-info", p)
        assert code == 2 and out["code"] == "INPUT_UNSUPPORTED", (name, out)
    # extensible with a non-standard GUID tail
    p = str(tmp_path / "ext_badguid.wav")
    body = G.fmt_body("s16", 1, fs, extensible=True)[:-12] + b"\x11" * 12
    G.write_wav(p, np.zeros((10, 1)), fs, "s16", fmt=body)
    code, out = run_inproc(capsys, "audio-info", p)
    assert code == 2 and "GUID" in out["message"]


def test_no_data_chunk_and_partial_frame(tmp_path, capsys):
    fs = 8000
    p = str(tmp_path / "nodata.wav")
    fmtc = G.chunk(b"fmt ", G.fmt_body("s16", 1, fs))
    with open(p, "wb") as f:
        body = b"WAVE" + fmtc
        f.write(b"RIFF" + struct.pack("<I", len(body)) + body)
    code, out = run_inproc(capsys, "loudness", p)
    assert code == 3 and out["result"]["frames"] == 0
    q = str(tmp_path / "partialframe.wav")
    G.write_wav(q, np.zeros((0, 2)), fs, "s16", data_raw=b"\x01\x00\x02\x00\x03\x00\x04\x00\x05")
    code, out = run_inproc(capsys, "audio-info", q)
    assert code == 3 and out["result"]["frames"] == 2   # 9 bytes = 2 whole 4-byte frames + 1 byte
    assert "TRUNCATED" in [w["code"] for w in out["warnings"]]


def test_onsets_all_hysteresis(tmp_path, capsys):
    fs = 48000
    x = np.zeros(3 * fs)
    beep = G.tone(fs, 0.1, 1000.0, 0.5)
    for t in (0.5, 0.63, 1.5, 2.5):  # 0.63 s follows a 30 ms gap: within the 50 ms hysteresis -> same onset
        s = int(t * fs)
        x[s:s + beep.size] = beep
    p = str(tmp_path / "beeps.wav")
    G.write_wav(p, x, fs, "s16")
    code, out = run_inproc(capsys, "onsets", p, "--all")
    assert code == 0
    starts = [o["onset"] for o in out["result"]["onsets"]]
    assert len(starts) == 3, out["result"]["onsets"]
    for got, want in zip(starts, (0.5, 1.5, 2.5)):
        assert abs(got - want) <= 0.001
    assert out["result"]["onsets"][0]["end"] >= 0.72


def test_onset_floor_noise_only(tmp_path, capsys):
    fs = 48000
    p = str(tmp_path / "hiss.wav")
    G.write_wav(p, G.noise(fs, G.db_amp(-75.0), 4), fs, "f32")
    code, out = run_inproc(capsys, "onsets", p)
    assert code == 0 and out["status"] == "empty" and out["result"]["onset"] is None


def test_max_seconds_resource_limit(tmp_path, capsys):
    fs = 48000
    p = str(tmp_path / "long.wav")
    G.write_wav(p, G.tone(fs, 3.0, 440.0, 0.3), fs, "s16")
    code, out = run_inproc(capsys, "loudness", p, "--max-seconds", "1.0")
    assert code == 6 and out["code"] == "RESOURCE_LIMIT"
    part = out["details"]["partial_result"]
    assert part["frames"] == fs and part["integrated_lufs"] is not None
    code, out = run_inproc(capsys, "loudness", p, "--max-seconds", "5")
    assert code == 0


def test_bad_inputs_and_arguments(tmp_path, capsys):
    code, out = run_inproc(capsys, "loudness", str(tmp_path / "missing.wav"))
    assert code == 2 and out["code"] == "INPUT_NOT_FOUND"
    code, out = run_inproc(capsys, "loudness", str(tmp_path))
    assert code == 2 and out["code"] == "INPUT_NOT_A_FILE"
    p = str(tmp_path / "ok.wav")
    G.write_wav(p, G.tone(8000, 0.5, 440.0, 0.3), 8000, "s16")
    for bad in (["av-offset", p], ["av-offset", p, "--visual-times", "1,x"],
                ["av-offset", p, "--visual-times", "1", "--window", "-1"],
                ["onsets", p, "--rel-db", "nan"], ["loudness", p, "--max-seconds", "0"]):
        code, out = run_inproc(capsys, *bad)
        assert code == 2 and out["schema"] == "tig.error/v0" and out["code"] == "ARGUMENT_INVALID", bad
    ev = tmp_path / "ev.json"
    for content in ("not json", json.dumps({"result": {}}), json.dumps({"result": {"events": [{"start": "x"}]}})):
        ev.write_text(content, encoding="utf-8")
        code, out = run_inproc(capsys, "av-offset", p, "--visual-events", str(ev))
        assert code == 2 and out["code"] == "ARGUMENT_INVALID", content


def test_log_prefix_parsing():
    assert strip_log_prefixes("[aac @ 0000012345] Error decoding frame") == "Error decoding frame"
    assert strip_log_prefixes("[in#0/mov @ 0x1] [aac @ 0x2] Too many bits") == "Too many bits"
    assert strip_log_prefixes("  [a] [b @ c] [d @ 0xe] msg [x] y") == "msg [x] y"
    assert strip_log_prefixes("plain") == "plain"


@pytest.mark.needs_ffmpeg
def test_ffmpeg_literal_path_and_truncated_stream(tmp_path, capsys, ffmpeg):
    import subprocess
    fs = 48000
    x, idx = G.beep_track(fs, 4.0, [1.0, 3.0])
    wav = str(tmp_path / "src.wav")
    G.write_wav(wav, x, fs, "s16")
    # a name ffmpeg would treat as a pattern or protocol if it were not passed literally
    d = tmp_path / "dir with spaces"
    d.mkdir()
    mkv = str(d / "clip%03d concat:a.mkv")
    p = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", wav, "-c:a", "flac",
                        "file:" + mkv], capture_output=True, timeout=120)
    assert p.returncode == 0, p.stderr
    code, out = run_inproc(capsys, "onsets", mkv)
    assert code == 0 and abs(out["result"]["onset"] - 1.0) <= 0.001, out
    code, out = run_inproc(capsys, "audio-info", mkv)
    assert out["result"]["frames"] == x.shape[0] and out["result"]["container"].startswith("matroska")
    # the same stream cut in half: must not come back as a silent, complete "ok"
    with open(mkv, "rb") as f:
        data = f.read()
    cut = str(d / "cut.mkv")
    with open(cut, "wb") as f:
        f.write(data[: len(data) // 2])
    code, out = run_inproc(capsys, "loudness", cut)
    assert code in (2, 3), out
    if code == 3:
        assert {"TRUNCATED", "DECODE_ERRORS"} & {w["code"] for w in out["warnings"]}
    # random bytes with a non-WAV extension: ffmpeg cannot identify it -> exit 2
    rnd = str(tmp_path / "noise.bin")
    with open(rnd, "wb") as f:
        f.write(os.urandom(5000))
    code, out = run_inproc(capsys, "audio-info", rnd)
    assert code == 2 and out["code"] in ("INPUT_UNSUPPORTED", "INPUT_NO_STREAM")
    # a video with no audio stream
    vid = str(tmp_path / "silent_video.mp4")
    p = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        "color=c=black:s=64x64:r=10:d=1", "-c:v", "mpeg4", vid], capture_output=True, timeout=120)
    assert p.returncode == 0
    code, out = run_inproc(capsys, "loudness", vid)
    assert code == 2 and out["code"] == "INPUT_NO_STREAM"


def test_human_output_and_piped_json_one_object(tmp_path):
    p = str(tmp_path / "h.wav")
    G.write_wav(p, G.tone(48000, 1.0, 1000.0, 0.1), 48000, "s16")
    r = run_sub("loudness", p)
    assert r.returncode == 0 and b"integrated" in r.stdout and not r.stdout.strip().startswith(b"{")
    r = run_sub("true-peak", p, "--json", "--no-hash")
    lines = [ln for ln in r.stdout.decode("utf-8").splitlines() if ln.strip()]
    assert len(lines) == 1
    out = strict_json(lines[0])
    assert out["input"]["sha256"] is None and out["input"]["size"] == os.path.getsize(p)
