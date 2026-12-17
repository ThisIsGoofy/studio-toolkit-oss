"""Regression tests for the independent review of Stream K (one block per defect, numbered as in
an internal stream report, not published "Review fixes"). Adversarial where possible: each builds the bad
case and checks it is refused. Fixtures are generated in temporary folders."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import skillcheck as sc
import skillrun as sr

SK = sc.SKILLS_DIR
SKILLS = sc.skill_dirs()
IDS = [s.name for s in SKILLS]
MOTION = SK / "measure-ui-motion"
REVIEW = SK / "independent-review" / "scripts"
sys.path.insert(0, str(REVIEW))
import providers  # noqa: E402

L = '"${TIG_LUNE:-lune}"'


def run(script: Path, *args: str, cwd: Path, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(script), *args], cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", env=env)


def refs_for(body: str, skill: Path = MOTION) -> list[sc.Ref]:
    return sc.check_skill(skill, "---\nname: x\ndescription: y\n---\n\n```bash\n" + body + "\n```\n")


def errs(body: str) -> list[str]:
    return [r.detail for r in refs_for(body) if r.status == "error"]


def bash_blocks(skill: Path) -> list[str]:
    return sr.command_lines(skill)


# ------------------------------------------------------------- 1. provider identity

@pytest.mark.parametrize("name,canon", [
    ("anthropic", "anthropic"), ("Claude", "anthropic"), ("Claude Code", "anthropic"), ("claude-code", "anthropic"),
    ("Anthropic PBC", "anthropic"), ("OpenAI", "openai"), ("codex", "openai"), ("ChatGPT", "openai"),
    ("GPT", "openai"), ("Gemini", "google"), ("google", "google"), ("human", "human"),
    ("acme-llm", None), ("", None), ("<provider>", None), ("unknown", None),
])
def test_provider_aliases(name, canon):
    assert providers.canonical(name) == canon


def review_packet(tmp: Path, author: str = "anthropic") -> str:
    subprocess.run(["git", "init", "-q", "."], cwd=tmp, check=True, capture_output=True)
    (tmp / "spec.md").write_text("spec\n")
    (tmp / "c.diff").write_text("--- a/src/x.py\n+++ b/src/x.py\n")
    r = run(REVIEW / "review_packet.py", "--spec", "spec.md", "--diff", "c.diff", "--paths", "src", "--out", "p",
            "--author-provider", author, "--author-model", "m1", cwd=tmp)
    assert r.returncode == 0, r.stderr
    return hashlib.sha256((tmp / "p" / "packet.json").read_bytes()).hexdigest()


def findings(sha: str, said: str, **f1) -> dict:
    f = {"id": "F1", "title": "t", "severity": "high", "where": "w",
         "repro": {"command": "python -m pytest tests/test_x.py", "expected": "pass", "actual": "fail"},
         "status": "unreproduced", "receipt": None}
    f.update(f1)
    return {"schema": "skills.review-findings/v0", "packet_sha256": sha,
            "reviewer": {"provider": said, "model": "m2", "context": "packet-only"}, "findings": [f]}


def check(tmp: Path, doc: dict, operator: str, *extra: str) -> tuple[int, dict]:
    (tmp / "f.json").write_text(json.dumps(doc))
    r = run(REVIEW / "check_findings.py", "f.json", "--packet", "p", "--reviewer-provider", operator, "--json", *extra, cwd=tmp)
    return r.returncode, json.loads(r.stdout)


@pytest.mark.parametrize("operator,said,code,kind", [
    ("Claude Code", "anthropic", 2, "same-provider"),   # alias of the author's provider: not cross
    ("acme-llm", "", 2, "unknown"),                      # unknown name: never cross
    ("openai", "claude", 2, "cross-provider"),           # the self-report disagrees with the operator
    ("gpt", "OpenAI Codex", 0, "cross-provider"),        # aliases agree
])
def test_cross_provider_claim_needs_known_distinct_recorded_provider(tmp_path, operator, said, code, kind):
    sha = review_packet(tmp_path)
    got, res = check(tmp_path, findings(sha, said), operator, "--claim-cross-provider")
    assert (got, res["review_kind"]) == (code, kind), res["errors"]


def test_reviewer_provider_is_required(tmp_path):
    sha = review_packet(tmp_path)
    (tmp_path / "f.json").write_text(json.dumps(findings(sha, "openai")))
    assert run(REVIEW / "check_findings.py", "f.json", "--packet", "p", cwd=tmp_path).returncode == 2


def test_unknown_author_provider_refused(tmp_path):
    subprocess.run(["git", "init", "-q", "."], cwd=tmp_path, check=True, capture_output=True)
    (tmp_path / "spec.md").write_text("spec\n")
    (tmp_path / "c.diff").write_text("--- a/src/x.py\n+++ b/src/x.py\n")
    r = run(REVIEW / "review_packet.py", "--spec", "spec.md", "--diff", "c.diff", "--paths", "src", "--out", "p",
            "--author-provider", "acme-llm", cwd=tmp_path)
    assert r.returncode == 2


# ------------------------------------------------------------- 2. confirmed needs a matching failing receipt

CMD = "python -m pytest tests/test_x.py"
ARGV = ["python", "-m", "pytest", "tests/test_x.py"]


def receipt(tmp: Path, name: str, argv: list, code: int, stdout_sha: str = "a" * 64, where: Path | None = None) -> None:
    d = where or tmp / "p"
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(json.dumps({"kind": "test-run", "argv": argv, "exit_code": code, "stdout_sha256": stdout_sha}))


@pytest.mark.parametrize("setup,receipt_path,extra,confirmed", [
    (("r.json", ARGV, 1), "r.json", {}, True),                                   # failing re-run of the repro
    (("r.json", ["python", "-c", "1"], 1), "r.json", {}, False),                 # another command
    (("r.json", ARGV, 0), "r.json", {}, False),                                  # it passed
    (("r.json", ARGV, 0, "b" * 64), "r.json", {"expected_stdout_sha256": "a" * 64}, True),  # wrong output
    (("r.json", ARGV, 0, "a" * 64), "r.json", {"expected_stdout_sha256": "a" * 64}, False), # right output
    (("r.json", ARGV, 1), "../p/r.json", {}, False),                             # '..' in the path
    (("r.json", ARGV, 1), "ABS", {}, False),                                     # absolute path
    (("r.json", ARGV, 1), "sub/../r.json", {}, False),
])
def test_confirmed_requires_matching_failing_receipt(tmp_path, setup, receipt_path, extra, confirmed):
    sha = review_packet(tmp_path)
    receipt(tmp_path, *setup)
    if receipt_path == "ABS":
        receipt_path = str((tmp_path / "p" / "r.json").resolve())
    repro = {"command": CMD, "expected": "pass", "actual": "fail", **extra}
    code, res = check(tmp_path, findings(sha, "openai", status="confirmed", receipt=receipt_path, repro=repro), "openai")
    assert code == (7 if confirmed else 0), res
    assert (res["blocking"] == ["F1"]) == confirmed
    assert res["counts"]["unconfirmed"] == (0 if confirmed else 1)


def test_receipt_outside_packet_is_unconfirmed(tmp_path):
    sha = review_packet(tmp_path)
    receipt(tmp_path, "r.json", ARGV, 1, where=tmp_path)            # next to the packet, not in it
    code, res = check(tmp_path, findings(sha, "openai", status="confirmed", receipt="r.json"), "openai")
    assert code == 0 and res["counts"]["unconfirmed"] == 1


# ------------------------------------------------------------- 3. mkdir before writes; dry runs execute SKILL.md

OUT_WRITE = re.compile(r"(?:>\s*|--out\s+)(out/[^\s\"']+)")


def unmade_writes(lines: list[str]) -> list[str]:
    """Lines writing under out/ before a `mkdir -p` made that folder (or a parent or child of it)."""
    made: list[str] = []
    bad = []
    for line in lines:
        for m in re.finditer(r"mkdir -p ((?:out/\S+\s*)+)", line):
            made += m.group(1).split()
        for m in OUT_WRITE.finditer(line):
            parent = m.group(1).rsplit("/", 1)[0]
            if parent == "out" or parent.endswith(("/qc", "/review-packet", "/sheet")):
                parent = parent.rsplit("/", 1)[0]  # folders the tool itself creates inside a made one
            if not any(parent == d or parent.startswith(d + "/") or d.startswith(parent + "/") for d in made):
                bad.append(f"{line[:90]}: {parent} not made")
    return bad


@pytest.mark.parametrize("skill", SKILLS, ids=IDS)
def test_out_folders_are_made_before_use(skill):
    lines = bash_blocks(skill)
    assert not unmade_writes(lines)
    assert unmade_writes([ln for ln in lines if not ln.startswith("mkdir -p")]), "the static check is a rubber stamp"


def test_skillrun_fills_every_placeholder():
    steps = sr.run_skill(MOTION, {}, sc.ROOT, {}, bash="unused", log=lambda *_: None)
    assert steps and all(not s.ran and ("unfilled" in s.err or "not run" in s.err) for s in steps)


@pytest.mark.slow
def test_dry_run_fails_when_a_mkdir_is_removed(tmp_path):
    """The asset dry run (needs bash only) runs SKILL.md literally: without its mkdir it must fail."""
    if not sr.find_bash():
        pytest.skip("bash not found")
    skill = SK / "asset-import-preflight"
    text = (skill / "SKILL.md").read_text(encoding="utf-8")
    assert "mkdir -p out/<run>\n" in text
    (tmp_path / "SKILL.md").write_text(text.replace("   mkdir -p out/<run>\n", ""), encoding="utf-8")
    env = dict(os.environ, TIG_SKILLRUN_SKILL_MD=str(tmp_path / "SKILL.md"))
    r = subprocess.run([sys.executable, str(skill / "examples" / "dry_run.py")], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=env, timeout=600)
    assert r.returncode == 1, r.stdout[-2000:]
    assert "FAIL every SKILL.md line ran with the expected exit code" in r.stdout, r.stdout[-2000:]


# ------------------------------------------------------------- 4. never a bare lune

def test_bare_lune_is_an_error():
    assert any("bare `lune`" in d for d in errs("lune run lune/roblox-inspector/inspect.luau stats x --json"))
    assert not errs(L + " run lune/roblox-inspector/inspect.luau stats x --json")


@pytest.mark.parametrize("skill", SKILLS, ids=IDS)
def test_no_bare_lune_in_skills(skill):
    for line in bash_blocks(skill):
        assert not re.search(r"(?<![\w{:-])lune run", line), line


# ------------------------------------------------------------- 5. absolute loudness reference

def test_meter_reference_is_derived_by_hand():
    """BS.1770: a sine of peak A reads 20*log10(A) - 3.01 LUFS (see the media dry run's derivation)."""
    sys.path.insert(0, str(SK / "media-qc-before-publish" / "scripts"))
    import qc_media_core as q
    assert q.REF_AMPLITUDE == 0.1 and abs(q.REF_LUFS - (-23.01)) < 0.005


@pytest.mark.slow
def test_media_dry_run_catches_a_plus_10_lu_meter(tmp_path):
    """Mutate a COPY of media-core so every integrated loudness reads 10 LU high: the dry run must fail."""
    ff, fp = os.environ.get("TIG_FFMPEG") or shutil.which("ffmpeg"), os.environ.get("TIG_FFPROBE") or shutil.which("ffprobe")
    if not ff or not fp or not sr.find_bash():
        pytest.skip("ffmpeg/ffprobe or bash not found")
    src = sc.ROOT / "python" / "media-core" / "src"
    shutil.copytree(src, tmp_path / "src", ignore=shutil.ignore_patterns("__pycache__"))
    f = tmp_path / "src" / "media_core" / "audio" / "analysis.py"
    text = f.read_text(encoding="utf-8")
    target = 'res["integrated_lufs"] = finite(float(self._lufs(mom[keep2].mean())))'
    assert text.count(target) == 1, "the mutation target moved: update this test"
    f.write_text(text.replace(target, 'res["integrated_lufs"] = finite(float(self._lufs(mom[keep2].mean())) + 10.0)'),
                 encoding="utf-8")
    env = dict(os.environ, PYTHONPATH=str(tmp_path / "src"), TIG_FFMPEG=ff, TIG_FFPROBE=fp)
    r = subprocess.run([sys.executable, str(SK / "media-qc-before-publish" / "examples" / "dry_run.py")],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=900)
    assert r.returncode == 1, r.stdout[-2000:]
    assert re.search(r"FAIL absolute reference: 997 Hz sine, peak 0.1 reads -13\.0", r.stdout), r.stdout[-2000:]


# ------------------------------------------------------------- 6. untracked files in the packet

def git(tmp: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=tmp,
                          capture_output=True, text=True, encoding="utf-8")


def test_review_packet_refuses_untracked_files_missing_from_diff(tmp_path):
    git(tmp_path, "init", "-q", ".")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("A = 1\n")
    (tmp_path / "spec.md").write_text("spec\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "base")
    (tmp_path / "src" / "a.py").write_text("A = 2\n")
    (tmp_path / "src" / "new.py").write_text("B = 1\n")
    (tmp_path / "d1.diff").write_text(git(tmp_path, "diff", "HEAD", "--", "src").stdout)
    args = ["--spec", "spec.md", "--paths", "src", "--author-provider", "anthropic"]
    r = run(REVIEW / "review_packet.py", *args, "--diff", "d1.diff", "--out", "p1", cwd=tmp_path)
    assert r.returncode == 2 and "src/new.py" in r.stderr
    git(tmp_path, "add", "-N", "--", "src")
    (tmp_path / "d2.diff").write_text(git(tmp_path, "diff", "HEAD", "--", "src").stdout)
    assert "+++ b/src/new.py" in (tmp_path / "d2.diff").read_text()
    assert run(REVIEW / "review_packet.py", *args, "--diff", "d2.diff", "--out", "p2", cwd=tmp_path).returncode == 0


# ------------------------------------------------------------- 7. repro safety

@pytest.mark.parametrize("cmd,reason", [
    ("python t.py; rm -rf ..", "shell metacharacter"), ("python t.py | tee x", "shell metacharacter"),
    ("echo $(whoami)", "shell metacharacter"), ("curl https://example.invalid/x", "network tool"),
    ("wget x", "network tool"), ("Invoke-WebRequest x", "network tool"), ("rm -rf build", "deletion"),
    ("del build", "deletion"), ("Remove-Item build", "deletion"), ("git push origin main", "git push"),
    ("python ../other/x.py", "path outside"), ("python /opt/x.py", "path outside"), ("python " + "~" + "/x.py", "path outside"),
    ("python " + "C" + ":/x.py", "path outside"), ("python t.py --out=../x", "path outside"),
])
def test_risky_repro_commands_require_review(cmd, reason):
    sys.path.insert(0, str(REVIEW))
    import check_findings as cf
    assert any(reason in r for r in cf.risks(cmd)), cf.risks(cmd)


@pytest.mark.parametrize("cmd", ["python -m pytest tests/test_stamina.py", "python tools/repro.py --case 3"])
def test_plain_repro_commands_are_not_flagged(cmd):
    import check_findings as cf
    assert cf.risks(cmd) == []


def test_review_skill_has_hard_owner_approval_steps():
    text = (SK / "independent-review" / "SKILL.md").read_text(encoding="utf-8")
    assert text.count("**Owner approval (hard step):**") == 2
    assert "disposable worktree" in text and "git worktree add" in text and "git worktree remove" in text
    assert "REQUIRES_REVIEW" in text


# ------------------------------------------------------------- 8. preflight never READY on a partial result

PF = SK / "asset-import-preflight" / "scripts" / "preflight_summary.py"
RULE = {"id": "R", "result": "pass", "severity": "error", "label": "REPORTED"}


@pytest.mark.parametrize("doc,code", [
    ({"status": "ok", "params": {"rules": "builtin:roblox-import.v0.json"},   # F8: READY needs built-in rules
      "result": {"files": [{"input": {"path": "a"}, "rules": [RULE]}]}}, 0),
    ({"status": "partial", "result": {"files": [{"input": {"path": "a"}, "rules": [RULE]}]}}, 3),
    ({"status": "ok"}, 3),
    ({"status": "ok", "result": {"files": []}}, 3),
    ({"status": "ok", "result": {"files": [{"input": {"path": "a"}, "rules": []}]}}, 3),
    ({"status": "ok", "result": {"files": [{"input": {"path": "a"}, "rules": [dict(RULE, result="skipped")]}]}}, 3),
    ({"result": {"files": [{"input": {"path": "a"}, "rules": [RULE]}]}}, 3),
])
def test_preflight_incomplete_is_never_ready(tmp_path, doc, code):
    (tmp_path / "c.json").write_text(json.dumps({"schema": "tig.asset-result/v0", **doc}))
    assert run(PF, "c.json", cwd=tmp_path).returncode == code


# ------------------------------------------------------------- 9. place_diff: NEW_EXTENT, growth keys

PD = SK / "inspect-place-before-merge" / "scripts" / "place_diff.py"


def side(d: Path, size, parts: int, sha: str) -> None:
    d.mkdir()
    doc = lambda cmd, res: {"schema": "tig.inspect-result/v0", "command": cmd, "status": "ok",  # noqa: E731
                            "input": {"sha256": sha}, "warnings": [], "result": res}
    (d / "stats.json").write_text(json.dumps(doc("stats", {"counts": {"parts_total": parts}, "flags": []})))
    (d / "assets.json").write_text(json.dumps(doc("assets", {"assets": []})))
    (d / "bounds.json").write_text(json.dumps(doc("bounds", {"bounds": {"size": size, "parts": parts}})))


def test_place_diff_new_extent(tmp_path):
    side(tmp_path / "b", None, 0, "a" * 64)
    side(tmp_path / "h", [5000, 10, 5000], 3, "b" * 64)
    r = run(PD, "--base-dir", "b", "--head-dir", "h", "--json", cwd=tmp_path)
    assert r.returncode == 7 and [f["code"] for f in json.loads(r.stdout)["flags"]] == ["NEW_EXTENT"]


def test_place_diff_unknown_growth_key(tmp_path):
    side(tmp_path / "b", [4, 1, 4], 1, "a" * 64)
    side(tmp_path / "h", [4, 1, 4], 1, "a" * 64)
    r = run(PD, "--base-dir", "b", "--head-dir", "h", "--max-growth", "partz_total=5", cwd=tmp_path)
    assert r.returncode == 2 and "parts_total" in r.stderr and "particle_emitters" in r.stderr
    assert run(PD, "--base-dir", "b", "--head-dir", "h", "--max-growth", "parts_total=5", cwd=tmp_path).returncode == 0


# ------------------------------------------------------------- 10. label/source guards

MX = SK / "verify-camera-restoration" / "scripts" / "matrix_check.py"
CASES = ("complete", "skip", "preempt", "busy", "timeout", "respawn", "camera_replaced", "gui_disabled",
         "gui_removed", "double_acquire", "destroyed")


def mx(tmp: Path, session: str, log: str) -> None:
    raw = log.encode()
    (tmp / "log.txt").write_bytes(raw)
    (tmp / "m.json").write_text(json.dumps({
        "schema": "tig.cameralease-matrix/v0", "status": "ok", "input": {"sha256": hashlib.sha256(raw).hexdigest()},
        "result": {"session": session, "done": True, "missing": [], "all_passed": True, "source_authenticated": True,
                   "cases": [{"case": c, "status": "PASS", "count": 1} for c in CASES]}}))


@pytest.mark.parametrize("session,log,source,label,code", [
    ("1a2b3c4d", "CameraLeaseKit: session 1a2b3c4d starting (studio)\n", "studio", "PLAYED", 0),
    ("1a2b3c4d", "CameraLeaseKit: session 1a2b3c4d starting (studio)\n", "emulator", "EMULATOR", 0),
    ("1a2b3c4d", "CameraLeaseKit: session 1a2b3c4d starting (client)\n", "device", "PLAYED", 0),
    ("lune-offline", "CLEASE|_start|INFO|session=lune-offline\n", "studio", "PLAYED", 7),
    ("1a2b3c4d", "CLEASE|_start|INFO|session=1a2b3c4d\n", "studio", "PLAYED", 7),         # forged id, no Runner line
    ("1a2b3c4d", "CameraLeaseKit: session 1a2b3c4d starting (studio)\n", "device", "PLAYED", 7),  # studio != device
    ("1a2b3c4d", "CameraLeaseKit: session 1a2b3c4d starting (studio)\n", "studio", "EMULATOR", 7),
    ("studio-1", "CameraLeaseKit: session studio-1 starting (studio)\n", "studio", "PLAYED", 7),  # not 8 hex
    ("lune-offline", "", "offline", "PLAYED", 7),
    ("lune-offline", "", "offline", "SIMULATED", 0),
])
def test_matrix_check_source_guard(tmp_path, session, log, source, label, code):
    mx(tmp_path, session, log)
    assert run(MX, "m.json", "--log", "log.txt", "--source", source, "--label", label, cwd=tmp_path).returncode == code


def test_matrix_check_needs_the_parsed_log(tmp_path):
    mx(tmp_path, "1a2b3c4d", "CameraLeaseKit: session 1a2b3c4d starting (studio)\n")
    assert run(MX, "m.json", "--source", "studio", "--label", "PLAYED", cwd=tmp_path).returncode == 7   # no --log
    (tmp_path / "other.txt").write_text("CameraLeaseKit: session 1a2b3c4d starting (studio)\nedited\n")
    assert run(MX, "m.json", "--log", "other.txt", "--source", "studio", "--label", "PLAYED", cwd=tmp_path).returncode == 2


MS = MOTION / "scripts" / "motion_summary.py"


def ms(tmp: Path, dump: dict, dc: str, sha_of: dict | None = None) -> None:
    raw = json.dumps(dump).encode()
    (tmp / "dump.json").write_bytes(raw)
    sha = hashlib.sha256(json.dumps(sha_of).encode() if sha_of else raw).hexdigest()
    (tmp / "c.json").write_text(json.dumps({"schema": "tig.motion-result/v0", "command": "conform", "status": "ok",
                                            "result": {"motion": "m", "device_class": dc, "run": "r1", "verdict": "PASS",
                                                       "steps": [], "dump_input": {"sha256": sha}}}))


def dump(tool="tweentrace", dc="desktop-studio", studio=True, **meta) -> dict:
    return {"schema": "tig.tweentrace-dump/v0", "tool": tool, "run": "r1",
            "meta": {"device_class": dc, "is_studio": studio, **meta}, "rows": []}


@pytest.mark.parametrize("d,dc,source,label,code", [
    (dump(), "desktop-studio", "studio", "PLAYED", 0),
    (dump(dc="emulator"), "emulator", "emulator", "EMULATOR", 0),
    (dump(dc="physical", studio=False), "physical", "device", "PLAYED", 0),
    (dump(offline=True), "desktop-studio", "studio", "PLAYED", 7),           # synthetic, marked offline
    (dump(tool="skills-dry-run"), "desktop-studio", "studio", "PLAYED", 7),  # not the recorder
    (dump(dc="emulator"), "emulator", "device", "PLAYED", 7),                # emulator offered as a device
    (dump(), "desktop-studio", "emulator", "EMULATOR", 7),
    (dump(), "desktop-studio", "studio", "EMULATOR", 7),
    (dump(offline=True), "desktop-studio", "offline", "SIMULATED", 0),
    (dump(offline=True), "desktop-studio", "offline", "PLAYED", 7),
])
def test_motion_summary_source_guard(tmp_path, d, dc, source, label, code):
    ms(tmp_path, d, dc)
    assert run(MS, "c.json", "--dump", "dump.json", "--source", source, "--label", label, cwd=tmp_path).returncode == code


def test_motion_summary_dump_must_be_the_one_conform_read(tmp_path):
    ms(tmp_path, dump(), "desktop-studio", sha_of={"another": "file"})
    assert run(MS, "c.json", "--dump", "dump.json", "--source", "studio", "--label", "PLAYED", cwd=tmp_path).returncode == 2


def test_residual_forgery_risk_is_documented():
    for p in (MX, MS):
        assert "forg" in p.read_text(encoding="utf-8")
    for s in ("measure-ui-motion", "verify-camera-restoration"):
        assert "forgery" in (SK / s / "SKILL.md").read_text(encoding="utf-8")


# ------------------------------------------------------------- 11. stricter command checks

@pytest.mark.parametrize("body,needle", [
    (L + " run lune/roblox-inspector/inspect.luau frobnicate x --json", "not in"),
    (L + " run lune/roblox-inspector/inspect.luau stats x --show-source", "is for `scripts`"),
    (L + " run lune/roblox-inspector/inspect.luau tree x --threshold parts_total=5", "is for `stats`"),
    (L + " run lune/roblox-inspector/inspect.luau tree x --path", "needs 1 value"),
    ("tig-evidence verify r.json --claim x", "flag not in `verify --help`"),
    ("tig-motion conform s.json --motion --dump d", "needs 1 value"),
    ("tig-evidence new --claim x --out", "needs 1 value"),
    ("python scripts/motion_summary.py c.json", "not found from the repository root"),
])
def test_stricter_command_checks(body, needle):
    if "lune/" in body and not sc.find_lune():
        pytest.skip("Lune not found: the inspector's --help --json cannot be read")
    assert any(needle in d for d in errs(body)), errs(body)


def test_valid_per_subcommand_options_pass():
    ok = ["tig-motion conform s.json --motion m --dump d --json", "tig-evidence verify r.json --root . --check-build"]
    if sc.find_lune():
        ok += [L + " run lune/roblox-inspector/inspect.luau scripts x --show-source --json",
               L + " run lune/roblox-inspector/inspect.luau tree x --path Workspace.A --max-depth 2 --json"]
    for body in ok:
        assert not errs(body), (body, errs(body))


# ------------------------------------------------------------- 12. YAML-subset front matter

def fm(tmp: Path, desc_line: str) -> list[str]:
    d = tmp / "good-name"
    d.mkdir(exist_ok=True)
    (d / "SKILL.md").write_text(f"---\nname: good-name\ndescription: {desc_line}\n---\nbody\n", encoding="utf-8")
    return sc.frontmatter_problems(d)


@pytest.mark.parametrize("desc,needle", [
    ("Use when x: then y.", "': '"), ("Use when x #1 happens.", "' #'"), ("Use when x:", "': '"),
    ('"Use when x', "not closed"), ("'Use when x' and more", "after the closing quote"),
    ("[Use when x]", "indicator"), ("Use when x.\tok", None),
])
def test_unquoted_yaml_hazards_rejected(tmp_path, desc, needle):
    probs = fm(tmp_path, desc)
    if needle is None:
        assert probs == []
    else:
        assert any(needle in p for p in probs), probs


@pytest.mark.parametrize("desc,value", [
    ('"Use when x: then y #2."', "Use when x: then y #2."),
    ("'Use when it''s ready: go.'", "Use when it's ready: go."),
    ('"Use when \\"done\\" is said."', 'Use when "done" is said.'),
])
def test_quoted_values_accepted_and_parsed(tmp_path, desc, value):
    assert fm(tmp_path, desc) == []
    parsed, errors = sc.parse_front_matter(f"---\nname: good-name\ndescription: {desc}\n---\n")
    assert errors == [] and parsed["description"] == value


# ------------------------------------------------------------- 13. no relative cd chains

def test_bare_cd_is_an_error_subshell_is_not():
    assert any("bare `cd`" in d for d in errs("cd luau/camera-lease && python parser/clease_parse.py x --json"))
    assert not errs("( cd luau/camera-lease && python parser/clease_parse.py x --json )")


def test_camera_skill_uses_subshells_and_says_where_outputs_land():
    text = (SK / "verify-camera-restoration" / "SKILL.md").read_text(encoding="utf-8")
    for line in bash_blocks(SK / "verify-camera-restoration"):
        assert not re.match(r"^cd\b", line), line
    # portable form (DX item 4): the kit folder is named through $TIG_TOOLKIT, not from the repository root
    assert '( cd "$TIG_TOOLKIT/luau/camera-lease" && ' in text
    assert "$TIG_TOOLKIT/luau/camera-lease/out/<place-name>.rbxl" in text


# ------------------------------------------------------------- 14. bash only, PowerShell 5.1 unsupported

@pytest.mark.parametrize("path", [s / "SKILL.md" for s in SKILLS] + [SK / "README.md"], ids=IDS + ["README"])
def test_bash_is_the_supported_shell(path):
    text = re.sub(r"\s+", " ", path.read_text(encoding="utf-8"))
    assert re.search(r"[Rr]un (the command sequences )?in bash \(e\.g\. Git Bash on Windows", text)
    assert "PowerShell 5.1 is not" in text and "supported" in text
    assert "Out-File" not in text


# ------------------------------------------------------------- 15. operator picks label and device class

PLAYABLE = {"measure-ui-motion", "verify-camera-restoration", "independent-review"}


@pytest.mark.parametrize("skill", SKILLS, ids=IDS)
def test_label_and_device_class_are_chosen_per_run(skill):
    text = (skill / "SKILL.md").read_text(encoding="utf-8")
    labels = sc.option_values(text, "--label")
    classes = sc.option_values(text, "--device-class")
    assert labels and classes
    for v in classes:
        assert v.startswith("<") or v == "none", f"fixed --device-class {v}"
    for v in labels:
        if skill.name in PLAYABLE:
            assert v.startswith("<") or v == "NOT_TESTED", f"fixed --label {v}"
        else:  # a file check is never played: SIMULATED, and the skill must say why
            assert v.startswith("<") or v in ("SIMULATED", "NOT_TESTED"), f"--label {v}"
    if "--label SIMULATED" in text:
        assert re.search(r"not played|nothing imported|read, not played", text), "say why it is SIMULATED"
    for v in labels + classes:
        if v.startswith("<"):
            opts = v.strip("<>").split("|")
            assert len(opts) >= 2 and all(o in (sc_labels() | sc_classes()) for o in opts), v


def sc_labels() -> set[str]:
    return {"PLAYED", "SIMULATED", "EMULATOR", "NOT_TESTED"}


def sc_classes() -> set[str]:
    return {"desktop", "emulator", "physical", "ci", "none"}


# ------------------------------------------------------------- 16. more machine-path forms

@pytest.mark.parametrize("text", [
    "$" + "HOME/projects/x", "${" + "HOME}/x", "~" + "/x", "~" + "\\x", "%" + "USERPROFILE%\\x",
    "%" + "APP" + "DATA%\\x", "$" + "env:USERPROFILE\\x", "/" + "Volumes/Disk/x", "/" + "home/someone/x",
    "%" + "LOCAL" + "APP" + "DATA%\\x",
])
def test_scanner_catches_home_forms(text):
    assert sc.scan_text(text), text


@pytest.mark.parametrize("text", ["$PWD/out/r/change.diff", "$OLDPWD/out", "${TIG_LUNE:-lune}", "out/<run>/x",
                                  "/home/<name>/ is a placeholder"])
def test_scanner_ignores_relative_and_placeholders(text):
    assert not sc.scan_text(text), sc.scan_text(text)
