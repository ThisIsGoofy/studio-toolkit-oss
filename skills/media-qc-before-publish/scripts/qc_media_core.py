"""Technical QC of a trailer or clip with media-core directly (python -m media_core).

Runs probe, scan, loudness, true-peak, first-sound and (with --av-region) motion-events +
av-offset, saves each raw `tig.media-result/v0` JSON under --out, and writes qc.json: one check
per line, each `pass`, `fail` or `not_measured`, always with the measured number and the target.

Before the clip's loudness is trusted, the same meter measures a generated reference whose
loudness is known from BS.1770 by hand (a 997 Hz sine of peak 0.1 = -23.01 LUFS; derivation at
REF_LUFS); a meter off by more than 0.1 LU fails `meter_reference`.

Black, frozen and silence segments have no media-core detector: they are `not_measured` here
(the video-mcp `qc` tool measures them, when video-mcp is installed). Taste is never measured.

Exit codes: 0 every check measured and passed (taste excepted); 3 no failure, but something was
not measured or a measurement was partial; 7 at least one check failed; 2 bad input or
arguments; 4 ffmpeg/ffprobe missing.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

NOT_HERE = "no media-core detector; measured by the video-mcp qc tool when video-mcp is installed"


def media_core_env() -> dict:
    """The caller's PYTHONPATH first (so a media_core it chose wins), then this repository's."""
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    here = Path(__file__).resolve()
    for p in here.parents:
        src = p / "python" / "media-core" / "src"
        if (src / "media_core" / "__init__.py").is_file():
            env["PYTHONPATH"] = os.pathsep.join(([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []) + [str(src)])
            break
    return env  # otherwise an installed media_core (pip install -e python/media-core) is used


# Meter reference (ITU-R BS.1770-4): loudness = -0.691 + 10*log10(sum of channel mean squares after
# K-weighting). A mono sine of peak amplitude A has mean square A^2/2, and the K-weighting gain at
# 997 Hz is about +0.69 dB, which cancels the -0.691 offset; so it reads 20*log10(A) - 3.01 LUFS.
# A = 0.1 gives -23.01 LUFS. A meter that reads it outside +-0.1 LU cannot be trusted for QC.
REF_AMPLITUDE = 0.1
REF_LUFS = 20 * math.log10(REF_AMPLITUDE) - 3.0103
REF_TOLERANCE = 0.1


def meter_reference(out: Path) -> dict:
    ffmpeg = os.environ.get("TIG_FFMPEG") or shutil.which("ffmpeg")
    target = f"{REF_LUFS:.2f} LUFS +-{REF_TOLERANCE} (997 Hz sine, peak {REF_AMPLITUDE}, BS.1770)"
    if not ffmpeg:
        return check("meter_reference", "not_measured", None, target, None, "ffmpeg not found")
    ref = out / "ref-997hz.wav"
    r = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        f"aevalsrc={REF_AMPLITUDE}*sin(2*PI*997*t):s=48000:d=6", "-c:a", "pcm_s24le", str(ref)],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return check("meter_reference", "not_measured", None, target, None, "could not generate the reference")
    _, doc = mc(out, "ref-loudness", "loudness", str(ref))
    lufs = num(((doc or {}).get("result") or {}).get("integrated_lufs"))
    verdict = "not_measured" if lufs is None else ("pass" if abs(lufs - REF_LUFS) <= REF_TOLERANCE else "fail")
    return check("meter_reference", verdict, lufs, target, "ref-loudness.json",
                 "" if verdict != "fail" else "the loudness meter is off: no loudness verdict can be trusted")


def mc(out: Path, name: str, *args: str) -> tuple[int, dict | None]:
    r = subprocess.run([sys.executable, "-m", "media_core", *args, "--json"], capture_output=True,
                       text=True, encoding="utf-8", env=media_core_env())
    (out / f"{name}.json").write_text(r.stdout, encoding="utf-8")
    try:
        doc = json.loads(r.stdout)
    except ValueError:
        doc = None
    return r.returncode, doc


def num(v: object) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def check(name: str, verdict: str, measured: object, target: str, source: str | None, note: str = "") -> dict:
    return {"name": name, "verdict": verdict, "measured": measured, "target": target, "source": source,
            "note": note}


def run_qc(a: argparse.Namespace, out: Path) -> tuple[int, dict]:
    clip = a.clip
    checks: list[dict] = []
    partial = False
    code, probe = mc(out, "probe", "probe", clip)
    if code == 4:
        return 4, {"error": "ffmpeg/ffprobe missing (set TIG_FFMPEG / TIG_FFPROBE)"}
    if code != 0 or not probe:
        return 2, {"error": f"probe failed with exit {code}", "detail": (probe or {}).get("message")}
    pr = probe.get("result") or {}
    has_video = pr.get("has_video") is True
    has_audio = pr.get("has_audio") is True

    if has_video:
        code, scan = mc(out, "scan", "scan", clip)
        r = (scan or {}).get("result") or (((scan or {}).get("details") or {}).get("partial_result")) or {}
        bad = {k: r.get(k) for k in ("discontinuity_count", "decode_errors", "container_errors", "truncated") if r.get(k)}
        partial |= code in (3, 6)
        verdict = "pass" if code == 0 and not bad else ("fail" if r else "not_measured")
        checks.append(check("integrity", verdict, bad or {"frames": r.get("frames")}, "no discontinuities, decode errors or truncation", "scan.json"))
    else:
        checks.append(check("integrity", "not_measured", None, "video stream present", "probe.json", "no video stream"))

    if has_audio:
        checks.append(meter_reference(out))
        code, loud = mc(out, "loudness", "loudness", clip)
        lufs = num(((loud or {}).get("result") or {}).get("integrated_lufs"))
        partial |= code in (3, 6)
        lo, hi = a.target_lufs - a.lufs_tolerance, a.target_lufs + a.lufs_tolerance
        verdict = "not_measured" if lufs is None else ("pass" if lo <= lufs <= hi else "fail")
        checks.append(check("loudness_integrated", verdict, lufs, f"{a.target_lufs} LUFS +-{a.lufs_tolerance}", "loudness.json",
                            "" if lufs is not None else "integrated loudness not computed (silent or too short)"))
        code, tp = mc(out, "true-peak", "true-peak", clip)
        peak = num(((tp or {}).get("result") or {}).get("true_peak_dbtp"))
        partial |= code in (3, 6)
        verdict = "not_measured" if peak is None else ("pass" if peak <= a.max_true_peak else "fail")
        checks.append(check("true_peak", verdict, peak, f"<= {a.max_true_peak} dBTP", "true-peak.json"))
        code, fs = mc(out, "first-sound", "first-sound", clip)
        lead = num(((fs or {}).get("result") or {}).get("leading_silence"))
        if a.max_leading_silence is not None:
            verdict = "not_measured" if lead is None else ("pass" if lead <= a.max_leading_silence else "fail")
            checks.append(check("leading_silence", verdict, lead, f"<= {a.max_leading_silence} s", "first-sound.json"))
    else:
        for n, t in (("loudness_integrated", f"{a.target_lufs} LUFS +-{a.lufs_tolerance}"),
                     ("true_peak", f"<= {a.max_true_peak} dBTP")):
            checks.append(check(n, "not_measured", None, t, "probe.json", "no audio stream: never a pass"))

    if a.av_region and has_video and has_audio:
        code, me = mc(out, "motion-events", "motion-events", clip, "--region", a.av_region)
        if code in (0, 3) and me:
            code, av = mc(out, "av-offset", "av-offset", clip, "--visual-events", str(out / "motion-events.json"))
            r = (av or {}).get("result") or {}
            offs = [num(p.get("offset")) for p in r.get("pairs") or []]
            offs = [o for o in offs if o is not None]
            worst = max(offs, key=abs) if offs else None
            missing = r.get("missing") or 0
            if worst is None:
                verdict, note = "not_measured", "no audio onset found near any visual event"
            else:
                verdict = "pass" if abs(worst) * 1000 <= a.av_max_ms and not missing else "fail"
                note = f"{len(offs)} pairs, {missing} visual events without an onset; positive = audio late"
            checks.append(check("av_offset_worst_ms", verdict, None if worst is None else worst * 1000,
                                f"|offset| <= {a.av_max_ms} ms", "av-offset.json", note))
        else:
            checks.append(check("av_offset_worst_ms", "not_measured", None, f"|offset| <= {a.av_max_ms} ms",
                                "motion-events.json", f"motion-events exit {code}"))
    else:
        checks.append(check("av_offset_worst_ms", "not_measured", None, f"|offset| <= {a.av_max_ms} ms", None,
                            "needs --av-region (where a visual hit happens) and both streams"))

    for n in ("black_segments", "frozen_segments", "silence_segments"):
        checks.append(check(n, "not_measured", None, "none longer than the agreed limit", None, NOT_HERE))
    checks.append(check("taste", "not_measured", None, "a human watches it", None,
                        "taste is never measured by a tool; a person decides"))

    failed = [c["name"] for c in checks if c["verdict"] == "fail"]
    unmeasured = [c["name"] for c in checks if c["verdict"] == "not_measured" and c["name"] != "taste"]
    if failed:
        code = 7
    elif unmeasured or partial:
        code = 3
    else:
        code = 0
    return code, {"schema": "skills.media-qc/v0", "tool": "qc_media_core", "input": {"path": clip},
                  "verdict": "fail" if failed else ("incomplete" if code == 3 else "pass"),
                  "failed": failed, "not_measured": unmeasured, "partial": partial, "checks": checks}


def _network_arg(ns):
    """Network audit (docs/security/network-audit.md): a `\\\\host\\share`, `//host/share`, `\\\\?\\UNC` path or
    a mapped network drive is refused before any filesystem call; on Windows touching it makes the OS
    contact the host (SMB, then WebDAV) and can send the user's credentials hash. Pure string work."""
    if sys.platform != "win32":
        return None
    import ctypes
    for k, v in sorted(vars(ns).items()):
        for x in (v if isinstance(v, (list, tuple)) else [v]):
            s = x.replace("/", "\\") if isinstance(x, str) else ""
            if s.startswith("\\\\") or s.upper().startswith("\\??\\") or (
                    len(s) >= 2 and s[1] == ":" and s[0].isalpha()
                    and ctypes.windll.kernel32.GetDriveTypeW(s[0] + ":\\") == 4):  # DRIVE_REMOTE
                return k, x
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Technical QC of a clip with media-core (no taste checks).")
    ap.add_argument("clip", help="the trailer or clip (mp4, mov, mkv, wav ...)")
    ap.add_argument("--out", required=True, help="new or empty folder for the raw results and qc.json")
    ap.add_argument("--target-lufs", type=float, default=-14.0, help="integrated loudness target (default -14)")
    ap.add_argument("--lufs-tolerance", type=float, default=1.0, help="+- LU around the target (default 1)")
    ap.add_argument("--max-true-peak", type=float, default=-1.0, help="dBTP ceiling (default -1)")
    ap.add_argument("--max-leading-silence", type=float, help="seconds of silence allowed before the first sound")
    ap.add_argument("--av-region", help="x0,y0,x1,y1 fractions where a visual hit happens (enables the A/V check)")
    ap.add_argument("--av-max-ms", type=float, default=45.0, help="largest allowed |A/V offset| in ms (default 45)")
    ap.add_argument("--json", action="store_true", help="print qc.json to stdout as well")
    a = ap.parse_args(argv)
    bad = _network_arg(a)
    if bad:
        print(f"error: {bad[0]}: network paths are not accepted (offline tool; copy the file to a local folder): {bad[1]}", file=sys.stderr)
        return 2
    for v in (a.target_lufs, a.lufs_tolerance, a.max_true_peak, a.av_max_ms):
        if not math.isfinite(v):
            print("error: thresholds must be finite numbers", file=sys.stderr)
            return 2
    out = Path(a.out)
    if out.exists() and any(out.iterdir()):
        print(f"error: --out {a.out} is not empty; results are never overwritten", file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    code, res = run_qc(a, out)
    (out / "qc.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    if a.json:
        print(json.dumps(res))
    elif "checks" in res:
        print(f"qc: {res['verdict']}  (taste: not measured, a person decides)")
        for c in res["checks"]:
            m = c["measured"]
            m = f"{m:.2f}" if isinstance(m, float) else m
            print(f"  {c['name']:<20} {c['verdict']:<13} measured {m}  target {c['target']}"
                  + (f"  ({c['note']})" if c["note"] else ""))
    else:
        print("error: " + res.get("error", "unknown"), file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
