"""Regression tests for the independent review of Stream B (an internal stream report, not published, "Review fixes")."""
from __future__ import annotations

import math
import hashlib
import re
import os
import struct
import subprocess

import numpy as np
import pytest

import audio_gen as G
from audio_helpers import make_sparse_file, run_inproc, run_sub, strict_json
from media_core.audio import dsp
from media_core.audio.analysis import OnsetDetector, OnsetReference, TruePeak, power, threshold_power
from test_audio import _ideal_true_peak_db

FOUR_G = 1 << 32


# ---------------------------------------------------------------------------- fix 1: partial channel masks

def test_channel_mask_partial_assignment(tmp_path, capsys):
    """Mask 0x0B = FL, FR, LFE; the 4th channel is unassigned. LFE must stay excluded, the 4th weighted 1.0."""
    fs = 48000
    x = np.stack([G.tone(fs, 5, 500, 0.05), G.tone(fs, 5, 700, 0.05), G.tone(fs, 5, 60, 0.9),
                  G.tone(fs, 5, 900, 0.05)], 1)
    p = str(tmp_path / "m0b.wav")
    G.write_wav(p, x, fs, "f32", extensible=True, mask=0x0B)
    code, out = run_inproc(capsys, "loudness", p)
    r = out["result"]
    assert code == 0
    assert r["channel_positions"] == ["FL", "FR", "LFE", "UNKNOWN"]
    assert r["channel_weights"] == [1.0, 1.0, 0.0, 1.0]
    w = [w for w in out["warnings"] if w["code"] == "CHANNEL_POSITION_UNKNOWN"]
    assert w and "3" in w[0]["message"] and w[0]["count"] == 1
    assert "CHANNEL_ORDER_ASSUMED" not in [w["code"] for w in out["warnings"]]
    # LFE excluded: identical to the same file with the LFE channel silent
    x2 = x.copy()
    x2[:, 2] = 0.0
    p2 = str(tmp_path / "m0b_nolfe.wav")
    G.write_wav(p2, x2, fs, "f32", extensible=True, mask=0x0B)
    _, out2 = run_inproc(capsys, "loudness", p2)
    assert r["integrated_lufs"] == pytest.approx(out2["result"]["integrated_lufs"], abs=1e-9)
    # expected value from the three weight-1 tones alone, through the K-weighting response of the published
    # 48 kHz table (evaluated here, not through the filter under test)
    def k_gain(f):
        z = np.exp(-2j * np.pi * f / fs)
        h = 1.0
        for b, a in (dsp.BS1770_48K_PREFILTER, dsp.BS1770_48K_RLB):
            h = h * np.polyval(b[::-1], z) / np.polyval(a[::-1], z)
        return abs(h) ** 2
    expect = -0.691 + 10 * math.log10(sum(0.05 ** 2 / 2 * k_gain(f) for f in (500.0, 700.0, 900.0)))
    assert r["integrated_lufs"] == pytest.approx(expect, abs=0.02)
    # the pre-fix behaviour (mask discarded, LFE weighted 1.41) would be about 18 LU louder
    assert r["integrated_lufs"] < -20.0


def test_channel_mask_fewer_bits_than_channels(tmp_path, capsys):
    fs = 48000
    x = np.stack([G.tone(fs, 2, 300 + 100 * c, 0.1) for c in range(8)], 1)
    p = str(tmp_path / "m3f_8ch.wav")
    G.write_wav(p, x, fs, "s24", extensible=True, mask=0x3F)    # 5.1 mask, 8 channels
    _, out = run_inproc(capsys, "loudness", p)
    r = out["result"]
    assert r["channel_positions"] == ["FL", "FR", "FC", "LFE", "BL", "BR", "UNKNOWN", "UNKNOWN"]
    assert r["channel_weights"] == [1.0, 1.0, 1.0, 0.0, 1.41, 1.41, 1.0, 1.0]
    w = [w for w in out["warnings"] if w["code"] == "CHANNEL_POSITION_UNKNOWN"][0]
    assert w["count"] == 2 and "6,7" in w["message"]


# ------------------------------------------------------------------------- fix 2: > 4 GiB, wrapped sizes

def _hdr(fs, declared, riff=None):
    fmt = G.chunk(b"fmt ", G.fmt_body("s16", 1, fs))
    body_len = 4 + len(fmt) + 8 + declared
    return (b"RIFF" + struct.pack("<I", (body_len if riff is None else riff) & 0xFFFFFFFF) + b"WAVE" + fmt
            + b"data" + struct.pack("<I", declared & 0xFFFFFFFF))


def _sparse(tmp_path, name, size, writes):
    p = str(tmp_path / name)
    try:
        ok = make_sparse_file(p, size, writes)
    except OSError as e:
        pytest.skip(f"cannot create a sparse file here: {e}")
    if not ok:
        pytest.skip("filesystem did not keep the file sparse")
    return p


@pytest.mark.parametrize("case", ["to_eof", "chunk_after", "ambiguous", "ffff"])
def test_wav_over_4gib_wrapped_sizes(tmp_path, capsys, case):
    fs = 48000
    actual = FOUR_G + 9600                     # true data size; the 32-bit field holds 9600
    h = _hdr(fs, actual)
    off = len(h)
    if case == "to_eof":
        size, writes, frames, code_w = off + actual, [(0, h), (off + actual - 2, b"\x01\x00")], actual // 2, \
            "SIZE_WRAPPED"
    elif case == "chunk_after":
        tail = G.chunk(b"LIST", b"INFOabcd")
        size = off + actual + len(tail)
        writes, frames, code_w = [(0, h), (off + actual, tail)], actual // 2, "SIZE_WRAPPED"
    elif case == "ambiguous":
        size = off + actual + 1234             # junk tail that is not a chunk: no candidate length fits
        writes, frames, code_w = [(0, h), (size - 4, b"\xff\xfe\xfd\xfc")], 9600 // 2, "SIZE_WRAPPED_SUSPECTED"
    else:
        h = _hdr(fs, 0xFFFFFFFF)
        size = off + actual
        writes, frames, code_w = [(0, h)], actual // 2, "DATA_SIZE_UNSET"
    p = _sparse(tmp_path, f"big_{case}.wav", size, writes)
    try:
        code, out = run_inproc(capsys, "audio-info", p, "--no-hash")
        assert code == 3 and out["status"] == "partial", out
        assert code_w in [w["code"] for w in out["warnings"]], out["warnings"]
        assert out["result"]["frames"] == frames
        # the reader really reaches the far end of the data (last frame written as 1)
        if case == "to_eof":
            from media_core.audio.wav import WavReader, parse_wav
            info = parse_wav(p)
            info.data_offset += info.data_bytes - 2 * 4
            info.data_bytes = 8
            info.frames = 4
            last = np.concatenate(list(WavReader(info).blocks(4)))
            assert last[-1, 0] == pytest.approx(1 / 32768)
    finally:
        os.remove(p)


def test_data_size_ffff_small_file(tmp_path, capsys):
    fs = 8000
    raw, truth = G.quantize(G.tone(fs, 0.5, 440, 0.5)[:, None], "s16")
    p = str(tmp_path / "ffff.wav")
    with open(p, "wb") as f:
        f.write(_hdr(fs, 0xFFFFFFFF, riff=0xFFFFFFFF) + raw)
    code, out = run_inproc(capsys, "audio-info", p)
    assert code == 3 and out["result"]["frames"] == truth.shape[0]
    assert "DATA_SIZE_UNSET" in [w["code"] for w in out["warnings"]]
    assert "TRUNCATED" not in [w["code"] for w in out["warnings"]]


# ----------------------------------------------------------------------- fix 3: OnsetReference feed sizes

def test_onset_reference_feed_size_independent():
    fs = 44100
    x, idx = G.beep_track(fs, 1.5, [0.0005, 0.5, 0.62, 1.3])
    p = power(x)

    def run(block):
        r = OnsetReference(fs)
        for s in range(0, p.size, block):
            r.feed_power(p[s:s + block])
        ref = r.finish()
        d = OnsetDetector(fs, r.B, threshold_power(ref, -20.0, -60.0), all_onsets=True)
        for s in range(0, p.size, block):
            d.feed_power(p[s:s + block])
        d.finish()
        return ref, d.first, [tuple(e[:2]) for e in d.events]

    whole = run(p.size)
    for block in (1, 13, 44, 1000, 4410, 65536):
        ref, first, events = run(block)
        assert ref == pytest.approx(whole[0], rel=1e-12, abs=0), block
        assert first == whole[1] and events == whole[2], block


# ------------------------------------------------------------------------ fix 4: data size 0 + samples

def test_data_size_zero_unfinished_writer(tmp_path, capsys):
    fs = 48000
    x, pre, step = (G.tone(fs, 1.0, 1000, 0.5), None, None)
    raw, truth = G.quantize(np.concatenate([np.zeros(fs // 2), x])[:, None], "s16")
    p = str(tmp_path / "zero_then_samples.wav")
    with open(p, "wb") as f:
        f.write(_hdr(fs, 0, riff=0) + raw)
    code, out = run_inproc(capsys, "onsets", p)
    assert code == 3 and out["status"] == "partial"
    assert "DATA_SIZE_ZERO" in [w["code"] for w in out["warnings"]]
    assert out["result"]["frames"] == truth.shape[0]
    assert out["result"]["onset"] == pytest.approx(0.5, abs=0.001)
    # a genuinely empty data chunk followed by another chunk stays empty, without that warning
    q = str(tmp_path / "zero_then_list.wav")
    with open(q, "wb") as f:
        f.write(_hdr(fs, 0) + G.chunk(b"LIST", b"INFOabcd"))
    code, out = run_inproc(capsys, "onsets", q)
    assert code == 0 and out["status"] == "empty" and out["warnings"] == []


# --------------------------------------------------------------- fix 5: .wav name, not RIFF -> ffmpeg

@pytest.mark.needs_ffmpeg
def test_wav_extension_not_riff_falls_back_to_ffmpeg(tmp_path, capsys, ffmpeg):
    fs = 48000
    x, idx = G.beep_track(fs, 2.0, [1.0])
    src = str(tmp_path / "src.wav")
    G.write_wav(src, x, fs, "s16")
    fake = str(tmp_path / "really_flac.wav")
    r = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", src, "-c:a", "flac", "-f", "flac",
                        "file:" + fake], capture_output=True, timeout=120)
    assert r.returncode == 0, r.stderr
    code, out = run_inproc(capsys, "onsets", fake)
    assert code == 0 and out["status"] == "ok"
    assert "EXTENSION_MISMATCH" in [w["code"] for w in out["warnings"]]
    assert out["result"]["onset"] == pytest.approx(1.0, abs=0.001)
    # without ffmpeg the file is not decodable: exit 2 naming RIFF/WAVE, not exit 4
    missing = str(tmp_path / "no_ffmpeg.exe")
    r = run_sub("onsets", fake, "--json", env_extra={"TIG_FFMPEG": missing, "TIG_FFPROBE": missing})
    assert r.returncode == 2
    err = strict_json(r.stdout.decode("utf-8"))
    assert err["code"] == "INPUT_UNSUPPORTED" and "RIFF/WAVE" in err["message"]


# ------------------------------------------------------------------------------ fix 6: true-peak tests

@pytest.mark.parametrize("fs", (44100, 48000))
def test_true_peak_quarter_sample_crest(tmp_path, capsys, fs):
    """fs/4 sine whose crests fall a quarter sample after a sample: sample peak cos(pi/8) = -0.69 dB below the
    amplitude, and a 2x interpolator (half-sample points) reads the same -0.69 dB. 4x or more lands on the crest.
    Raised-cosine fades (50 ms) keep edge ringing out of the measurement."""
    n = np.arange(fs)
    amp = 0.5
    x = amp * np.cos(np.pi * n / 2 - np.pi / 8)
    nf = int(0.05 * fs)
    ramp = 0.5 - 0.5 * np.cos(np.pi * np.arange(nf) / nf)
    x[:nf] *= ramp
    x[-nf:] *= ramp[::-1]
    p = str(tmp_path / "quarter.wav")
    G.write_wav(p, np.stack([x, x], 1), fs, "f64")
    _, out = run_inproc(capsys, "true-peak", p)
    r = out["result"]
    want = 20 * math.log10(amp)
    assert r["sample_peak_dbfs"] == pytest.approx(want + 20 * math.log10(math.cos(math.pi / 8)), abs=0.01)
    assert r["true_peak_dbtp"] == pytest.approx(want, abs=0.05), r
    assert r["true_peak_dbtp"] == pytest.approx(_ideal_true_peak_db(np.stack([x, x], 1), 16), abs=0.05)


def test_true_peak_2x_would_fail_quarter_crest():
    """Direct check that the fixture above discriminates: the same signal measured at 2x reads >= 0.5 dB low."""
    fs = 48000
    n = np.arange(fs)
    x = 0.5 * np.cos(np.pi * n / 2 - np.pi / 8)
    t2 = TruePeak(fs, 1, 2)
    t2.feed(x[:, None])
    t8 = TruePeak(fs, 1)
    t8.feed(x[:, None])
    assert t8.finish()["true_peak_dbtp"] - t2.finish()["true_peak_dbtp"] >= 0.5


# ------------------------------------------------------------------- fix 7: K-weighting from the table only

def test_kweighting_prototype_derived_from_table():
    """The analog prototype is computed from the BS.1770 48 kHz table at import time; re-discretising it at other
    rates keeps the 48 kHz magnitude response (differences are the RLB numerator convention and warping)."""
    proto = dsp.PREFILTER_PROTOTYPE
    assert 1600 < proto["f0"] < 1800 and 0.70 < proto["q"] < 0.72
    assert 20 * math.log10(proto["vh"]) == pytest.approx(4.0, abs=0.01)
    assert 30 < dsp.RLB_PROTOTYPE["f0"] < 45 and dsp.RLB_PROTOTYPE["q"] == pytest.approx(0.5, abs=0.01)
    src = open(dsp.__file__, encoding="utf-8").read()
    # The withdrawn recalled literals are checked by hash prefix so this file does not carry them either.
    withdrawn = {'04e685450ec230b5', '278cf56c915e0f5a', '2c5e707c6c0bf17d', '4a1649d7ab0159c3', '72932de2bc7e249b', 'bbf244c8fe9ed89b'}
    for tok in re.findall(r"\d+\.\d+", src):
        for n in (6, 7):
            assert hashlib.sha256(tok[:n].encode()).hexdigest()[:16] not in withdrawn, tok

    def resp(secs, fs, f):
        z = np.exp(-1j * 2 * np.pi * f / fs)
        h = np.ones_like(z)
        for b, a in secs:
            h = h * np.polyval(b[::-1], z) / np.polyval(a[::-1], z)
        return 20 * np.log10(np.abs(h))

    f = np.array([20, 40, 100, 500, 1000, 1681, 3000, 5000, 8000, 12000, 15000.0])
    ref = resp([dsp.BS1770_48K_PREFILTER, dsp.BS1770_48K_RLB], 48000, f)
    for fs in (44100, 96000):
        d = resp(dsp.kweighting_sections(fs), fs, f) - ref
        assert np.max(np.abs(d)) < 0.03, (fs, d)
