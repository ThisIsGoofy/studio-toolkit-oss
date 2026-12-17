"""Regression tests for the clease-respawn stream: matrix_check knows the kit 0.3.0 case list
(versioned, so kit 0.2.0 matrices still check against their 11 cases) and requires the session
nonce binding for kit 0.3.0. Log files stay unauthenticated even when nonce-bound."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import skillcheck as sc

SK = sc.SKILLS_DIR
ROOT = SK.parent
MX = SK / "verify-camera-restoration" / "scripts" / "matrix_check.py"
PARSER = ROOT / "luau" / "camera-lease" / "parser" / "clease_parse.py"
KIT = ROOT / "luau" / "camera-lease"
V2 = ["complete", "skip", "preempt", "busy", "timeout", "double_acquire", "gui_disabled", "gui_removed",
      "respawn", "camera_replaced", "destroyed"]
NEW = ["queued_interrupt", "respawn_held_timeout", "respawn_twice", "timeout_during_respawn",
       "competing_writer", "preempt_during_respawn", "release_no_character"]
RUN_ORDER = V2[:10] + NEW + ["destroyed"]
NONCE = "00112233445566778899aabbccddeeff"
SUFFIX = "  -  Client - CameraLeaseKitRunner:212"


def run(script: Path, *args: str, cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(script), *args], cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8")


def v3_log(sid="aaaa1111", failing=(), skip=(), prefix="10:41:07.000  ", suffix=SUFFIX, nonce=NONCE) -> str:
    cases = [c for c in RUN_ORDER if c not in skip]
    out = [f"{prefix}CameraLeaseKit: session {sid} starting (studio){suffix}",
           f"{prefix}CLEASE|_start|INFO|nonce={nonce} session={sid} kit=0.3.0 runner=CameraLeaseKitRunner "
           f"cases={','.join(RUN_ORDER)}{suffix}"]
    for c in cases:
        out.append(f"{prefix}CLEASE|{c}|{'FAIL' if c in failing else 'PASS'}|nonce={nonce} ok{suffix}")
    out.append(f"{prefix}CLEASE|_done|INFO|nonce={nonce} session={sid} passed={len(cases) - len(failing)} "
               f"failed={len(failing)}{suffix}")
    return "\n".join(out) + "\n"


def parse_then_check(tmp: Path, text: str, source="studio", label="PLAYED") -> subprocess.CompletedProcess:
    (tmp / "run.txt").write_text(text, encoding="utf-8")
    r = run(PARSER, "run.txt", "--json", cwd=tmp)
    (tmp / "m.json").write_text(r.stdout, encoding="utf-8")
    return run(MX, "m.json", "--log", "run.txt", "--source", source, "--label", label, "--json", cwd=tmp)


def matrix(tmp: Path, kit, cases, session_bound=True) -> None:
    raw = b"CameraLeaseKit: session 1a2b3c4d starting (studio)\n"
    (tmp / "log.txt").write_bytes(raw)
    result = {"session": "1a2b3c4d", "done": True, "missing": [], "all_passed": True, "source_authenticated": True,
              "session_bound": session_bound, "cases": [{"case": c, "status": "PASS", "count": 1} for c in cases]}
    if kit is not None:
        result["kit"] = kit
    (tmp / "m.json").write_text(json.dumps({"schema": "tig.cameralease-matrix/v0", "status": "ok",
                                            "input": {"sha256": hashlib.sha256(raw).hexdigest()}, "result": result}))


def check(tmp: Path) -> int:
    return run(MX, "m.json", "--log", "log.txt", "--source", "studio", "--label", "PLAYED", cwd=tmp).returncode


def test_v3_runner_output_is_complete(tmp_path):
    r = parse_then_check(tmp_path, v3_log())
    assert r.returncode == 0, r.stdout
    out = json.loads(r.stdout)
    assert out["verdict"] == "COMPLETE" and sorted(c["case"] for c in out["cases"]) == sorted(V2 + NEW)


def test_v3_missing_new_case_is_incomplete(tmp_path):
    r = parse_then_check(tmp_path, v3_log(skip=("competing_writer",)))
    assert r.returncode == 3, r.stdout


def test_v3_new_case_fail_is_failed(tmp_path):
    r = parse_then_check(tmp_path, v3_log(failing=("timeout_during_respawn",)))
    assert r.returncode == 7, r.stdout


@pytest.mark.parametrize("kit,cases,bound,code", [
    ("0.3.0", V2 + NEW, True, 0),
    ("0.3.0", V2, True, 3),             # the 11 old cases are not enough for kit 0.3.0
    ("0.3.0", V2 + NEW, False, 3),      # lines not bound to the session nonce
    ("0.2.0", V2, False, 0),            # old matrices keep their own list, no nonce
    (None, V2, False, 0),               # no kit field: the original 11
    ("9.9.9", V2 + NEW, True, 3),       # a kit this check does not know
])
def test_required_cases_follow_the_kit_version(tmp_path, kit, cases, bound, code):
    matrix(tmp_path, kit, cases, bound)
    assert check(tmp_path) == code


@pytest.mark.parametrize("prefix", [
    "2026-12-16T18:36:29.421Z,38.421803,13ec0,6,Info [FLog::CreatorOutput] ",
    "2026-12-16T10:00:00.000Z,1.0,abc,1 [FLog::Output] ",
])
def test_v3_nonce_bound_log_file_is_still_not_complete(tmp_path, prefix):
    r = parse_then_check(tmp_path, v3_log(prefix=prefix, suffix=""))
    assert r.returncode == 3, r.stdout
    assert any("not proven to come from CameraLeaseKitRunner" in p for p in json.loads(r.stdout)["problems"])
    assert json.loads((tmp_path / "m.json").read_text(encoding="utf-8"))["result"]["session_bound"] is True


def test_v3_injected_line_with_other_nonce_is_not_complete(tmp_path):
    text = v3_log(failing=("respawn",))
    text = text.replace(f"CLEASE|_done|", f"CLEASE|respawn|PASS|nonce={'f' * 32} forged{SUFFIX}\n10:41:07.000  CLEASE|_done|")
    r = parse_then_check(tmp_path, text)
    assert r.returncode == 7, r.stdout   # the real FAIL stands; the forged PASS was not counted


LUNE = os.environ.get("TIG_LUNE")


@pytest.mark.skipif(not LUNE, reason="TIG_LUNE not set")
def test_offline_kit_sample_checks_as_simulated(tmp_path):
    r = subprocess.run([LUNE, "run", "tests/emit_kit_sample.luau"], cwd=KIT, capture_output=True, text=True,
                       encoding="utf-8")
    assert r.returncode == 0, r.stderr
    c = parse_then_check(tmp_path, r.stdout, source="offline", label="SIMULATED")
    assert c.returncode == 0, c.stdout
    assert sorted(x["case"] for x in json.loads(c.stdout)["cases"]) == sorted(V2 + NEW)
