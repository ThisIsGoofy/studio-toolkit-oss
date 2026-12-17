"""Offline dry run of the verify-camera-restoration skill: runs SKILL.md's command sequence literally.

Needs Lune (TIG_LUNE, else `lune` on PATH) and bash. Every bash line of SKILL.md runs from the
repository root with the placeholders filled (skills/tests/skillrun.py); the attended Studio
session (step 3) is played by the runtime kit's case code on the fake engine
(tests/emit_kit_sample.luau), so the run is `--source offline --label SIMULATED`. Generated
variants prove the check is not a rubber stamp: a sabotaged run (respawn never happens), a log
cut before `_done`, the offline session offered as studio/PLAYED, a forged 8-hex session without
the Runner's start line, and an EMULATOR label on device class ci must all be refused.
Outputs go to out/<run>/ and luau/camera-lease/out/<place>.rbxl (both git-ignored) and are
removed afterwards.

Exit 0 when every expectation held, 1 when one did not, 77 when Lune or bash is missing.
Usage: python skills/verify-camera-restoration/examples/dry_run.py [--keep DIR]
"""
from __future__ import annotations

import argparse
import json
import re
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
KIT = ROOT / "luau" / "camera-lease"


def expect(cond: bool, what: str, failures: list[str]) -> None:
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        failures.append(what)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--keep", help="copy out/<run> to this new directory before removing it")
    a = ap.parse_args()
    lune, bash = sr.sc.find_lune(), sr.find_bash()
    if not lune or not bash:
        print("SKIP: " + ("Lune not found (set TIG_LUNE)" if not lune else "bash not found (set TIG_BASH)"))
        return sr.SKIP
    run = "skills-dryrun-camera-" + uuid.uuid4().hex[:8]
    out = ROOT / "out" / run
    made_out = not (ROOT / "out").exists()
    kit_out = KIT / "out"
    made_kit_out = not kit_out.exists()
    place = kit_out / f"{run}.rbxl"
    failures: list[str] = []
    tmp = Path(tempfile.mkdtemp(prefix="skill-camera-"))
    try:
        env = sr.make_env(tmp)
        env["TIG_LUNE"] = lune

        def emit(extra: list[str]) -> str:
            r = subprocess.run([lune, "run", "tests/emit_kit_sample.luau", *extra], cwd=KIT, env=env,
                               capture_output=True, text=True, encoding="utf-8", errors="replace")
            return r.stdout

        def studio_session() -> None:  # step 3, played on the fake engine
            (out / "camera-output.txt").write_text(emit([]), encoding="utf-8")

        values = {"<run>": run, "<place-name>": run, "<studio|emulator|device|offline>": "offline",
                  "<PLAYED|EMULATOR|SIMULATED>": "SIMULATED", "<desktop|emulator|physical|ci>": "ci",
                  "<where>": "offline on the Lune fake engine (not Studio)", "<place/build>": "dry run"}
        steps = sr.run_skill(SKILL, values, ROOT, env, bash, before={"clease_parse.py": studio_session})
        sr.check_steps(steps, {"tig-evidence verify": {3}}, failures)
        expect(not failures, "every SKILL.md line ran with the expected exit code", failures)
        suite_file = out / "offline-suite.txt"
        suite = suite_file.read_text(encoding="utf-8", errors="replace") if suite_file.exists() else ""
        m = re.search(r"(\d+) passed, (\d+) failed", suite)
        expect(m is not None and m.group(2) == "0", f"offline suite: {m.group(0) if m else 'no summary line'}", failures)
        expect(place.is_file() and place.stat().st_size > 0, "kit place built where step 2 says", failures)

        def py(*args: str) -> subprocess.CompletedProcess:
            return subprocess.run([sys.executable, *args], cwd=ROOT, env=env, capture_output=True, text=True,
                                  encoding="utf-8")

        check = str(SKILL / "scripts" / "matrix_check.py")
        parser = str(KIT / "parser" / "clease_parse.py")
        clean = emit([])
        cut = "\n".join(ln for ln in clean.splitlines() if "CLEASE|_done|" not in ln and "CLEASE|destroyed|" not in ln) + "\n"
        forged = clean.replace("session=lune-offline", "session=1a2b3c4d")
        logs = {"sabotage": emit(["sabotage"]), "cut": cut, "forged": forged}
        for name, text in logs.items():
            (out / f"{name}-output.txt").write_text(text, encoding="utf-8")
            r = py(parser, f"out/{run}/{name}-output.txt", "--json", "--out", f"out/{run}/{name}-matrix.json")
            expect(r.returncode in (0, 3), f"parse {name}: exit {r.returncode}", failures)
        cases = [("sabotage", "offline", "SIMULATED", 7), ("cut", "offline", "SIMULATED", 3),
                 ("forged", "studio", "PLAYED", 7)]
        for name, src, label, want in cases:
            r = py(check, str(out / f"{name}-matrix.json"), "--log", str(out / f"{name}-output.txt"),
                   "--source", src, "--label", label)
            expect(r.returncode == want, f"matrix_check {name} ({src}/{label}): exit {r.returncode} (want {want})", failures)
        m_, lg = str(out / "camera-matrix.json"), str(out / "camera-output.txt")
        for src, label in (("studio", "PLAYED"), ("emulator", "EMULATOR"), ("offline", "PLAYED")):
            r = py(check, m_, "--log", lg, "--source", src, "--label", label)
            expect(r.returncode == 7, f"offline session refused as {src}/{label}: exit {r.returncode} (want 7)", failures)
        r = py(check, m_, "--log", str(out / "cut-output.txt"), "--source", "offline", "--label", "SIMULATED")
        expect(r.returncode == 2, f"--log that is not the parsed file refused: exit {r.returncode} (want 2)", failures)
        r = py("-m", "evidence_core", "new", "--no-git", "--root", ".", "--claim", "x", "--kind", "test-run",
               "--status", "verified", "--label", "EMULATOR", "--device-class", "ci",
               "--artifact", f"out/{run}/camera-matrix.json", "--out", f"out/{run}/bad.json")
        expect(r.returncode == 2, f"EMULATOR label with device class ci refused: exit {r.returncode} (want 2)", failures)
        rec_file = out / "camera-record.json"
        rec = rec_file.read_text(encoding="utf-8") if rec_file.exists() else ""
        expect('"SIMULATED"' in rec and '"ci"' in rec, "the record is labelled SIMULATED on ci", failures)
    finally:
        if a.keep and out.exists():
            shutil.copytree(out, a.keep)
            print("kept:", a.keep)
        shutil.rmtree(out, ignore_errors=True)
        place.unlink(missing_ok=True)
        if made_kit_out or (kit_out.is_dir() and not any(kit_out.iterdir())):
            shutil.rmtree(kit_out, ignore_errors=True)  # ours, or left empty by the place-builder tests
        if made_out:
            shutil.rmtree(ROOT / "out", ignore_errors=True)
        shutil.rmtree(tmp, ignore_errors=True)
    print("RESULT:", "PASSED" if not failures else f"FAILED ({len(failures)})")
    for f in failures:
        print("  -", f)
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
