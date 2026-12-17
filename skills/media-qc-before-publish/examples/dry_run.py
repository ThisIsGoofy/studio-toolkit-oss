"""Offline dry run of the media-qc-before-publish skill: runs SKILL.md's command sequence literally.

Needs ffmpeg and ffprobe (TIG_FFMPEG / TIG_FFPROBE, else PATH) and bash. Generates clips with
ffmpeg's lavfi sources: a white "hit" box flashing once a second with a short 880 Hz beep sound
effect 20 ms after each flash (ground truth: A/V offset +20 ms), a copy with the gain corrected
to the loudness target, and a video-only clip. Every bash line of SKILL.md runs from the
repository root on the corrected clip (skills/tests/skillrun.py), writing to out/<run>/
(git-ignored, removed afterwards).

Absolute loudness check (not self-calibrated): the meter must read the 997 Hz reference at the
value derived by hand below, and an independently generated stereo reference at its own
derived value. A meter shifted by +10 LU fails this dry run (skills/tests/test_review_fixes.py
mutates a copy of media-core to prove it).

Then qc_media_core.py must: fail loudness on the quiet clip, find the planted +20 ms offset,
fail a 10 ms A/V limit, report loudness as not_measured without audio, and never mark
black/frozen/silence or taste as passed.

Exit 0 when every expectation held, 1 when one did not, 77 when ffmpeg or bash is missing.
Usage: python skills/media-qc-before-publish/examples/dry_run.py [--keep DIR]
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
sys.path.insert(0, str(SKILL.parent / "tests"))
import skillrun as sr  # noqa: E402

ROOT = sr.sc.ROOT
QC = SKILL / "scripts" / "qc_media_core.py"
REGION = "0.0,0.0,0.4,0.7"  # where the hit box flashes (x 20..100 of 320, y 20..100 of 180)

# BS.1770-4 by hand: L = -0.691 + 10*log10(sum over channels of the K-weighted mean square).
# A sine of peak A has mean square A^2/2; the K-weighting filter's gain at 997 Hz is about
# +0.69 dB (10*log10 of 1.172), which cancels the -0.691. So one channel reads
# 10*log10(A^2/2) = 20*log10(A) - 3.01, and two identical channels add 10*log10(2) = +3.01:
#   mono,   A = 0.1  -> -20.00 - 3.01        = -23.01 LUFS
#   stereo, A = 0.05 -> -26.02 - 3.01 + 3.01 = -26.02 LUFS
REF_MONO_LUFS = -23.01
REF_STEREO_LUFS = -26.02
REF_TOL = 0.1


def expect(cond: bool, what: str, failures: list[str]) -> None:
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        failures.append(what)


def make_clip(ffmpeg: str, out: Path, gain_db: float = 0.0, audio: bool = True) -> None:
    video = ("color=c=0x203048:s=320x180:r=30:d=4,"
             "drawbox=x=20:y=20:w=80:h=80:color=white:t=fill:enable='gte(t\\,1)*lt(mod(t\\,1)\\,0.1)'")
    beep = ("aevalsrc='0.3*sin(2*PI*880*t)*between(mod(t\\,1)\\,0.02\\,0.12)*gte(t\\,1)'"
            f":s=48000:d=4,volume={gain_db}dB")
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", video]
    if audio:
        cmd += ["-f", "lavfi", "-i", beep, "-c:a", "aac", "-b:a", "192k"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-shortest", str(out)]
    subprocess.run(cmd, check=True, capture_output=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--keep", help="copy out/<run> to this new directory before removing it")
    a = ap.parse_args()
    ffmpeg = os.environ.get("TIG_FFMPEG") or shutil.which("ffmpeg")
    ffprobe = os.environ.get("TIG_FFPROBE") or shutil.which("ffprobe")
    bash = sr.find_bash()
    if not ffmpeg or not ffprobe or not Path(ffmpeg).is_file() or not Path(ffprobe).is_file() or not bash:
        print("SKIP: ffmpeg/ffprobe (TIG_FFMPEG, TIG_FFPROBE) or bash (TIG_BASH) not found")
        return sr.SKIP
    run = "skills-dryrun-media-" + uuid.uuid4().hex[:8]
    out = ROOT / "out" / run
    made_out = not (ROOT / "out").exists()
    failures: list[str] = []
    never_pass = ("black_segments", "frozen_segments", "silence_segments", "taste")
    tmp = Path(tempfile.mkdtemp(prefix="skill-mediaqc-"))
    try:
        env = sr.make_env(tmp)
        env["TIG_FFMPEG"], env["TIG_FFPROBE"] = ffmpeg, ffprobe

        def py(*args: str) -> subprocess.CompletedProcess:
            return subprocess.run([sys.executable, *args], cwd=out, env=env, capture_output=True, text=True,
                                  encoding="utf-8")

        def qc(clip: str, dest: str, *extra: str) -> tuple[int, dict]:
            r = py(str(QC), clip, "--out", dest, *extra, "--json")
            try:
                return r.returncode, json.loads(r.stdout)
            except ValueError:
                print(r.stderr[-500:])
                return r.returncode, {}

        def by_name(res: dict) -> dict:
            return {c["name"]: c for c in res.get("checks", [])}

        state: dict = {}

        def make_clips() -> None:  # the clip to publish: generated, gain-corrected from a measurement
            make_clip(ffmpeg, out / "quiet.mp4")
            r = py("-m", "media_core", "loudness", "quiet.mp4", "--json")
            state["quiet_lufs"] = json.loads(r.stdout)["result"]["integrated_lufs"]
            make_clip(ffmpeg, out / "clip.mp4", gain_db=-14.0 - state["quiet_lufs"])

        def qc_value(name: str):
            def get():
                c = by_name(json.loads((out / "qc" / "qc.json").read_text(encoding="utf-8")))
                return f"{c[name]['measured']:.2f}"
            return get

        def qc_field(key: str):
            def get():
                v = json.loads((out / "qc" / "qc.json").read_text(encoding="utf-8"))[key]
                return ", ".join(v) if isinstance(v, list) else str(v)
            return get

        values = {"<run>": run, "<clip.mp4>": f"out/{run}/clip.mp4", "<x0,y0,x1,y1>": REGION,
                  "<clip>": "clip.mp4 (dry run)", "<verdict>": qc_field("verdict"), "<lufs>": qc_value("loudness_integrated"),
                  "<dbtp>": qc_value("true_peak"), "<list>": qc_field("not_measured"), "<desktop|ci>": "ci"}
        steps = sr.run_skill(SKILL, values, ROOT, env, bash, before={"qc_media_core.py": make_clips})
        sr.check_steps(steps, {"qc_media_core.py": {3}}, failures)
        expect(not failures, "every SKILL.md line ran with the expected exit code", failures)

        res = json.loads((out / "qc" / "qc.json").read_text(encoding="utf-8")) if (out / "qc" / "qc.json").exists() else {}
        c = by_name(res)
        ref = c.get("meter_reference", {}).get("measured")
        expect(isinstance(ref, float) and abs(ref - REF_MONO_LUFS) <= REF_TOL,
               f"absolute reference: 997 Hz sine, peak 0.1 reads {ref} LUFS (BS.1770 by hand: {REF_MONO_LUFS})", failures)
        subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        "aevalsrc=0.05*sin(2*PI*997*t)|0.05*sin(2*PI*997*t):s=48000:d=6", "-c:a", "pcm_s24le",
                        str(out / "ref-stereo.wav")], check=True, capture_output=True)
        r = py("-m", "media_core", "loudness", "ref-stereo.wav", "--json")
        st = json.loads(r.stdout)["result"]["integrated_lufs"] if r.stdout.strip() else None
        expect(isinstance(st, float) and abs(st - REF_STEREO_LUFS) <= REF_TOL,
               f"absolute reference: stereo 997 Hz, peak 0.05 reads {st} LUFS (by hand: {REF_STEREO_LUFS})", failures)
        expect(c.get("loudness_integrated", {}).get("verdict") == "pass" and c.get("true_peak", {}).get("verdict") == "pass"
               and c.get("av_offset_worst_ms", {}).get("verdict") == "pass",
               f"gain-corrected clip: loudness {c.get('loudness_integrated', {}).get('measured')} LUFS, true peak, A/V pass", failures)
        expect(res.get("verdict") == "incomplete", "no failure but black/frozen/silence unmeasured: 'incomplete'", failures)
        expect(all(c.get(n, {}).get("verdict") == "not_measured" for n in never_pass),
               "black/frozen/silence and taste are not_measured, never pass", failures)
        av = json.loads((out / "av-offset.json").read_text(encoding="utf-8"))["result"] if (out / "av-offset.json").exists() else {}
        offs = [p.get("offset") for p in av.get("pairs") or []]
        expect(bool(offs) and all(abs(o * 1000 - 20.0) <= 1.0 for o in offs),
               f"step 2 by hand: planted +20 ms offset at every hit ({len(offs)} pairs)", failures)

        code, res = qc("quiet.mp4", "qc-quiet", "--av-region", REGION)
        c = by_name(res)
        expect(code == 7 and c.get("loudness_integrated", {}).get("verdict") == "fail",
               f"quiet clip: loudness {c.get('loudness_integrated', {}).get('measured')} LUFS fails -14 +-1 (exit {code})", failures)
        code, res = qc("clip.mp4", "qc-strict-av", "--av-region", REGION, "--av-max-ms", "10")
        expect(code == 7 and by_name(res).get("av_offset_worst_ms", {}).get("verdict") == "fail",
               f"a 10 ms A/V limit fails the +20 ms clip (exit {code})", failures)
        make_clip(ffmpeg, out / "silent-video.mp4", audio=False)
        code, res = qc("silent-video.mp4", "qc-noaudio")
        c = by_name(res)
        expect(c.get("loudness_integrated", {}).get("verdict") == "not_measured" and code == 3,
               f"no audio stream: loudness not_measured, exit {code} (want 3)", failures)
        code, _ = qc("quiet.mp4", "qc-quiet")
        expect(code == 2, f"existing results are never overwritten (exit {code})", failures)
        (out / "broken.mp4").write_bytes(b"\x00not a video" * 50)
        code, _ = qc("broken.mp4", "qc-broken")
        expect(code == 2, f"a damaged file is an input error (exit {code})", failures)
    finally:
        if a.keep and out.exists():
            shutil.copytree(out, a.keep)
            print("kept:", a.keep)
        shutil.rmtree(out, ignore_errors=True)
        if made_out:
            shutil.rmtree(ROOT / "out", ignore_errors=True)
        shutil.rmtree(tmp, ignore_errors=True)
    print("RESULT:", "PASSED" if not failures else f"FAILED ({len(failures)})")
    for f in failures:
        print("  -", f)
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
