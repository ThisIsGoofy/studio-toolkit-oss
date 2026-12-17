"""Offline dry run of the asset-import-preflight skill: runs SKILL.md's command sequence literally.

The skill folder is first copied, as a user would, into `.claude/skills/` of a throwaway project
(a temporary folder whose name has a space, outside this repository); every bash line of SKILL.md
then runs from that project's root with the placeholders filled (skills/tests/skillrun.py), with
no `tig-*` command installed and nothing of the toolkit on PYTHONPATH: only CLAUDE_SKILL_DIR (the
copy) and TIG_TOOLKIT (this checkout) are set, so every toolkit command goes through
`python "$TIG_TOOLKIT/tig.py"`. make_assets.py writes five assets with known ground truth, so the
real asset check reads them and preflight_summary.py must report exactly the planted problems
with their labels: the 20,001 triangle mesh and the 4097-pixel texture fail REPORTED error
rules, the FBX's content rules are not_inspected (never a pass), the box and the 256 px sign are
clean. The two evidence records (offline check SIMULATED, Studio import NOT_TESTED) come from
the SKILL.md lines. Extra checks: results that are not whole are never READY. Everything is
written under the throwaway project and removed afterwards.

Exit 0 when every expectation held, 1 when one did not, 77 when bash is missing.
Usage: python skills/asset-import-preflight/examples/dry_run.py [--keep DIR]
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
NAMES = ["ok_crate.glb", "heavy_rock.glb", "wide_banner.png", "sign_256.png", "barrel.fbx"]


def expect(cond: bool, what: str, failures: list[str]) -> None:
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        failures.append(what)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--keep", help="copy out/<run> to this new directory before removing it")
    a = ap.parse_args()
    bash = sr.find_bash()
    if not bash:
        print("SKIP: bash not found (set TIG_BASH; Git Bash on Windows)")
        return sr.SKIP
    run = "skills-dryrun-asset-" + uuid.uuid4().hex[:8]
    failures: list[str] = []
    tmp = Path(tempfile.mkdtemp(prefix="skill-asset-"))
    project = tmp / "game project"                      # another project, not this repository
    copied = project / ".claude" / "skills" / SKILL.name
    out = project / "out" / run
    try:
        shutil.copytree(SKILL, copied, ignore=shutil.ignore_patterns("__pycache__"))
        env = sr.make_env(tmp, shims=False)              # nothing installed: tig.py only
        tig = str(ROOT / "tig.py")

        def py(*args: str) -> subprocess.CompletedProcess:
            return subprocess.run([sys.executable, *args], cwd=out, env=env, capture_output=True, text=True,
                                  encoding="utf-8")

        def assets_arrive() -> None:  # the new assets land in the run folder
            r = py(str(HERE / "make_assets.py"), "assets")
            if r.returncode != 0:
                raise OSError(f"make_assets.py exit {r.returncode}: {r.stderr[:200]}")

        files = " ".join(f"out/{run}/assets/{n}" for n in NAMES)
        values = {"<run>": run, "<model.glb> <texture.png>": files, "<model.glb>": f"out/{run}/assets/heavy_rock.glb",
                  "<file>": "heavy_rock.glb, wide_banner.png", "<passes|fails>": "fail",
                  "<rule ids>": "RBX-TRI-PER-MESH, RBX-TEX-MAX-DIM; barrel.fbx not inspected", "<desktop|ci>": "ci"}
        steps = sr.run_skill(copied, values, project, env, bash, before={"asset check": assets_arrive})
        sr.check_steps(steps, {"asset check": {3}, "preflight_summary.py": {7}}, failures)
        expect(not failures, "every SKILL.md line ran with the expected exit code", failures)
        expect(not any(re.search(r"(^|[\s;&|(])tig-[a-z]", s.line) for s in steps),
               "no installed tig-* command was needed (copied skill, tig.py only)", failures)

        summ = str(SKILL / "scripts" / "preflight_summary.py")
        s = py(summ, "preflight.json", "--json")
        res = json.loads(s.stdout) if s.stdout.strip() else {"files": []}
        got = {Path(f["path"]).name: f for f in res["files"]}
        expect(got.get("heavy_rock.glb", {}).get("failed") == ["RBX-TRI-PER-MESH"], "heavy_rock: RBX-TRI-PER-MESH failed", failures)
        expect(got.get("wide_banner.png", {}).get("failed") == ["RBX-TEX-MAX-DIM"], "wide_banner: RBX-TEX-MAX-DIM failed", failures)
        labels = {i["label"] for f in res["files"] for i in f["findings"] if i["result"] == "fail"}
        expect(labels == {"REPORTED"}, f"failed rules carry their label: {sorted(labels)}", failures)
        fbx = got.get("barrel.fbx", {})
        expect("RBX-TRI-PER-MESH" in fbx.get("not_inspected", []) and not fbx.get("failed"),
               "barrel.fbx: content rules not_inspected, not passed", failures)
        expect(not got.get("ok_crate.glb", {}).get("findings") and not got.get("sign_256.png", {}).get("findings"),
               "ok_crate.glb and sign_256.png clean", failures)
        rec = (out / "import-record.json").read_text(encoding="utf-8") if (out / "import-record.json").exists() else ""
        expect('"NOT_TESTED"' in rec, "the import claim stays open as NOT_TESTED", failures)

        r = py(tig, "asset", "check", "assets/barrel.fbx", "--json")
        (out / "check-fbx.json").write_text(r.stdout, encoding="utf-8")
        s = py(summ, "check-fbx.json")
        expect(r.returncode == 0 and s.returncode == 3,
               f"FBX alone: tool exit {r.returncode}, summary exit {s.returncode} (want 0 and 3)", failures)
        r = py(tig, "asset", "check", "assets/ok_crate.glb", "--json")
        clean = json.loads(r.stdout)
        (out / "clean.json").write_text(r.stdout, encoding="utf-8")
        expect(py(summ, "clean.json").returncode == 0, "a clean file alone is READY_FOR_IMPORT_TEST", failures)
        broken = {
            "status-partial": dict(clean, status="partial"),
            "no-result": {k: v for k, v in clean.items() if k != "result"},
            "no-files": dict(clean, result=dict(clean["result"], files=[])),
            "no-rules": dict(clean, result=dict(clean["result"], files=[dict(clean["result"]["files"][0], rules=[])])),
            "unknown-result": dict(clean, result=dict(clean["result"], files=[dict(
                clean["result"]["files"][0], rules=[dict(r_, result="skipped") for r_ in clean["result"]["files"][0]["rules"]])])),
        }
        for name, doc in broken.items():
            (out / f"{name}.json").write_text(json.dumps(doc), encoding="utf-8")
            code = py(summ, f"{name}.json").returncode
            expect(code == 3, f"{name}: never READY (exit {code}, want 3)", failures)
        (out / "garbage.json").write_text('{"schema": "tig.error/v0"}', encoding="utf-8")
        expect(py(summ, "garbage.json").returncode == 2, "an error object is not summarised as a result", failures)
        r = py(tig, "evidence", "new", "--no-git", "--root", ".", "--claim", "x", "--kind", "observation",
               "--status", "verified", "--label", "NOT_TESTED", "--device-class", "none",
               "--artifact", "preflight.json", "--out", "record-bad.json")
        expect(r.returncode == 2, f"NOT_TESTED + verified refused (rule R4): exit {r.returncode}", failures)
    finally:
        if a.keep and out.exists():
            shutil.copytree(out, a.keep)
            print("kept:", a.keep)
        shutil.rmtree(tmp, ignore_errors=True)
    print("RESULT:", "PASSED" if not failures else f"FAILED ({len(failures)})")
    for f in failures:
        print("  -", f)
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
