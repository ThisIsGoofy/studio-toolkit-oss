"""Audio commands for `tig-media` (specs/media-core-audio.md section 5).

Registry contract: see media_core.cli. This module imports only the standard library and the frozen
contract helpers at import time; numpy and the analysers are imported inside `run`, so `--help` works
without numpy.
"""
from __future__ import annotations

import argparse
import json
import math
import os

from .. import _contracts as C

BLOCK_FRAMES = 1 << 16
DAMAGE_CODES = ("TRUNCATED", "DECODE_ERRORS", "NONFINITE_SAMPLES", "DATA_SIZE_UNSET", "DATA_SIZE_ZERO",
                "SIZE_WRAPPED", "SIZE_WRAPPED_SUSPECTED")


# ----------------------------------------------------------------------------------------------- arguments

def _finite_float(lo: float | None = None, hi: float | None = None, lo_open: bool = False):
    def conv(text: str) -> float:
        try:
            v = float(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
        if not math.isfinite(v):
            raise argparse.ArgumentTypeError(f"must be finite: {text!r}")
        if lo is not None and (v <= lo if lo_open else v < lo):
            raise argparse.ArgumentTypeError(f"must be {'>' if lo_open else '>='} {lo}: {text!r}")
        if hi is not None and v > hi:
            raise argparse.ArgumentTypeError(f"must be <= {hi}: {text!r}")
        return v
    return conv


def _time_list(text: str) -> list[float]:
    out = []
    for part in text.split(","):
        try:
            v = float(part.strip())
        except ValueError:
            raise argparse.ArgumentTypeError(f"visual times must be comma-separated seconds: {text!r}") from None
        if not math.isfinite(v):
            raise argparse.ArgumentTypeError(f"visual times must be finite: {text!r}")
        out.append(v)
    return out


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("input", help="WAV file (read directly) or any media file with audio (decoded by ffmpeg)")
    p.add_argument("--max-seconds", type=_finite_float(0.0, lo_open=True), default=None,
                   help="stop after this much audio (RESOURCE_LIMIT, exit 6, with partial results)")


# -------------------------------------------------------------------------------------------------- running

class _Run:
    """Shared plumbing: input checks, hashing, source, streaming loop, envelope."""

    def __init__(self, command: str, args: argparse.Namespace):
        from .source import open_source

        self.command, self.args = command, args
        self.path = C.check_input_file(args.input)
        if args.no_hash:
            self.sha, self.size = None, os.path.getsize(self.path)
        else:
            self.sha, self.size = C.sha256_file(self.path)
        self.src = open_source(self.path, args.ffmpeg, args.ffprobe)
        self.info = self.src.info
        self.fs = self.info.sample_rate
        self.nonfinite = 0
        self.warnings: list = []

    def max_frames(self) -> int | None:
        ms = getattr(self.args, "max_seconds", None)
        return None if ms is None else max(1, int(math.floor(ms * self.fs)))

    def stream(self, on_samples=(), on_power=(), count: bool = True, stop=None) -> int:
        """One pass over the audio. `count=False` for a second pass (non-finite samples counted once);
        `stop()` returning True ends the pass early."""
        import numpy as np

        from .analysis import power

        gen = self.src.blocks(BLOCK_FRAMES, self.max_frames())
        try:
            for x in gen:
                bad = ~np.isfinite(x)
                if bad.any():
                    if count:
                        self.nonfinite += int(bad.sum())
                    x = np.where(bad, 0.0, x)
                for f in on_samples:
                    f(x)
                if on_power:
                    p = power(x)
                    for f in on_power:
                        f(p)
                if stop is not None and stop():
                    break
        finally:
            gen.close()  # stops ffmpeg when the pass ends early
        return self.src.frames_read

    def base(self, frames: int) -> dict:
        return {"frames": frames, "duration": frames / self.fs, "sample_rate": self.fs,
                "channels": self.info.channels, "start_time": self.info.start_time}

    def done(self, result: dict, params: dict, status: str, human: str) -> C.Result:
        warnings, seen = [], set()
        for w in list(self.src.warnings) + self.warnings:  # a second pass may repeat a source warning
            key = (w.code, w.message) if isinstance(w, C.Warning_) else (w.get("code"), w.get("message"))
            if key not in seen:
                seen.add(key)
                warnings.append(w)
        if self.nonfinite:
            warnings.append(C.Warning_("NONFINITE_SAMPLES", "NaN or infinite samples were replaced by 0",
                                       count=self.nonfinite))
        codes = {w.code if isinstance(w, C.Warning_) else w.get("code") for w in warnings}
        if codes & set(DAMAGE_CODES):
            status = "partial"
        params = dict(params)
        params["max_seconds"] = getattr(self.args, "max_seconds", None)
        if self.src.capped:
            wl = [w.as_dict() if isinstance(w, C.Warning_) else w for w in warnings]
            raise C.MediaError("RESOURCE_LIMIT", f"--max-seconds {self.args.max_seconds} reached; the result "
                                                 f"covers the first {result.get('duration')} s only",
                               partial_result=result, warnings=wl, params=params)
        return C.Result(command=self.command, result=result, status=status, params=params, warnings=warnings,
                        input_path=self.args.input, input_sha256=self.sha, input_size=self.size, human=human)


def _fmt_s(t) -> str:
    return "none" if t is None else f"{t:.4f} s"


def _fmt_ms(t) -> str:
    return "n/a" if t is None else f"{t * 1000.0:.1f} ms"


def _fmt_db(v, unit) -> str:
    return "n/a" if v is None else f"{v:.2f} {unit}"


# ------------------------------------------------------------------------------------------------- commands

class AudioInfoCmd:
    help = "audio format, rate, channels, sample type, frames, duration and start time"

    def add_arguments(self, p):
        _add_common(p)

    def run(self, args):
        r = _Run("audio-info", args)
        if r.info.frames is None or args.max_seconds is not None:
            frames = r.stream()  # non-WAV: decode to count frames exactly
        else:
            frames = r.info.frames
        d = r.info.as_dict()
        d["frames"] = frames
        d["duration"] = frames / r.fs
        human = (f"{d['container']} {d['codec']} {d['sample_format']}, {r.fs} Hz, {d['channels']} ch, "
                 f"{frames} frames ({d['duration']:.4f} s), start {d['start_time']:.4f} s")
        return r.done(d, {}, "empty" if frames == 0 else "ok", human)


class FirstSoundCmd:
    help = "time of the first sample whose channel power reaches --floor-db (leading silence)"

    def add_arguments(self, p):
        _add_common(p)
        p.add_argument("--floor-db", type=_finite_float(-200.0, 0.0), default=-60.0,
                       help="level in dBFS (channel power) that counts as sound (default -60)")

    def run(self, args):
        from .analysis import FirstSound

        r = _Run("first-sound", args)
        fsd = FirstSound(r.fs, args.floor_db)
        frames = r.stream(on_power=[fsd.feed_power])
        res = r.base(frames)
        t0 = r.info.start_time
        if fsd.index is None:
            res.update(first_sound=None, leading_silence=None, first_sound_sample=None)
        else:
            t = t0 + fsd.index / r.fs
            res.update(first_sound=t, leading_silence=t - t0, first_sound_sample=fsd.index)
        res["resolution"] = 1.0 / r.fs
        human = f"first sound at {_fmt_s(res['first_sound'])}; leading silence {_fmt_ms(res['leading_silence'])}"
        return r.done(res, {"floor_db": args.floor_db}, "empty" if fsd.index is None else "ok", human)


class OnsetsCmd:
    help = "onset: first 1 ms block within --rel-db of the loudest 100 ms window (--all: every onset)"

    def add_arguments(self, p):
        _add_common(p)
        p.add_argument("--rel-db", type=_finite_float(-120.0, 0.0), default=-20.0,
                       help="threshold relative to the loudest 100 ms window, dB (default -20)")
        p.add_argument("--floor-db", type=_finite_float(-200.0, 0.0), default=-60.0,
                       help="a loudest window below this level (dBFS) counts as silence (default -60)")
        p.add_argument("--all", action="store_true", help="report every onset (6 dB / 50 ms hysteresis)")

    def run(self, args):
        from .analysis import OnsetDetector, OnsetReference, db10, threshold_power

        r = _Run("onsets", args)
        ref_pass = OnsetReference(r.fs)
        frames = r.stream(on_power=[ref_pass.feed_power])            # pass 1: loudest 100 ms window
        ref = ref_pass.finish()
        thr = threshold_power(ref, args.rel_db, args.floor_db)
        B = ref_pass.B
        det = None
        if thr is not None:                                            # pass 2: first block at the threshold
            det = OnsetDetector(r.fs, B, thr, all_onsets=args.all)
            r.stream(on_power=[det.feed_power], count=False, stop=lambda: det.done)
            if not det.done:
                det.finish()
        k = det.first if det is not None else None
        t0 = r.info.start_time
        res = r.base(frames)
        res.update(onset=None if k is None else t0 + k * B / r.fs, onset_block=k, reference_db=db10(ref),
                   threshold_db=None if thr is None else db10(thr), resolution=B / r.fs, block_samples=B)
        if args.all:
            evs = det.events if det is not None else []
            res["onsets"] = [{"onset": t0 + a * B / r.fs, "start": t0 + a * B / r.fs, "end": t0 + b * B / r.fs,
                              "level_db": db10(lv)} for a, b, lv in evs]
        human = f"onset at {_fmt_s(res['onset'])} (resolution {_fmt_ms(B / r.fs)})"
        if args.all:
            human += f"; {len(res['onsets'])} onset(s)"
        return r.done(res, {"rel_db": args.rel_db, "floor_db": args.floor_db, "all": bool(args.all),
                            "block_s": B / r.fs, "reference_window_s": 0.1, "passes": 1 if thr is None else 2},
                      "empty" if k is None else "ok", human)


class LoudnessCmd:
    help = "BS.1770-4 integrated loudness, momentary/short-term maximum and loudness range (EBU R128)"

    def add_arguments(self, p):
        _add_common(p)

    def run(self, args):
        from .analysis import Loudness, channel_weights

        r = _Run("loudness", args)
        weights, positions, assumed = channel_weights(r.info.positions, r.info.channels)
        if assumed:
            r.warnings.append(C.Warning_("CHANNEL_ORDER_ASSUMED", f"no channel layout in the file; "
                                                                  f"assumed {','.join(positions)}"))
        unknown = [i for i, p_ in enumerate(positions) if p_ == "UNKNOWN"]
        if unknown:
            r.warnings.append(C.Warning_("CHANNEL_POSITION_UNKNOWN",
                                         f"channel(s) {','.join(str(i) for i in unknown)} (0-based) have no position in "
                                         f"the channel mask; weighted 1.0", count=len(unknown)))
        lu = Loudness(r.fs, r.info.channels, weights)
        frames = r.stream(on_samples=[lu.feed])
        res = r.base(frames)
        res.update(lu.finish())
        res["channel_weights"] = weights
        res["channel_positions"] = positions
        res["resolution"] = 0.1
        if res["blocks_400ms"] == 0:
            r.warnings.append(C.Warning_("TOO_SHORT_FOR_INTEGRATED",
                                         f"{frames / r.fs:.4f} s of audio is shorter than one 400 ms block"))
        human = (f"integrated {_fmt_db(res['integrated_lufs'], 'LUFS')}, momentary max "
                 f"{_fmt_db(res['momentary_max_lufs'], 'LUFS')}, short-term max "
                 f"{_fmt_db(res['short_term_max_lufs'], 'LUFS')}, LRA {_fmt_db(res['lra_lu'], 'LU')}")
        return r.done(res, {"gating": "absolute -70 LUFS, relative -10 LU", "block_s": 0.4, "overlap": 0.75},
                      "empty" if res["integrated_lufs"] is None else "ok", human)


class TruePeakCmd:
    help = "BS.1770-4 Annex 2 true peak (oversampled) and sample peak"

    def add_arguments(self, p):
        _add_common(p)
        p.add_argument("--oversample", type=int, choices=(1, 2, 4, 8), default=None,
                       help="oversampling factor (default: 8 below 96 kHz, 4 up to 192 kHz, else 2)")

    def run(self, args):
        from .analysis import TruePeak

        r = _Run("true-peak", args)
        tp = TruePeak(r.fs, r.info.channels, args.oversample)
        frames = r.stream(on_samples=[tp.feed])
        res = r.base(frames)
        res.update(tp.finish())
        human = (f"true peak {_fmt_db(res['true_peak_dbtp'], 'dBTP')}, sample peak "
                 f"{_fmt_db(res['sample_peak_dbfs'], 'dBFS')} ({res['oversampling']}x)")
        return r.done(res, {"oversample": res["oversampling"],
                            "interpolator": "Kaiser-windowed sinc, 48 taps per phase, beta 9"},
                      "empty" if res["true_peak_dbtp"] is None else "ok", human)


def _visual_events(path: str) -> list[float]:
    C.check_input_file(path)
    try:
        with open(path, "rb") as f:
            raw = f.read(64 << 20)
        doc = json.loads(C.decode_json_bytes(raw))  # UTF-8 (BOM or not) or UTF-16 (PowerShell redirects)
    except (OSError, UnicodeDecodeError, ValueError) as e:
        raise C.MediaError("ARGUMENT_INVALID", f"--visual-events: not a readable JSON file: {path}: {e}") from None
    res = doc.get("result") if isinstance(doc, dict) else None
    events = res.get("events") if isinstance(res, dict) else None
    if not isinstance(events, list):
        raise C.MediaError("ARGUMENT_INVALID", f"--visual-events: no result.events list in {path}")
    out = []
    for i, ev in enumerate(events):
        v = ev.get("start") if isinstance(ev, dict) else None
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise C.MediaError("ARGUMENT_INVALID", f"--visual-events: result.events[{i}].start is not a number")
        out.append(float(v))
    return out


class AvOffsetCmd:
    help = "A/V offset: audio onset near each visual time; offset = t_audio - t_video (positive = audio late)"

    def add_arguments(self, p):
        _add_common(p)
        g = p.add_mutually_exclusive_group(required=True)
        g.add_argument("--visual-times", type=_time_list, help="comma-separated visual event times (container s)")
        g.add_argument("--visual-events", help="JSON media result whose result.events[].start are visual times")
        p.add_argument("--window", type=_finite_float(0.0, 10.0, lo_open=True), default=0.3,
                       help="search +/- this many seconds around each visual time (default 0.3)")
        p.add_argument("--rel-db", type=_finite_float(-120.0, 0.0), default=-20.0,
                       help="onset threshold relative to the loudest 100 ms in the window (default -20)")
        p.add_argument("--floor-db", type=_finite_float(-200.0, 0.0), default=-60.0,
                       help="a window whose loudest 100 ms is below this (dBFS) has no onset (default -60)")

    def run(self, args):
        from .analysis import AvOffset

        vis = args.visual_times if args.visual_times is not None else _visual_events(args.visual_events)
        r = _Run("av-offset", args)
        av = AvOffset(r.fs, r.info.start_time, vis, args.window, args.rel_db, args.floor_db)
        frames = r.stream(on_power=[av.feed_power])
        pairs = av.finish()
        offs = [p["offset"] for p in pairs if p["offset"] is not None]
        missing = sum(1 for p in pairs if p["audio_t"] is None)
        res = r.base(frames)
        res.update(pairs=pairs, mean=(sum(offs) / len(offs)) if offs else None, min=min(offs) if offs else None,
                   max=max(offs) if offs else None, resolution=1.0 / r.fs, found=len(offs), missing=missing)
        status = "ok" if pairs else "empty"
        if missing:
            r.warnings.append(C.Warning_("ONSET_NOT_FOUND", f"no audio onset within +/-{args.window} s of "
                                                            f"{missing} visual time(s)", count=missing))
            status = "partial"
        lines = [f"visual {p['visual_t']:.4f} s -> audio {_fmt_s(p['audio_t'])}"
                 + ("" if p["offset"] is None else f", offset {p['offset'] * 1000:+.1f} ms") for p in pairs]
        if offs:
            lines.append(f"mean offset {res['mean'] * 1000:+.1f} ms")
        return r.done(res, {"window": args.window, "rel_db": args.rel_db, "floor_db": args.floor_db,
                            "visual_source": "times" if args.visual_times is not None else "events",
                            "visual_count": len(vis),
                            "refinement": "first sample whose trailing 1 ms mean power reaches the threshold"},
                      status, "\n".join(lines) or "no visual times")


COMMANDS: dict = {
    "audio-info": AudioInfoCmd(),
    "first-sound": FirstSoundCmd(),
    "onsets": OnsetsCmd(),
    "loudness": LoudnessCmd(),
    "true-peak": TruePeakCmd(),
    "av-offset": AvOffsetCmd(),
}
