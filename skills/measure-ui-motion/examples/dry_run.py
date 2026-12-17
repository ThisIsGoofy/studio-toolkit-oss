"""Offline dry run of the measure-ui-motion skill: runs SKILL.md's command sequence literally.

Fixtures (generated, marked offline): a one-motion spec, the Output text of a SIMULATED recording
as TTRACE chunk lines (the dump says `tool: skills-dry-run`, `meta.offline: true`), and a short
capture video (ffmpeg lavfi). Every bash line of SKILL.md then runs from the repository root with
the placeholders filled (skills/tests/skillrun.py), writing only to out/<run>/ (git-ignored),
which is removed afterwards. Extra checks: the receipt's stdout hash equals the conform file; a
slow recording FAILs (exit 7); the offline recording is refused as PLAYED; tampering is caught.

Exit 0 when every expectation held, 1 when one did not, 77 when bash or ffmpeg is missing.
Usage: python skills/measure-ui-motion/examples/dry_run.py [--keep DIR]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import uuid
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
sys.path.insert(0, str(SKILL.parent / "tests"))
import skillrun as sr  # noqa: E402

ROOT = sr.sc.ROOT

SPEC = {
    "schema": "tig.motion-spec/v0",
    "name": "dry-run-ui",
    "tokens": {"duration.toast": 0.2, "ease.out": {"style": "Quad", "direction": "Out"}},
    "motions": {
        "toast.in": {
            "steps": [{"property": "BackgroundTransparency", "from": 1, "to": 0,
                       "duration": "duration.toast", "ease": "ease.out", "delay": 0}],
            "tolerance": {"start_ms": 20, "end_ms": 20, "value_unit": 0.02},
        }
    },
}


def quad_out(a: float) -> float:
    a = min(max(a, 0.0), 1.0)
    return 1.0 - (1.0 - a) * (1.0 - a)


def make_dump(duration: float, fps: float = 60.0, run_id: str = "dry1") -> dict:
    """A change-only TweenTrace dump: F rows every frame, C rows on change, one M marker."""
    rows: list[list] = []
    t0, play = 10.0, 10.05
    value, recorded = 1.0, None
    frame, t, marked = 0, t0, False
    while t <= play + duration + 0.4:
        if not marked and t >= play:
            rows.append(["M", frame, play, "motion:toast.in"])
            marked = True
        frame += 1
        rows.append(["F", frame, t, 1.0 / fps, 0.0001])
        if marked:
            value = 1.0 - quad_out((t - play) / duration)
        if recorded is None or value != recorded:
            rows.append(["C", frame, t, 1, 1, value])
            recorded = value
        t += 1.0 / fps
    return {
        "schema": "tig.tweentrace-dump/v0", "tool": "skills-dry-run", "run": run_id,
        "meta": {"device_class": "desktop-studio", "is_studio": True, "scenario": "dry-run", "offline": True},
        "clock": "os.clock", "started_t": t0, "stopped_t": t,
        "overflow": False, "overflow_t": None, "overflow_frame": None, "marks_rejected": 0,
        "tracks": [{"id": 1, "name": "Toast", "props": ["BackgroundTransparency"], "kinds": ["number"]}],
        "rows": rows, "stats": {"rows": len(rows), "max_rows": None},
    }


def ttrace_lines(dump: dict) -> str:
    """Output text as the recorder's transport writes it (README, "Transport")."""
    text = json.dumps(dump, ensure_ascii=True, separators=(",", ":"))
    text = text.replace(" ", "\\u0020").replace("|", "\\u007c")
    raw, run = text.encode("utf-8"), dump["run"]
    room = 900 - len(f"TTRACE|{run}|99999/99999||")
    parts = [text[i:i + room] for i in range(0, len(text), room)]
    total = len(parts) + 1
    lines = [f"12:00:00.000  TTRACE|{run}|{i}/{total}|{p}|" for i, p in enumerate(parts, 1)]
    lines.append(f"12:00:00.000  TTRACE|{run}|{total}/{total}|END:crc32={zlib.crc32(raw) & 0xFFFFFFFF:08x}"
                 f":bytes={len(raw)}:chunks={total - 1}|")
    return "\n".join(lines) + "\n"


def expect(cond: bool, what: str, failures: list[str]) -> None:
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        failures.append(what)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--keep", help="copy out/<run> to this new directory before removing it")
    a = ap.parse_args()
    bash = sr.find_bash()
    ffmpeg = os.environ.get("TIG_FFMPEG") or shutil.which("ffmpeg")
    if not bash:
        print("SKIP: bash not found (set TIG_BASH; Git Bash on Windows)")
        return sr.SKIP
    if not ffmpeg or not Path(ffmpeg).is_file():
        print("SKIP: ffmpeg not found (set TIG_FFMPEG and TIG_FFPROBE): step 5 needs a capture video")
        return sr.SKIP
    run = "skills-dryrun-motion-" + uuid.uuid4().hex[:8]
    out = ROOT / "out" / run
    made_out = not (ROOT / "out").exists()
    failures: list[str] = []
    tmp = Path(__import__("tempfile").mkdtemp(prefix="skill-motion-"))
    try:
        def write_recording() -> None:  # the operator's step 2: spec in place, Output text saved
            (out / "ui.motion.json").write_text(json.dumps(SPEC, indent=1), encoding="utf-8")
            (out / "toast.in-output.txt").write_text(ttrace_lines(make_dump(0.2)), encoding="utf-8")

        def write_capture() -> None:  # a screen capture of the motion (step 5)
            subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                            "color=c=0x203048:s=320x180:r=30:d=2,drawbox=x=20:y=20:w=80:h=80:color=white:t=fill:enable='gte(t\\,1)'",
                            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out / "capture.mp4")], check=True, capture_output=True)

        conform = out / "toast.in-conform.json"

        def from_conform(key: str):
            def get():
                s = json.loads(conform.read_text(encoding="utf-8"))["result"]
                return s["verdict"] if key == "verdict" else repr(s["steps"][0]["end_error"] * 1000.0)
            return get

        values = {
            "<run>": run, "<spec.motion.json>": f"out/{run}/ui.motion.json", "<motion>": "toast.in",
            "<studio|emulator|device|offline>": "offline", "<PLAYED|EMULATOR|SIMULATED>": "SIMULATED",
            "<capture.mp4>": f"out/{run}/capture.mp4", "<x0,y0,x1,y1>": "0.0,0.0,0.4,0.7",
            "<PASS|FAIL>": from_conform("verdict"), "<spec>": "ui.motion.json", "<device class>": "desktop-studio (SIMULATED)",
            "<verified|experimental>": "verified", "<desktop|emulator|physical|ci>": "ci",
            "<n>": from_conform("end_ms"), "<tol>": "20",
        }
        env = sr.make_env(tmp)
        steps = sr.run_skill(SKILL, values, ROOT, env, bash,
                              before={"tig-motion validate": write_recording, "motion-events": write_capture})
        sr.check_steps(steps, {"tig-evidence verify": {3}}, failures)
        expect(not failures, "every SKILL.md line ran with the expected exit code", failures)
        expect(any(not s.ran and "pip install" in s.line for s in steps), "the install line was reported, not run", failures)

        rec = json.loads((out / "toast.in-receipt.json").read_text(encoding="utf-8"))
        rec = rec.get("receipt", rec)
        expect(rec.get("stdout_sha256") == hashlib.sha256(conform.read_bytes()).hexdigest(),
               "receipt stdout_sha256 equals the conform artifact", failures)
        expect(json.loads(conform.read_text(encoding="utf-8"))["result"]["verdict"] == "PASS",
               "spec-exact recording: PASS", failures)

        def py(*args: str) -> subprocess.CompletedProcess:
            return subprocess.run([sys.executable, *args], cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8")

        summ = str(SKILL / "scripts" / "motion_summary.py")
        r = py(summ, str(conform), "--dump", str(out / "toast.in-output.txt"), "--source", "studio", "--label", "PLAYED")
        expect(r.returncode == 7, f"offline recording refused as studio/PLAYED (exit {r.returncode})", failures)
        (out / "slow-output.txt").write_text(ttrace_lines(make_dump(0.35, run_id="dry2")), encoding="utf-8")
        r = py("-m", "motion_specs", "conform", str(out / "ui.motion.json"), "--motion", "toast.in",
               "--dump", str(out / "slow-output.txt"), "--json", "--fail-on-fail")
        res = json.loads(r.stdout)["result"] if r.stdout.strip() else {}
        end = (res.get("steps") or [{}])[0].get("end_error")
        expect(r.returncode == 7 and res.get("verdict") == "FAIL" and end is not None and end > 0.02,
               f"0.35 s instead of 0.2 s: FAIL, end error {end} s, exit {r.returncode}", failures)
        conform.write_bytes(conform.read_bytes() + b" ")
        r = py("-m", "evidence_core", "verify", f"out/{run}/toast.in-record.json", "--root", ".")
        expect(r.returncode == 7, f"verify after one byte changed: exit {r.returncode} (want 7)", failures)
    finally:
        if a.keep and out.exists():
            shutil.copytree(out, a.keep)
            print("kept:", a.keep)
        shutil.rmtree(out, ignore_errors=True)
        shutil.rmtree(tmp, ignore_errors=True)
        if made_out:
            shutil.rmtree(ROOT / "out", ignore_errors=True)
    print("RESULT:", "PASSED" if not failures else f"FAILED ({len(failures)})")
    for f in failures:
        print("  -", f)
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
