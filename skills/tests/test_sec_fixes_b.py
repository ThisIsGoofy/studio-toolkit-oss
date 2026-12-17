"""Regression tests for security fixes F1 (matrix_check), F3 (repro allowlist), F8 (custom rules in
the preflight summary), F9 (place_diff inputs from one place) and the quoting instruction in every
SKILL.md. Fixtures are generated in temporary folders."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

import skillcheck as sc

SK = sc.SKILLS_DIR
ROOT = SK.parent
REVIEW = SK / "independent-review" / "scripts"
MX = SK / "verify-camera-restoration" / "scripts" / "matrix_check.py"
PARSER = ROOT / "luau" / "camera-lease" / "parser" / "clease_parse.py"
PF = SK / "asset-import-preflight" / "scripts" / "preflight_summary.py"
PD = SK / "inspect-place-before-merge" / "scripts" / "place_diff.py"
CASES = ("complete", "skip", "preempt", "busy", "timeout", "respawn", "camera_replaced", "gui_disabled",
         "gui_removed", "double_acquire", "destroyed")


def run(script: Path, *args: str, cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(script), *args], cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8")


# ------------------------------------------------------------- F1: matrix_check

def kit_log(sessions, suffix="  -  Client - CameraLeaseKitRunner:212", prefix="10:41:07.000  ") -> str:
    out = []
    for sid, failing in sessions:
        out.append(f"{prefix}CameraLeaseKit: session {sid} starting (studio){suffix}")
        out.append(f"{prefix}CLEASE|_start|INFO|session={sid} kit=0.2.0 cases={','.join(CASES)}{suffix}")
        for c in CASES:
            out.append(f"{prefix}CLEASE|{c}|{'FAIL' if c in failing else 'PASS'}|ok{suffix}")
        out.append(f"{prefix}CLEASE|_done|INFO|session={sid} passed={len(CASES) - len(failing)} "
                   f"failed={len(failing)}{suffix}")
    return "\n".join(out) + "\n"


def parse_then_check(tmp: Path, text: str, source="studio", label="PLAYED") -> subprocess.CompletedProcess:
    (tmp / "run.txt").write_text(text, encoding="utf-8")
    r = run(PARSER, "run.txt", "--json", cwd=tmp)
    (tmp / "m.json").write_text(r.stdout, encoding="utf-8")
    return run(MX, "m.json", "--log", "run.txt", "--source", source, "--label", label, "--json", cwd=tmp)


def test_sec_f1_single_clean_authenticated_session_is_complete(tmp_path):
    r = parse_then_check(tmp_path, kit_log([("aaaa1111", ())]))
    assert r.returncode == 0, r.stdout
    assert json.loads(r.stdout)["verdict"] == "COMPLETE"


def test_sec_f1_earlier_fail_in_two_sessions_is_failed(tmp_path):
    r = parse_then_check(tmp_path, kit_log([("aaaa1111", ("respawn",)), ("bbbb2222", ())]))
    assert r.returncode == 7, r.stdout
    assert any("FAILED" in p for p in json.loads(r.stdout)["problems"])


def test_sec_f1_two_clean_sessions_are_never_complete(tmp_path):
    r = parse_then_check(tmp_path, kit_log([("aaaa1111", ()), ("bbbb2222", ())]))
    assert r.returncode == 3, r.stdout
    assert json.loads(r.stdout)["verdict"] == "INCOMPLETE"


def test_sec_f1_matrix_check_refuses_a_multiple_sessions_warning_even_if_status_ok(tmp_path):
    raw = b"CameraLeaseKit: session 1a2b3c4d starting (studio)\n"
    (tmp_path / "log.txt").write_bytes(raw)
    doc = {"schema": "tig.cameralease-matrix/v0", "status": "ok", "input": {"sha256": hashlib.sha256(raw).hexdigest()},
           "warnings": [{"code": "MULTIPLE_SESSIONS", "count": 2}],
           "result": {"session": "1a2b3c4d", "done": True, "missing": [], "all_passed": True, "sessions_found": 2,
                      "source_authenticated": True, "cases": [{"case": c, "status": "PASS", "count": 1} for c in CASES]}}
    (tmp_path / "m.json").write_text(json.dumps(doc))
    r = run(MX, "m.json", "--log", "log.txt", "--source", "studio", "--label", "PLAYED", cwd=tmp_path)
    assert r.returncode == 3


@pytest.mark.parametrize("prefix,suffix", [
    ("2026-12-16T10:00:00.000Z,1.0,abc,1 [FLog::Output] ", ""),                 # older log file
    ("2026-12-16T18:36:29.421Z,38.421803,13ec0,6,Info [FLog::CreatorOutput] ", ""),  # Studio 0.751 log file
    ("10:41:07.000  ", ""),                                                     # Output copy without context
])
def test_sec_f1_unauthenticated_lines_never_complete_for_studio(tmp_path, prefix, suffix):
    r = parse_then_check(tmp_path, kit_log([("aaaa1111", ())], suffix=suffix, prefix=prefix))
    assert r.returncode == 3, r.stdout
    assert any("not proven to come from CameraLeaseKitRunner" in p for p in json.loads(r.stdout)["problems"])


def test_sec_f1_real_run_log_with_a_fail_is_failed(tmp_path):
    # the first real Studio run (CreatorOutput log, respawn FAIL) must never read as a pass
    p = "2026-12-16T18:36:29.421Z,38.421803,13ec0,6,Info [FLog::CreatorOutput] "
    r = parse_then_check(tmp_path, kit_log([("e6286356", ("respawn",))], suffix="", prefix=p))
    assert r.returncode == 7, r.stdout


def test_sec_f1_empty_parse_is_refused(tmp_path):
    r = parse_then_check(tmp_path, "nothing from the kit\n", source="offline", label="SIMULATED")
    assert r.returncode == 3, r.stdout


def test_sec_f1_offline_plain_lines_still_check(tmp_path):
    text = "\n".join(l.replace("  -  Client - CameraLeaseKitRunner:212", "").replace("aaaa1111", "lune-offline")
                     for l in kit_log([("aaaa1111", ())]).splitlines()) + "\n"
    r = parse_then_check(tmp_path, text, source="offline", label="SIMULATED")
    assert r.returncode == 0, r.stdout


# ------------------------------------------------------------- F3: repro allowlist

DANGEROUS = [
    ("powershell -NoProfile -EncodedCommand SQBuAHYAbwBrAGUA", "PowerShell"),
    ("pwsh -c Get-ChildItem", "PowerShell"),
    ("python -c \"__import__('shutil').rmtree('python')\"", "interpreter -c/-e"),
    ("python3 -c pass", "interpreter -c/-e"),
    ("node -e \"require('fs')\"", "interpreter -c/-e"),
    ("pip install some-unvetted-package", "package manager"),
    ("npm install x", "package manager"),
    ("git clean -fdx", "git command"),
    ("git reset --hard HEAD~3", "git command"),
    ("git checkout -- .", "git command"),
    ("git -c alias.p=push p origin HEAD", "git"),
    ("python -m pytest --rootdir=. -p evil_plugin", "pytest -p"),
    ("python -m pytest -pevil tests/test_a.py", "pytest -p"),
    ("python -m pytest tests/test_a.py --import-mode=append", "not an allowlisted form"),
    ("python -m pip install x", "not an allowlisted form"),
    ("python -X importtime t.py", "not an allowlisted form"),
    ("bash run.sh", "not an allowlisted form"),
    ("python t.py 'a b'", "not an allowlisted form"),
]


@pytest.mark.parametrize("cmd,reason", DANGEROUS)
def test_sec_f3_dangerous_repro_requires_review(cmd, reason):
    sys.path.insert(0, str(REVIEW))
    import check_findings as cf
    r = cf.risks(cmd)
    assert r and any(reason in x for x in r), r


@pytest.mark.parametrize("cmd", [
    "python -m pytest tests/test_stamina.py",
    "python -m pytest -q tests/test_a.py::test_one tests/test_b.py::Cls::test_two",
    "pytest -x tests/test_a.py::test_one[case-1]",
    "python tools/repro.py --case 3",
    "py skills/x/scripts/y.py --json",
])
def test_sec_f3_allowlisted_forms_are_plain(cmd):
    sys.path.insert(0, str(REVIEW))
    import check_findings as cf
    assert cf.risks(cmd) == []


def test_sec_f3_cli_lists_every_bypass_command_as_requires_review(tmp_path):
    r = subprocess.run(["git", "init", "-q", "."], cwd=tmp_path, capture_output=True)
    assert r.returncode == 0
    (tmp_path / "spec.md").write_text("spec\n")
    (tmp_path / "c.diff").write_text("--- a/src/x.py\n+++ b/src/x.py\n")
    r = run(REVIEW / "review_packet.py", "--spec", "spec.md", "--diff", "c.diff", "--paths", "src", "--out", "p",
            "--author-provider", "anthropic", "--author-model", "m1", cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    sha = hashlib.sha256((tmp_path / "p" / "packet.json").read_bytes()).hexdigest()
    cmds = [c for c, _ in DANGEROUS[:12]]
    doc = {"schema": "skills.review-findings/v0", "packet_sha256": sha,
           "reviewer": {"provider": "openai", "model": "m", "context": "packet-only"},
           "findings": [{"id": f"F{i}", "title": "t", "severity": "low", "where": "x", "status": "unreproduced",
                         "repro": {"command": c, "expected": "e", "actual": "a"}} for i, c in enumerate(cmds, 1)]}
    (tmp_path / "f.json").write_text(json.dumps(doc))
    r = run(REVIEW / "check_findings.py", "f.json", "--packet", "p", "--reviewer-provider", "openai", "--json",
            cwd=tmp_path)
    out = json.loads(r.stdout)
    assert [x["verdict"] for x in out["repro_commands"]] == ["REQUIRES_REVIEW"] * len(cmds)


# ------------------------------------------------------------- F8: custom rules never READY

RULE = {"id": "R", "result": "pass", "severity": "error", "label": "REPORTED"}


def preflight_doc(rules_param):
    return {"schema": "tig.asset-result/v0", "status": "ok",
            "params": {"rules": rules_param, "rules_name": "roblox-import", "rules_version": "0.1.0"},
            "result": {"files": [{"input": {"path": "big.glb"}, "format": "glb", "rules": [RULE]}]}}


@pytest.mark.parametrize("rules_param,extra,code,verdict,builtin", [
    ("builtin:roblox-import.v0.json", [], 0, "READY_FOR_IMPORT_TEST", True),
    ("permissive-rules.json", [], 3, "CUSTOM_RULES", False),
    (None, [], 3, "CUSTOM_RULES", False),
    ("permissive-rules.json", ["--accept-custom-rules"], 0, "READY_WITH_CUSTOM_RULES", False),
])
def test_sec_f8_custom_rules_are_marked_and_never_ready(tmp_path, rules_param, extra, code, verdict, builtin):
    (tmp_path / "c.json").write_text(json.dumps(preflight_doc(rules_param)))
    r = run(PF, "c.json", "--json", *extra, cwd=tmp_path)
    out = json.loads(r.stdout)
    assert r.returncode == code and out["verdict"] == verdict
    assert out["rules"]["builtin"] is builtin and out["rules"]["param"] == rules_param


def test_sec_f8_custom_rules_failure_still_fix_first(tmp_path):
    doc = preflight_doc("permissive-rules.json")
    doc["result"]["files"][0]["rules"] = [dict(RULE, result="fail")]
    (tmp_path / "c.json").write_text(json.dumps(doc))
    assert run(PF, "c.json", cwd=tmp_path).returncode == 7


# ------------------------------------------------------------- F9: one place per folder

def inspect_side(d: Path, sha: dict, assets: list[str], parts: int = 10) -> None:
    d.mkdir()
    doc = lambda cmd, res: {"schema": "tig.inspect-result/v0", "command": cmd, "status": "ok",  # noqa: E731
                            "input": {"sha256": sha[cmd]}, "warnings": [], "result": res}
    (d / "stats.json").write_text(json.dumps(doc("stats", {"counts": {"parts_total": parts}, "flags": []})))
    (d / "assets.json").write_text(json.dumps(doc("assets", {"assets": [{"id": a} for a in assets]})))
    (d / "bounds.json").write_text(json.dumps(doc("bounds", {"bounds": {"size": [4, 1, 4]}})))


def test_sec_f9_mixed_folder_is_refused_not_silently_clean(tmp_path):
    A, B = "a" * 64, "b" * 64
    inspect_side(tmp_path / "b", {"stats": A, "assets": A, "bounds": A}, ["1"])
    # head's assets.json was made from the base place: the new asset 999 would be hidden
    inspect_side(tmp_path / "h", {"stats": B, "assets": A, "bounds": B}, ["1"])
    r = run(PD, "--base-dir", "b", "--head-dir", "h", "--json", cwd=tmp_path)
    out = json.loads(r.stdout)
    assert r.returncode == 2 and out["verdict"] == "MISMATCHED_INPUTS"
    assert any("assets.json" in m for m in out["mismatched"])


def test_sec_f9_consistent_folders_still_flag(tmp_path):
    A, B = "a" * 64, "b" * 64
    inspect_side(tmp_path / "b", {"stats": A, "assets": A, "bounds": A}, ["1"])
    inspect_side(tmp_path / "h", {"stats": B, "assets": B, "bounds": B}, ["1", "999"])
    r = run(PD, "--base-dir", "b", "--head-dir", "h", "--json", cwd=tmp_path)
    assert r.returncode == 7 and json.loads(r.stdout)["flags"][0]["id"] == "999"


def test_sec_f9_missing_hash_is_incomplete(tmp_path):
    A, B = "a" * 64, "b" * 64
    inspect_side(tmp_path / "b", {"stats": A, "assets": A, "bounds": A}, ["1"])
    inspect_side(tmp_path / "h", {"stats": B, "assets": None, "bounds": B}, ["1"])
    r = run(PD, "--base-dir", "b", "--head-dir", "h", "--json", cwd=tmp_path)
    assert r.returncode == 3 and json.loads(r.stdout)["verdict"] == "INCOMPLETE"


# ------------------------------------------------------------- quoting instruction

@pytest.mark.parametrize("skill", sorted(p.name for p in SK.iterdir() if (p / "SKILL.md").is_file()))
def test_every_skill_says_to_quote_path_placeholders(skill):
    text = (SK / skill / "SKILL.md").read_text(encoding="utf-8")
    assert "Quote every path placeholder" in text
