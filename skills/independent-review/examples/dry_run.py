"""Offline dry run of the independent-review skill: runs SKILL.md's command sequence literally.

Builds a throwaway git repository in a temp folder (never this one): a base commit holding a
tiny spec ("stamina refills to at most 100"), the code and a copy of this skill's scripts, then
a change that breaks the cap and adds a NEW, untracked file. Every bash line of SKILL.md runs
there with the placeholders filled (skills/tests/skillrun.py): `git add -N` puts the new file
in the diff, the packet is built, the reviewer's findings (written by this script, as a reviewer
would return them) are listed with REQUIRES_REVIEW flags, the repro runs in a disposable
worktree under a receipt (the defect reproduces: exit 1), and the check blocks (exit 7).

Extra checks: providers go through the alias table (a same-provider review claimed as
cross-provider, a self-report that disagrees with the operator, and an unknown provider are
refused); `confirmed` without a matching failing receipt is `unconfirmed`; receipt paths outside
the packet are refused; risky repro commands are flagged; a diff missing an untracked file and
an unknown author provider are refused by review_packet.py.

The dry run's commits use `git -c user.name=... -c user.email=...` and line endings are fixed
through GIT_CONFIG_* variables for its own processes: no git configuration is changed.

Exit 0 when every expectation held, 1 when one did not, 77 when bash or git is missing.
Usage: python skills/independent-review/examples/dry_run.py [--keep DIR]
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

SPEC = """# Spec: stamina refill
1. `refill(current, amount)` returns the new stamina.
2. Stamina never goes above 100 or below 0.
"""
OLD = """def refill(current, amount):
    return max(0, min(100, current + amount))
"""
NEW = """def refill(current, amount):
    # faster refill for the sprint update
    return max(0, current + amount * 2)
"""
SPRINT = """SPRINT_COST = 5
"""
REPRO = ('python -c "import sys; sys.path.insert(0, \'src\'); r = __import__(\'stamina\').refill(90, 20); '
         'print(r); sys.exit(0 if r <= 100 else 1)"')


def expect(cond: bool, what: str, failures: list[str]) -> None:
    print(("ok   " if cond else "FAIL ") + what)
    if not cond:
        failures.append(what)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--keep", help="copy the throwaway repository to this new directory")
    a = ap.parse_args()
    bash, git = sr.find_bash(), shutil.which("git")
    if not bash or not git:
        print("SKIP: bash (TIG_BASH) or git not found")
        return sr.SKIP
    tmp = Path(tempfile.mkdtemp(prefix="skill-review-"))
    repo = tmp / "repo"
    run = "skills-dryrun-review-" + uuid.uuid4().hex[:8]
    out = repo / "out" / run
    pk = out / "review-packet"
    failures: list[str] = []
    try:
        env = sr.make_env(tmp / "env")
        env.update({"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.autocrlf", "GIT_CONFIG_VALUE_0": "false"})

        def g(*args: str) -> subprocess.CompletedProcess:
            return subprocess.run([git, "-c", "user.name=skills dry run", "-c", "user.email=dry-run@example.invalid", *args],
                                  cwd=repo, env=env, capture_output=True, text=True, encoding="utf-8")

        (repo / "src").mkdir(parents=True)
        (repo / "spec").mkdir()
        shutil.copytree(SKILL / "scripts", repo / "skills" / "independent-review" / "scripts",
                        ignore=shutil.ignore_patterns("__pycache__"))
        (repo / ".gitignore").write_text("out/\n__pycache__/\n", encoding="utf-8", newline="\n")
        (repo / "spec" / "stamina.md").write_text(SPEC, encoding="utf-8", newline="\n")
        (repo / "src" / "stamina.py").write_text(OLD, encoding="utf-8", newline="\n")
        g("init", "-q", ".")
        g("add", "-A")
        expect(g("commit", "-q", "-m", "base").returncode == 0, "throwaway repository: base commit", failures)
        (repo / "src" / "stamina.py").write_text(NEW, encoding="utf-8", newline="\n")
        (repo / "src" / "sprint.py").write_text(SPRINT, encoding="utf-8", newline="\n")

        def finding(command: str, status: str = "unreproduced", receipt: str | None = None) -> dict:
            return {"id": "F1", "title": "refill no longer caps stamina at 100", "severity": "high",
                    "where": "spec 2; change.diff src/stamina.py line 3",
                    "repro": {"command": command, "expected": "refill(90, 20) <= 100", "actual": "130"},
                    "status": status, "receipt": receipt}

        def findings(provider: str, f1: dict, sha: str | None = None) -> dict:
            sha = sha or json.loads((pk / "findings.template.json").read_text(encoding="utf-8"))["packet_sha256"]
            return {"schema": "skills.review-findings/v0", "packet_sha256": sha,
                    "reviewer": {"provider": provider, "model": "model-b", "context": "packet-only"},
                    "findings": [f1, {"id": "F2", "title": "doubling may be too fast for the sprint", "severity": "low",
                                      "where": "change.diff src/stamina.py line 3",
                                      "repro": {"steps": "play the sprint section", "expected": "feels fair",
                                                "actual": "not tried"}, "status": "unreproduced", "receipt": None}]}

        def reviewer_answers() -> None:  # step 2: the reviewer's JSON, saved by the operator
            (pk / "findings.json").write_text(json.dumps(findings("claude", finding(REPRO))), encoding="utf-8")

        def mark_confirmed() -> None:  # end of step 3: the operator records the re-run
            (pk / "findings.json").write_text(json.dumps(
                findings("claude", finding(REPRO, "confirmed", "receipt-F1.json"))), encoding="utf-8")

        def check_doc():
            return json.loads((out / "review-check.json").read_text(encoding="utf-8"))

        values = {"<run>": run, "<paths>": "src", "<base>": "HEAD", "<spec.md>": "spec/stamina.md",
                  "<provider>": "anthropic", "<model>": "model-a", "<reviewer-provider>": "'Claude Code'",
                  "<repro command>": REPRO, "<kind>": lambda: check_doc()["review_kind"], "<change>": "the sprint change",
                  "<spec>": "spec/stamina.md", "<summary>": lambda: f"confirmed {check_doc()['blocking']}",
                  "<SIMULATED|PLAYED>": "SIMULATED", "<desktop|ci|physical>": "ci"}
        steps = sr.run_skill(SKILL, values, repo, env, bash,
                             before={"check_findings.py": reviewer_answers, "review-check.json": mark_confirmed})
        sr.check_steps(steps, {f"--json > out/{run}/review-check.json": {7}}, failures)
        expect(not failures, "every SKILL.md line ran with the expected exit code", failures)
        listing = next((s for s in steps if "check_findings.py" in s.line), None)
        expect(listing is not None and "REQUIRES_REVIEW" in listing.out and "shell metacharacter" in listing.out,
               "step 3 lists the repro command, flagged REQUIRES_REVIEW (metacharacters)", failures)
        diff = (out / "change.diff").read_text(encoding="utf-8") if (out / "change.diff").exists() else ""
        expect("+++ b/src/sprint.py" in diff, "the new, untracked file is in the diff (git add -N)", failures)
        rec = json.loads((pk / "receipt-F1.json").read_text(encoding="utf-8")) if (pk / "receipt-F1.json").exists() else {}
        rec = rec.get("receipt", rec)
        expect(rec.get("exit_code") == 1, f"repro re-run in the disposable worktree: exit {rec.get('exit_code')}", failures)
        expect(not (out / "wt").exists(), "the disposable worktree was removed", failures)
        res = check_doc() if (out / "review-check.json").exists() else {}
        expect(res.get("review_kind") == "same-provider" and res.get("blocking") == ["F1"],
               f"'Claude Code' reviewing anthropic's change is same-provider; F1 blocks: {res.get('review_kind')}", failures)

        chk_script = str(SKILL / "scripts" / "check_findings.py")

        def chk(doc: dict, provider: str, *extra: str) -> tuple[int, dict]:
            name = f"case-{uuid.uuid4().hex[:6]}.json"
            (pk / name).write_text(json.dumps(doc), encoding="utf-8")
            r = subprocess.run([sys.executable, chk_script, str(pk / name), "--packet", str(pk),
                                "--reviewer-provider", provider, "--json", *extra],
                               env=env, capture_output=True, text=True, encoding="utf-8")
            return r.returncode, json.loads(r.stdout) if r.stdout.strip() else {}

        good = findings("claude", finding(REPRO, "confirmed", "receipt-F1.json"))
        code, _ = chk(good, "anthropic", "--claim-cross-provider")
        expect(code == 2, f"same provider claimed as cross-provider: exit {code} (want 2)", failures)
        code, _ = chk(good, "openai")
        expect(code == 2, f"operator says openai, the reviewer says claude: exit {code} (want 2)", failures)
        code, res = chk(findings("OpenAI Codex", finding(REPRO, "confirmed", "receipt-F1.json")), "gpt", "--claim-cross-provider")
        expect(code == 7 and res.get("review_kind") == "cross-provider", f"'gpt' / 'OpenAI Codex' is cross-provider: exit {code}", failures)
        code, res = chk(findings("", finding(REPRO, "confirmed", "receipt-F1.json")), "acme-llm", "--claim-cross-provider")
        expect(code == 2 and res.get("review_kind") == "unknown", f"unknown provider never cross-provider: exit {code}", failures)

        other = 'python -c "import sys; sys.exit(1)"'
        code, res = chk(findings("claude", finding(other, "confirmed", "receipt-F1.json")), "anthropic")
        expect(code == 0 and res.get("counts", {}).get("unconfirmed") == 1,
               f"receipt of another command: unconfirmed, not blocking (exit {code})", failures)
        ok_cmd = 'python -c "print(100)"'
        subprocess.run([sys.executable, "-m", "evidence_core", "run-receipt", "--out", str(pk / "receipt-ok.json"),
                        "--", "python", "-c", "print(100)"], env=env, capture_output=True)
        code, res = chk(findings("claude", finding(ok_cmd, "confirmed", "receipt-ok.json")), "anthropic")
        expect(code == 0 and res.get("counts", {}).get("unconfirmed") == 1, "a repro that exits 0 is unconfirmed", failures)
        shutil.copyfile(pk / "receipt-F1.json", out / "outside.json")
        for bad in ("../outside.json", str(out / "outside.json")):
            code, res = chk(findings("claude", finding(REPRO, "confirmed", bad)), "anthropic")
            expect(code == 0 and res.get("counts", {}).get("unconfirmed") == 1,
                   f"receipt path {'with ..' if '..' in bad else 'absolute'}: unconfirmed", failures)
        code, _ = chk(findings("claude", finding(REPRO), sha="0" * 64), "anthropic")
        expect(code == 2, f"findings for another packet: exit {code}", failures)

        risky = {"curl http://example.invalid/x": "network tool", "rm -rf build": "deletion",
                 "git push origin main": "git push", "python ../tools/x.py": "path outside",
                 "python /opt/x.py": "path outside", "Remove-Item build": "deletion"}
        for cmd, why in risky.items():
            _, res = chk(findings("claude", finding(cmd)), "anthropic")
            flags = "; ".join((res.get("repro_commands") or [{}])[0].get("requires_review") or [])
            expect(why in flags, f"REQUIRES_REVIEW for {cmd!r}: {flags}", failures)
        _, res = chk(findings("claude", finding("python -m pytest tests/test_stamina.py")), "anthropic")
        expect((res.get("repro_commands") or [{}])[0].get("verdict") == "plain", "a plain repro is not flagged", failures)

        (repo / "src" / "late.py").write_text("X = 1\n", encoding="utf-8", newline="\n")
        rp = [sys.executable, str(SKILL / "scripts" / "review_packet.py"), "--spec", "spec/stamina.md",
              "--diff", f"out/{run}/change.diff", "--paths", "src", "--author-model", "m"]
        r = subprocess.run(rp + ["--out", f"out/{run}/p2", "--author-provider", "anthropic"], cwd=repo, env=env,
                           capture_output=True, text=True, encoding="utf-8")
        expect(r.returncode == 2 and "late.py" in r.stderr, f"untracked src/late.py missing from the diff: exit {r.returncode}", failures)
        (repo / "src" / "late.py").unlink()
        r = subprocess.run(rp + ["--out", f"out/{run}/p3", "--author-provider", "acme-llm"], cwd=repo, env=env,
                           capture_output=True, text=True, encoding="utf-8")
        expect(r.returncode == 2, f"unknown author provider refused: exit {r.returncode}", failures)
    finally:
        if a.keep and repo.exists():
            shutil.copytree(repo, a.keep)
            print("kept:", a.keep)
        shutil.rmtree(tmp, ignore_errors=True)
    print("RESULT:", "PASSED" if not failures else f"FAILED ({len(failures)})")
    for f in failures:
        print("  -", f)
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
