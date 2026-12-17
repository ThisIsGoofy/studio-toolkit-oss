"""Offline dry run of the inspect-place-before-merge skill: runs SKILL.md's command sequence literally.

Needs Lune (TIG_LUNE, else `lune` on PATH) and bash. make_places.luau writes a base and a head
place with known differences (and an empty place); every bash line of SKILL.md then runs from
the repository root with the placeholders filled (skills/tests/skillrun.py), so the real Roblox
Inspector reads both files and place_diff.py must flag exactly the planted changes. Extra checks:
an identical pair is clean, a missing result is incomplete, an empty base with a filled head is
NEW_EXTENT, and malformed or unknown --max-growth names are refused. Outputs go to out/<run>/
(git-ignored) and are removed afterwards.

Exit 0 when every expectation held, 1 when one did not, 77 when Lune or bash is missing.
Usage: python skills/inspect-place-before-merge/examples/dry_run.py [--keep DIR]
"""
from __future__ import annotations

import argparse
import json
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
INSPECT = ROOT / "lune" / "roblox-inspector" / "inspect.luau"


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
    run = "skills-dryrun-place-" + uuid.uuid4().hex[:8]
    out = ROOT / "out" / run
    made_out = not (ROOT / "out").exists()
    failures: list[str] = []
    tmp = Path(tempfile.mkdtemp(prefix="skill-place-"))
    try:
        env = sr.make_env(tmp)
        env["TIG_LUNE"] = lune

        def place_files() -> None:  # step 1's manual part: both files into the run folder
            r = subprocess.run([lune, "run", str(HERE / "make_places.luau"), str(out)], capture_output=True,
                               text=True, encoding="utf-8", errors="replace")
            if r.returncode != 0:
                raise OSError(f"make_places.luau exit {r.returncode}: {r.stderr[:200]}")

        def allow_list() -> None:
            (out / "allow.txt").write_text("# the new road sign\n9990001\n", encoding="utf-8")

        values = {"<run>": run, "<allow.txt>": f"out/{run}/allow.txt", "<Model>": "NewRoad", "<ci|desktop>": "ci",
                  "<head>": "head.rbxl", "<base>": "base.rbxl", "<verdict>": "FLAGGED (NEW_HEAVY_FLAG)",
                  "<ids>": "9990001 (allowed)", "<+n>": "+41"}
        steps = sr.run_skill(SKILL, values, ROOT, env, bash,
                             before={"inspect.luau\" stats out/<run>/base": place_files, "place_diff.py": allow_list})
        sr.check_steps(steps, {"place_diff.py": {7}}, failures)
        expect(not failures, "every SKILL.md line ran with the expected exit code", failures)
        pd = out / "place-diff.json"
        res = json.loads(pd.read_text(encoding="utf-8")) if pd.exists() else {}
        got = sorted({f["code"] for f in res.get("flags", [])})
        expect(got == ["BOUNDS_GROWTH", "COUNT_GROWTH", "NEW_HEAVY_FLAG"],
               f"with the allow list: the sign is allowed; far road, loose crate and heavy flag remain: {got}", failures)

        def diff(*args: str) -> tuple[int, dict]:
            r = subprocess.run([sys.executable, str(SKILL / "scripts" / "place_diff.py"), *args, "--json"],
                               cwd=out, capture_output=True, text=True, encoding="utf-8")
            try:
                return r.returncode, json.loads(r.stdout)
            except ValueError:
                return r.returncode, {}

        code, res = diff("--base-dir", "base", "--head-dir", "head")
        got = sorted({f["code"] for f in res.get("flags", [])})
        want = ["BOUNDS_GROWTH", "COUNT_GROWTH", "NEW_HEAVY_FLAG", "UNEXPECTED_ASSET"]
        expect(code == 7 and got == want, f"planted changes flagged without an allow list: exit {code}, {got}", failures)
        expect(res.get("new_asset_ids") == ["9990001"], f"new asset ids {res.get('new_asset_ids')}", failures)
        c = res.get("counts", {})
        expect(c.get("parts_total", {}).get("delta") == 41 and c.get("particle_emitters", {}).get("delta") == 3,
               "count deltas: parts +41, particle emitters +3", failures)

        code, res = diff("--base-dir", "base", "--head-dir", "head", "--allow-assets", "allow.txt",
                         "--max-growth", "unanchored_top_level_parts=1", "--max-bounds-growth", "1000")
        got = sorted({f["code"] for f in res.get("flags", [])})
        expect(code == 7 and got == ["NEW_HEAVY_FLAG"], f"limits applied; heavy flag still reported: {got}", failures)

        code, res = diff("--base-dir", "base", "--head-dir", "base")
        expect(code == 0 and res.get("verdict") == "CLEAN" and res.get("same_file") is True,
               f"identical pair is clean and named the same file: exit {code}", failures)

        shutil.copytree(out / "base", out / "cut")
        (out / "cut" / "bounds.json").unlink()
        code, res = diff("--base-dir", "base", "--head-dir", "cut")
        expect(code == 3 and res.get("verdict") == "INCOMPLETE", f"missing bounds result is incomplete: exit {code}", failures)

        (out / "empty").mkdir()
        for cmd in ("stats", "assets", "bounds"):
            r = subprocess.run([lune, "run", str(INSPECT), cmd, str(out / "empty.rbxl"), "--json"],
                               capture_output=True, text=True, encoding="utf-8", errors="replace")
            (out / "empty" / f"{cmd}.json").write_text(r.stdout, encoding="utf-8")
        (out / "allow-base.txt").write_text("1110001\n1110002\n", encoding="utf-8")
        code, res = diff("--base-dir", "empty", "--head-dir", "base", "--allow-assets", "allow-base.txt")
        got = sorted({f["code"] for f in res.get("flags", [])})
        expect(code == 7 and got == ["NEW_EXTENT"], f"empty base, filled head: NEW_EXTENT, exit {code}, {got}", failures)

        code, _ = diff("--base-dir", "base", "--head-dir", "head", "--max-growth", "parts_total")
        expect(code == 2, f"malformed --max-growth refused: exit {code}", failures)
        code, _ = diff("--base-dir", "base", "--head-dir", "head", "--max-growth", "partz_total=5")
        expect(code == 2, f"unknown --max-growth name refused: exit {code}", failures)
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
