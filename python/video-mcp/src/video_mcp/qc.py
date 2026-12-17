"""`qc`: one call reporting integrity, black / frozen / silent segments, loudness and true peak
against targets given as parameters. Every check is `pass`, `fail` or `not_measured`, with the
measured number. Nothing is ever reported as passed unless it was measured cleanly, and there are
no taste checks.

Strictness rules (a check can only `pass` on a clean measurement):
- **integrity**: `pass` only if media-core `scan` returned status `ok` with timed frames
  (`kept_frames` > 0), no decode errors, discontinuities or truncation, and the filter pass saw one
  frame size. Damage media-core measured (status `partial`), a resolution change, or a failed
  ffmpeg filter pass → `fail`. No timed frames (`kept_frames` 0, status `empty`) or a scan that
  could not run → `not_measured`.
- **black / frozen / silence**: `fail` when a measured segment exceeds the limit (that evidence
  stands); otherwise `pass` only if the filter pass was clean (no unparsed lines, decode errors,
  discontinuities, missing timestamps or resolution change) **and** (video checks) the scan was
  `ok`; else `not_measured`.
- **loudness / true_peak**: `not_measured` unless media-core's status is `ok` and the number is
  present; ffmpeg decode errors in the filter pass also make them `not_measured`.
- **verdict**: `fail` if any check fails; `pass` only if every check passed; else `incomplete`.
"""
from __future__ import annotations

import concurrent.futures as cf
from typing import Any, Callable

from .common import CallContext, Cancelled, Settings, envelope, input_info
from .errors import ToolError
from .filters import (Timeline, _parse_report, _warnings, black_chain, black_segments, ffprobe_streams,
                      freeze_chain, freeze_segments, run_pass, silence_chain, silence_segments)
from .mediacore import MediaCoreError, run_media_core

INTEGRITY_TARGET = "scan status ok, timed frames, no decode errors, discontinuities, truncation or size change"


def _guard(fn: Callable[[], Any]) -> tuple[bool, Any]:
    try:
        return True, fn()
    except Cancelled:
        raise
    except MediaCoreError as e:
        return False, e.obj
    except ToolError as e:
        return False, e.to_obj("qc")


def _check(name: str, status: str, measured: Any, target: Any, unit: str | None, source: str,
           reason: str | None = None, details: Any = None) -> dict:
    c = {"check": name, "status": status, "measured": measured, "target": target, "unit": unit, "source": source}
    if reason:
        c["reason"] = reason
    if details is not None:
        c["details"] = details
    return c


def _segment_check(name: str, segs: list[dict] | None, limit: float, unclean: str | None, available: bool,
                   why_missing: str, source: str) -> dict:
    target = {"max_segment_s": limit}
    if not available or segs is None:
        return _check(name, "not_measured", None, target, "s", source, why_missing)
    lengths = [s["duration"] for s in segs if s.get("duration") is not None]
    longest = max(lengths) if lengths else 0.0
    details = {"count": len(segs), "total_s": sum(lengths), "longest_s": longest}
    if longest > limit:
        return _check(name, "fail", longest, target, "s", source, details=details)
    if unclean:
        return _check(name, "not_measured", longest, target, "s", source, unclean, details)
    return _check(name, "pass", longest, target, "s", source, details=details)


def _codes(env: dict) -> str:
    return ", ".join(w.get("code", "?") for w in env.get("warnings", [])) or "no warning codes"


def tool_qc(settings: Settings, sandbox, args: dict, ctx: CallContext) -> dict:
    vi = sandbox.open_input(args.get("path"))
    with vi:
        info = ffprobe_streams(settings, vi.path, ctx)
        inp = input_info(vi, ctx.cancel)
        result_env = _run_qc(settings, vi.path, info, inp, args, ctx)
        vi.verify()  # the same file, unmodified, from the first open to the end of every measurement
    return result_env


def _run_qc(settings: Settings, real: str, info: dict, inp: dict, args: dict, ctx: CallContext) -> dict:
    has_v, has_a = info["has_video"], info["has_audio"]

    vchain = None
    if has_v:
        vchain = ("showinfo=checksum=0,"
                  + black_chain({"min_duration": args["black_min_duration"], "picture_black_ratio": 0.98,
                                 "pixel_black_threshold": 0.10})
                  + "," + freeze_chain({"noise_db": args["frozen_noise_db"], "min_duration": args["frozen_min_duration"]}))
    achain = silence_chain({"noise_db": args["silence_noise_db"], "min_duration": args["silence_min_duration"]}) if has_a else None

    jobs: dict[str, Callable[[], Any]] = {}
    if has_v or has_a:
        jobs["filters"] = lambda: run_pass(settings, real, ctx, vchain, achain)
    if has_v:
        jobs["scan"] = lambda: run_media_core(settings, "scan", [real, "--no-hash"], ctx)[1]
    if has_a:
        jobs["loudness"] = lambda: run_media_core(settings, "loudness", [real, "--no-hash"], ctx)[1]
        jobs["true_peak"] = lambda: run_media_core(settings, "true-peak", [real, "--no-hash"], ctx)[1]

    out: dict[str, tuple[bool, Any]] = {}
    with cf.ThreadPoolExecutor(max_workers=max(1, len(jobs))) as ex:
        futs = {name: ex.submit(_guard, fn) for name, fn in jobs.items()}
        for name, fut in futs.items():
            out[name] = fut.result()

    warnings: list[dict] = []
    errors: dict[str, Any] = {}
    for name, (ok, val) in out.items():
        if not ok:
            errors[name] = val
            warnings.append({"code": "MEASUREMENT_FAILED", "message": f"{name}: {val.get('message')}", "count": 1})

    # ---- the filter pass
    segs_black = segs_frozen = segs_sil = None
    parse_report: dict | None = None
    filt_warn: list[dict] = []
    filt_ok = "filters" in out and out["filters"][0]
    sizes: list[str] = []
    decode_errors_in_pass = 0
    if filt_ok:
        log = out["filters"][1].log
        parse_report = _parse_report(log)
        filt_warn = _warnings(log, has_v, info)
        warnings.extend(filt_warn)
        sizes = list(log.sizes)
        decode_errors_in_pass = log.error_lines
        if has_v:
            tl = Timeline(log)
            segs_black = black_segments(tl, log)
            segs_frozen = freeze_segments(tl, log)
        if has_a:
            segs_sil = silence_segments(log, info)
    filt_unclean = audio_unclean = None
    if filt_ok and filt_warn:
        filt_unclean = "the filter pass was not clean: " + ", ".join(w["code"] for w in filt_warn)
        a_codes = [w["code"] for w in filt_warn if w["code"] in ("UNPARSED_LINES", "DECODE_ERRORS")]
        if a_codes:  # video-only problems (sizes, timestamps) do not affect the audio measurement
            audio_unclean = "the filter pass was not clean: " + ", ".join(a_codes)

    # ---- integrity
    checks: list[dict] = []
    scan_env = out["scan"][1] if ("scan" in out and out["scan"][0]) else None
    if not has_v:
        checks.append(_check("integrity", "not_measured", None, INTEGRITY_TARGET, None, "media_core scan",
                             "no video stream"))
    elif scan_env is None:
        checks.append(_check("integrity", "not_measured", None, INTEGRITY_TARGET, None, "media_core scan",
                             "scan failed", errors.get("scan")))
    else:
        sr = scan_env["result"]
        disc = sr.get("discontinuity_count", sr.get("discontinuities") or 0)
        n_disc = disc if isinstance(disc, int) else len(disc)
        kept = sr.get("kept_frames", sr.get("frames")) or 0
        problems = (sr.get("decode_errors") or 0) + n_disc + (1 if sr.get("truncated") else 0)
        details = {"frames": sr.get("frames"), "kept_frames": kept, "decode_errors": sr.get("decode_errors"),
                   "discontinuities": n_disc, "truncated": sr.get("truncated"), "vfr": sr.get("vfr"),
                   "scan_status": scan_env.get("status"), "scan_warnings": _codes(scan_env),
                   "frame_sizes": sizes}
        if kept == 0 or scan_env.get("status") == "empty":
            checks.append(_check("integrity", "not_measured", None, INTEGRITY_TARGET, "problems", "media_core scan",
                                 "no timed video frames (kept_frames 0)", details))
        elif scan_env.get("status") != "ok" or problems or len(sizes) > 1 or "filters" in errors:
            reason = []
            if scan_env.get("status") != "ok":
                reason.append(f"scan status {scan_env.get('status')} ({_codes(scan_env)})")
            if len(sizes) > 1:
                reason.append(f"frame size changes {sizes}")
            if "filters" in errors:
                reason.append("ffmpeg could not decode the whole input")
            checks.append(_check("integrity", "fail", max(problems, 1), INTEGRITY_TARGET, "problems",
                                 "media_core scan", "; ".join(reason) or None, details))
        else:
            checks.append(_check("integrity", "pass", 0, INTEGRITY_TARGET, "problems", "media_core scan",
                                 details=details))

    # ---- segments
    fail_reason = "the ffmpeg filter pass failed" if "filters" in errors else ""
    video_unclean = filt_unclean
    if has_v and not video_unclean and (scan_env is None or scan_env.get("status") != "ok"):
        video_unclean = "the scan was not ok, so segment times cannot be trusted"
    checks.append(_segment_check("black", segs_black, float(args["max_black_s"]), video_unclean, has_v,
                                 fail_reason or "no video stream", "ffmpeg blackdetect"))
    checks.append(_segment_check("frozen", segs_frozen, float(args["max_frozen_s"]), video_unclean, has_v,
                                 fail_reason or "no video stream", "ffmpeg freezedetect"))
    checks.append(_segment_check("silence", segs_sil, float(args["max_silence_s"]), audio_unclean, has_a,
                                 fail_reason or "no audio stream", "ffmpeg silencedetect"))

    # ---- loudness / true peak
    def audio_env(name: str, label: str, target: dict, unit: str, key: str) -> tuple[dict, dict | None]:
        if not has_a:
            return _check(name, "not_measured", None, target, unit, label, "no audio stream"), None
        if name in errors:
            return _check(name, "not_measured", None, target, unit, label, f"{label} failed", errors[name]), None
        env = out[name][1]
        r = env["result"]
        val = r.get(key)
        if env.get("status") != "ok":
            return _check(name, "not_measured", val, target, unit, label,
                          f"media-core status {env.get('status')} ({_codes(env)}); a partial measurement cannot pass"), r
        if "filters" in errors or decode_errors_in_pass:
            return _check(name, "not_measured", val, target, unit, label,
                          "ffmpeg reported decode errors in this input"), r
        if val is None:
            return _check(name, "not_measured", None, target, unit, label,
                          f"{key} is null ({_codes(env)})"), r
        return {"_value": val, "_target": target, "_unit": unit, "_label": label}, r

    target_l = {"integrated_lufs": float(args["target_lufs"]), "tolerance_lu": float(args["lufs_tolerance"])}
    c, lr = audio_env("loudness", "media_core loudness", target_l, "LUFS", "integrated_lufs")
    if "_value" in c:
        il = c["_value"]
        ok = abs(il - target_l["integrated_lufs"]) <= target_l["tolerance_lu"]
        c = _check("loudness", "pass" if ok else "fail", il, target_l, "LUFS", "media_core loudness")
    checks.append(c)
    loud_summary = {k: lr.get(k) for k in ("integrated_lufs", "momentary_max_lufs", "short_term_max_lufs",
                                           "lra_lu", "duration", "sample_rate", "channels")} if lr else None

    target_tp = {"max_true_peak_dbtp": float(args["max_true_peak_dbtp"])}
    c, tr = audio_env("true_peak", "media_core true-peak", target_tp, "dBTP", "true_peak_dbtp")
    if "_value" in c:
        tp = c["_value"]
        c = _check("true_peak", "pass" if tp <= target_tp["max_true_peak_dbtp"] else "fail", tp, target_tp,
                   "dBTP", "media_core true-peak")
    checks.append(c)
    tp_summary = {k: tr.get(k) for k in ("true_peak_dbtp", "sample_peak_dbfs")} if tr else None

    statuses = [c["status"] for c in checks]
    verdict = "fail" if "fail" in statuses else ("pass" if statuses and all(s == "pass" for s in statuses) else "incomplete")
    sub_status = {name: (val.get("status") if ok and isinstance(val, dict) else ("ok" if ok else "error"))
                  for name, (ok, val) in out.items()}
    partial = bool(errors) or bool(filt_warn) or any(s not in ("ok",) for s in sub_status.values())
    params = {k: args[k] for k in sorted(args) if k != "path"}
    result = {
        "verdict": verdict,
        "checks": checks,
        "has_video": has_v,
        "has_audio": has_a,
        "segments": {"black": segs_black, "frozen": segs_frozen, "silence": segs_sil},
        "loudness": loud_summary,
        "true_peak": tp_summary,
        "measurements": sub_status,
        "errors": errors,
        "filter_parse": parse_report,
        "filters": {"video": vchain, "audio": achain},
    }
    return envelope("qc", "partial" if partial else "ok", inp, params, warnings, result)
