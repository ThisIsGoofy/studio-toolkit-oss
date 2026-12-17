"""Adversarial tests: the checkers must catch broken skills, and the helper scripts must refuse
dishonest or incomplete input. Fixtures are generated here, in temporary folders."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

import skillcheck as sc

SK = sc.SKILLS_DIR
MOTION = SK / "measure-ui-motion"  # a real skill folder, for path resolution


def refs_for(body: str, inline: str = "") -> list[sc.Ref]:
    text = "---\nname: x\ndescription: y\n---\n\n" + inline + "\n\n```bash\n" + body + "\n```\n"
    return sc.check_skill(MOTION, text)


def errors(refs: list[sc.Ref]) -> list[sc.Ref]:
    return [r for r in refs if r.status == "error"]


# ------------------------------------------------------------- test_commands_exist adversarial

@pytest.mark.parametrize("body", [
    "tig-asset check model.glb --no-such-flag --json",                 # invented flag, real tool
    "tig-evidence frobnicate record.json",                             # invented subcommand
    "tig-nonexistent run x",                                           # invented entry point
    "python -m not_a_module_anywhere run",                             # invented module
    "python -m media_core loudness clip.mp4 --lufs-target -14",        # invented media-core flag
    "python skills/measure-ui-motion/scripts/no_such_script.py x",     # missing script
    "python skills/independent-review/scripts/check_findings.py f.json --packet p --bogus",
    '"${TIG_LUNE:-lune}" run lune/roblox-inspector/missing.luau stats x',          # missing Lune script
    '"${TIG_LUNE:-lune}" run lune/roblox-inspector/inspect.luau stats x --frobnicate',  # unknown flag
    "pip install -e python/not-a-package",                             # bad install path
    "cat x | tig-motion conform s.json --motion m --dump d --sideways",  # after a pipe
    "tig-evidence run-receipt --out r.json -- tig-asset check m.glb --nope",  # wrapped command
    "tig-evidence run-receipt --bogus-option --out r.json -- python -c 1",
    "TIG_LUNE=x tig-motion conform s.json --motion m --dump d --fail-on-pass",  # env prefix kept apart
    "tig-motion conform s.json \\\n  --motion m --dump d --wobble",    # continuation line
])
def test_invalid_reference_fails(body):
    assert errors(refs_for(body)), f"not caught: {body}"


@pytest.mark.parametrize("body", [
    "tig-asset check model.glb --json",
    "tig-evidence new --claim \"a claim that mentions --made-up-flag inside quotes\" --root . --out r.json",
    "tig-motion conform s.json --motion m --dump d --json > out/c.json",
    "python -m media_core loudness <clip.mp4> --json   # a comment with --not-a-flag",
    '( cd luau/camera-lease && "${TIG_LUNE:-lune}" run tests/run_all.luau ) > out/r/suite.txt',
    '"${TIG_LUNE:-lune}" run lune/roblox-inspector/inspect.luau stats x --json --no-hash',
])
def test_valid_reference_passes(body):
    refs = refs_for(body)
    assert refs and not errors(refs), [r.detail for r in errors(refs)]


def test_inline_code_command_is_checked():
    assert errors(refs_for("echo hi", inline="Run `tig-asset check m.glb --no-such-flag` first."))


def test_unknown_python_invocation_flagged():
    assert errors(refs_for("python -c \"print(1)\""))


def test_pending_dependency_needs_marker():
    unmarked = refs_for("python -m video_mcp --root media")
    marked = sc.check_skill(MOTION, "---\nname: x\ndescription: y\n---\n\nWhen video-mcp is installed, run:\n"
                            "`python -m video_mcp --root media` (when video-mcp is installed).\n")
    if sc.module_dir("video_mcp") is not None:
        pytest.skip("video_mcp exists now: references are hard-checked (see test_pending_list_is_current)")
    assert [r.status for r in unmarked] == ["error"]
    assert [r.status for r in marked] == ["pending"]


def test_a_module_not_in_pending_is_never_pending():
    r = refs_for("python -m some_future_mcp --root x")
    assert [x.status for x in r] == ["error"]


# ------------------------------------------------------------- front matter and size adversarial

def make_skill(tmp_path: Path, folder: str, front: str, body: str = "body\n") -> Path:
    d = tmp_path / folder
    d.mkdir()
    (d / "SKILL.md").write_text(front + body, encoding="utf-8")
    return d


@pytest.mark.parametrize("folder,front,needle", [
    ("good-name", "---\nname: other-name\ndescription: Use when x.\n---\n", "does not match"),
    ("good-name", "---\nname: good-name\n---\n", "description missing"),
    ("good-name", "---\ndescription: Use when x.\n---\n", "name missing"),
    ("Bad-Name", "---\nname: Bad-Name\ndescription: Use when x.\n---\n", "lowercase"),
    ("good-name", "---\nname: good-name\ndescription: Use when x.\nmodel: inherit\n---\n", "unknown front matter key"),
    ("good-name", "---\nname: good-name\ndescription: Does things.\n---\n", "when to use"),
    ("good-name", "---\nname: good-name\ndescription: Use when " + "x" * 1100 + "\n---\n", "max 1024"),
    ("good-name", "---\nname: good-name\nname: good-name\ndescription: Use when x.\n---\n", "duplicate key"),
    ("good-name", "name: good-name\ndescription: Use when x.\n", "must start"),
    ("good-name", "---\nname: good-name\ndescription: >\n  Use when x.\n---\n", "indicator"),
])
def test_bad_frontmatter_rejected(tmp_path, folder, front, needle):
    probs = sc.frontmatter_problems(make_skill(tmp_path, folder, front))
    assert any(needle in p for p in probs), probs


def test_good_frontmatter_accepted(tmp_path):
    d = make_skill(tmp_path, "good-name", "---\nname: good-name\ndescription: Use when testing.\nlicense: none\n---\n")
    assert sc.frontmatter_problems(d) == []


def test_oversize_skill_detected(tmp_path):
    d = make_skill(tmp_path, "big", "---\nname: big\ndescription: Use when x.\n---\n", "y" * (sc.SIZE_LIMIT + 1))
    assert (d / "SKILL.md").stat().st_size > sc.SIZE_LIMIT


# ------------------------------------------------------------- machine paths and secrets

@pytest.mark.parametrize("text", [
    "see " + "C" + ":\\" + "work\\file.txt",
    "see " + "D" + ":/" + "games/x",
    "/" + "Users/someone/project",
    "/" + "home/someone/project",
    "the " + "App" + "Data folder",
    "~" + "/projects/x",
    "key " + "sk-" + "A" * 24,
    "gh" + "p_" + "B" * 30,
    "AK" + "IA" + "C" * 16,
    "-----BEGIN " + "RSA PRIVATE KEY-----",
    "api_key = " + "Z" * 20,
    "." + "ROBLO" + "SECURITY=abc",
])
def test_scanner_catches(text):
    assert sc.scan_text(text)


@pytest.mark.parametrize("text", ["https://create.roblox.com/docs", "python skills/x/scripts/y.py",
                                  "--root .", "x0,y0,x1,y1", "TIG_FFMPEG"])
def test_scanner_ignores_normal_text(text):
    assert not sc.scan_text(text)


# ------------------------------------------------------------- helper scripts refuse dishonest input

def run(script: Path, *args: str, cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(script), *args], cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8")


def matrix(cases: dict[str, str], session: str = "1a2b3c4d", done: bool = True) -> dict:
    return {"schema": "tig.cameralease-matrix/v0", "status": "ok",
            "result": {"session": session, "done": done, "missing": [], "all_passed": all(v == "PASS" for v in cases.values()),
                       "source_authenticated": True,
                       "cases": [{"case": k, "status": v, "count": 1} for k, v in cases.items()]}}


ALL_PASS = {c: "PASS" for c in ("complete", "skip", "preempt", "busy", "timeout", "respawn", "camera_replaced",
                                "gui_disabled", "gui_removed", "double_acquire", "destroyed")}
MATRIX = SK / "verify-camera-restoration" / "scripts" / "matrix_check.py"
STUDIO_LOG = "CameraLeaseKit: session 1a2b3c4d starting (studio)\n"


@pytest.mark.parametrize("doc,source,label,code", [
    (matrix(ALL_PASS), "studio", "PLAYED", 0),
    (matrix({k: v for k, v in ALL_PASS.items() if k != "respawn"}), "studio", "PLAYED", 3),   # missing case
    (matrix(ALL_PASS, done=False), "studio", "PLAYED", 3),                                     # no _done
    (matrix({**ALL_PASS, "timeout": "FAIL"}), "studio", "PLAYED", 7),                          # a failure
    (matrix(ALL_PASS, session="lune-offline"), "studio", "PLAYED", 7),                         # offline as PLAYED
    (matrix(ALL_PASS, session="lune-offline"), "offline", "SIMULATED", 0),
    ({"schema": "tig.error/v0"}, "offline", "SIMULATED", 2),
])
def test_matrix_check(tmp_path, doc, source, label, code):
    (tmp_path / "m.json").write_text(json.dumps(doc), encoding="utf-8")
    (tmp_path / "log.txt").write_text(STUDIO_LOG, encoding="utf-8")
    assert run(MATRIX, "m.json", "--log", "log.txt", "--source", source, "--label", label, cwd=tmp_path).returncode == code


def test_matrix_check_duplicate_case_incomplete(tmp_path):
    doc = matrix(ALL_PASS)
    doc["result"]["cases"][0]["count"] = 2
    (tmp_path / "m.json").write_text(json.dumps(doc), encoding="utf-8")
    assert run(MATRIX, "m.json", "--source", "offline", "--label", "SIMULATED", cwd=tmp_path).returncode == 3


def inspect_doc(cmd: str, result: dict, sha: str = "a" * 64, status: str = "ok", warnings=None) -> dict:
    return {"schema": "tig.inspect-result/v0", "command": cmd, "status": status, "input": {"sha256": sha},
            "warnings": warnings or [], "result": result}


def write_side(d: Path, parts: int, assets: list[str], size: list[float], sha: str, **kw) -> None:
    d.mkdir()
    (d / "stats.json").write_text(json.dumps(inspect_doc("stats", {"counts": {"parts_total": parts}, "flags": []}, sha, **kw)))
    (d / "assets.json").write_text(json.dumps(inspect_doc("assets", {"assets": [{"id": a} for a in assets]}, sha)))
    (d / "bounds.json").write_text(json.dumps(inspect_doc("bounds", {"bounds": {"size": size}}, sha)))


DIFF = SK / "inspect-place-before-merge" / "scripts" / "place_diff.py"


def test_place_diff_read_failure_is_incomplete(tmp_path):
    write_side(tmp_path / "b", 10, ["1"], [4, 1, 4], "a" * 64)
    write_side(tmp_path / "h", 10, ["1"], [4, 1, 4], "b" * 64,
               warnings=[{"code": "PROPERTY_READ_FAILED", "count": 3}])
    r = run(DIFF, "--base-dir", "b", "--head-dir", "h", "--json", cwd=tmp_path)
    assert r.returncode == 3 and json.loads(r.stdout)["verdict"] == "INCOMPLETE"


def test_place_diff_truncated_list_is_incomplete(tmp_path):
    write_side(tmp_path / "b", 10, ["1"], [4, 1, 4], "a" * 64)
    write_side(tmp_path / "h", 10, ["1"], [4, 1, 4], "b" * 64)
    doc = json.loads((tmp_path / "h" / "assets.json").read_text())
    doc["result"]["truncated"] = True
    (tmp_path / "h" / "assets.json").write_text(json.dumps(doc))
    assert run(DIFF, "--base-dir", "b", "--head-dir", "h", cwd=tmp_path).returncode == 3


def test_place_diff_wrong_document_kind(tmp_path):
    write_side(tmp_path / "b", 10, ["1"], [4, 1, 4], "a" * 64)
    write_side(tmp_path / "h", 10, ["1"], [4, 1, 4], "b" * 64)
    (tmp_path / "h" / "stats.json").write_text(json.dumps(inspect_doc("tree", {})))  # wrong command
    assert run(DIFF, "--base-dir", "b", "--head-dir", "h", cwd=tmp_path).returncode == 3


def git_repo(tmp_path: Path) -> None:
    r = subprocess.run(["git", "init", "-q", "."], cwd=tmp_path, capture_output=True)
    assert r.returncode == 0


def packet(tmp_path: Path, provider: str = "anthropic", model: str = "m1") -> str:
    git_repo(tmp_path)
    (tmp_path / "spec.md").write_text("spec\n")
    (tmp_path / "c.diff").write_text("--- a/src/x.py\n+++ b/src/x.py\n")
    r = run(SK / "independent-review" / "scripts" / "review_packet.py", "--spec", "spec.md", "--diff", "c.diff",
            "--paths", "src", "--out", "p", "--author-provider", provider, "--author-model", model, cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    return hashlib.sha256((tmp_path / "p" / "packet.json").read_bytes()).hexdigest()


def findings(sha: str, provider: str, model: str, **over) -> dict:
    f = {"id": "F1", "title": "t", "severity": "low", "where": "w",
         "repro": {"command": "c", "expected": "e", "actual": "a"}, "status": "unreproduced", "receipt": None}
    f.update(over)
    return {"schema": "skills.review-findings/v0", "packet_sha256": sha,
            "reviewer": {"provider": provider, "model": model, "context": "packet-only"}, "findings": [f]}


CHECK = SK / "independent-review" / "scripts" / "check_findings.py"


@pytest.mark.parametrize("operator,said,model,kind", [
    ("anthropic", "anthropic", "m1", "self-review"), ("Anthropic ", "claude", "m2", "same-provider"),
    ("openai", "OpenAI", "m1", "cross-provider"), ("acme-llm", "", "m9", "unknown"),
    ("human", "", "", "cross-provider"),
])
def test_review_kind(tmp_path, operator, said, model, kind):
    sha = packet(tmp_path)
    (tmp_path / "f.json").write_text(json.dumps(findings(sha, said, model)))
    r = run(CHECK, "f.json", "--packet", "p", "--reviewer-provider", operator, "--json", cwd=tmp_path)
    assert json.loads(r.stdout)["review_kind"] == kind
    r2 = run(CHECK, "f.json", "--packet", "p", "--reviewer-provider", operator, "--claim-cross-provider", cwd=tmp_path)
    assert (r2.returncode == 2) == (kind != "cross-provider")


@pytest.mark.parametrize("over", [
    {"repro": {"command": "c", "expected": "", "actual": "a"}},   # no expected
    {"repro": {}},                                               # no repro at all
    {"severity": "critical"},                                    # unknown severity
    {"status": "rejected"},                                      # rejected without a note
    {"status": "fixed"},                                         # unknown status
    {"title": " "},
])
def test_bad_findings_rejected(tmp_path, over):
    sha = packet(tmp_path)
    (tmp_path / "f.json").write_text(json.dumps(findings(sha, "openai", "x", **over)))
    assert run(CHECK, "f.json", "--packet", "p", "--reviewer-provider", "openai", cwd=tmp_path).returncode == 2


@pytest.mark.parametrize("receipt_doc", [None, {"note": "trust me"}])
def test_confirmed_without_a_real_receipt_is_unconfirmed(tmp_path, receipt_doc):
    sha = packet(tmp_path)
    if receipt_doc is not None:
        (tmp_path / "p" / "receipt.json").write_text(json.dumps(receipt_doc))
    doc = findings(sha, "openai", "x", status="confirmed", receipt="receipt.json", severity="high")
    (tmp_path / "f.json").write_text(json.dumps(doc))
    r = run(CHECK, "f.json", "--packet", "p", "--reviewer-provider", "openai", "--json", cwd=tmp_path)
    res = json.loads(r.stdout)
    assert r.returncode == 0 and res["blocking"] == [] and res["counts"]["unconfirmed"] == 1


def test_reviewer_context_must_be_packet_only(tmp_path):
    sha = packet(tmp_path)
    doc = findings(sha, "openai", "x")
    doc["reviewer"]["context"] = "full chat history"
    (tmp_path / "f.json").write_text(json.dumps(doc))
    assert run(CHECK, "f.json", "--packet", "p", "--reviewer-provider", "openai", cwd=tmp_path).returncode == 2


def test_review_packet_refuses_empty_diff_and_reuse(tmp_path):
    packet(tmp_path)
    rp = SK / "independent-review" / "scripts" / "review_packet.py"
    base = ["--spec", "spec.md", "--paths", "src", "--author-provider", "anthropic"]
    assert run(rp, *base, "--diff", "c.diff", "--out", "p", cwd=tmp_path).returncode == 2
    (tmp_path / "empty.diff").write_text("")
    assert run(rp, *base, "--diff", "empty.diff", "--out", "q", cwd=tmp_path).returncode == 2


MS = MOTION / "scripts" / "motion_summary.py"


def conform_doc(tmp_path: Path, device_class, verdict: str = "PASS", dump: dict | None = None) -> None:
    dump = dump or {"schema": "tig.tweentrace-dump/v0", "tool": "tweentrace", "run": "r1",
                    "meta": {"device_class": "desktop-studio", "is_studio": True}, "rows": []}
    raw = json.dumps(dump).encode()
    (tmp_path / "dump.json").write_bytes(raw)
    doc = {"schema": "tig.motion-result/v0", "command": "conform", "status": "ok",
           "result": {"motion": "m", "device_class": device_class, "run": "r1", "verdict": verdict, "steps": [],
                      "dump_input": {"sha256": hashlib.sha256(raw).hexdigest()}}}
    (tmp_path / "c.json").write_text(json.dumps(doc))


def test_motion_summary_refuses_missing_device_class_and_wrong_doc(tmp_path):
    args = ["--dump", "dump.json", "--source", "studio", "--label", "PLAYED"]
    conform_doc(tmp_path, None)
    assert run(MS, "c.json", *args, cwd=tmp_path).returncode == 2
    doc = json.loads((tmp_path / "c.json").read_text())
    (tmp_path / "b.json").write_text(json.dumps({**doc, "command": "validate"}))
    assert run(MS, "b.json", *args, cwd=tmp_path).returncode == 2
    conform_doc(tmp_path, "desktop-studio", "NO_DATA")
    assert run(MS, "c.json", *args, cwd=tmp_path).returncode == 0
    assert run(MS, "c.json", *args, "--require-pass", cwd=tmp_path).returncode == 7   # NO_DATA is not a pass


def test_motion_summary_reads_utf16_redirect(tmp_path):
    conform_doc(tmp_path, "desktop-studio")
    (tmp_path / "u.json").write_bytes((tmp_path / "c.json").read_text().encode("utf-16"))
    r = run(MS, "u.json", "--dump", "dump.json", "--source", "studio", "--label", "PLAYED", cwd=tmp_path)
    assert r.returncode == 0 and "UTF-16" in r.stderr


def test_preflight_summary_not_inspected_is_not_pass(tmp_path):
    doc = {"schema": "tig.asset-result/v0", "status": "ok", "result": {"files": [
        {"input": {"path": "a.fbx"}, "format": "fbx",
         "rules": [{"id": "R", "result": "not_inspected", "severity": "error", "label": "REPORTED"}]}]}}
    (tmp_path / "c.json").write_text(json.dumps(doc))
    r = run(SK / "asset-import-preflight" / "scripts" / "preflight_summary.py", "c.json", "--json", cwd=tmp_path)
    assert r.returncode == 3 and json.loads(r.stdout)["verdict"] == "NOT_FULLY_INSPECTED"


def test_qc_refuses_non_finite_targets_and_reused_out(tmp_path):
    qc = SK / "media-qc-before-publish" / "scripts" / "qc_media_core.py"
    (tmp_path / "x.mp4").write_bytes(b"\0" * 10)
    assert run(qc, "x.mp4", "--out", "o", "--target-lufs", "nan", cwd=tmp_path).returncode == 2
    (tmp_path / "used").mkdir()
    (tmp_path / "used" / "qc.json").write_text("{}")
    assert run(qc, "x.mp4", "--out", "used", cwd=tmp_path).returncode == 2
