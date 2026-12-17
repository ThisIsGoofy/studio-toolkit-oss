"""Tests for the CameraLease kit output parser (stdlib + pytest)."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

import clease_parse as cp

HERE = os.path.dirname(os.path.abspath(__file__))
PARSER = os.path.join(os.path.dirname(HERE), "clease_parse.py")
KIT_ROOT = os.path.dirname(os.path.dirname(HERE))  # luau/camera-lease

ALL = ["complete", "skip", "preempt", "busy", "timeout", "double_acquire",
       "gui_disabled", "gui_removed", "respawn", "camera_replaced", "destroyed"]
NEW_V3 = ["queued_interrupt", "respawn_held_timeout", "respawn_twice", "timeout_during_respawn",
          "competing_writer", "preempt_during_respawn", "release_no_character"]
V3_RUN_ORDER = ALL[:10] + NEW_V3 + ["destroyed"]   # kit 0.3.0 runs "destroyed" last


def session_lines(session="s1", verdicts=None, done=True, prefix="", suffix=""):
    verdicts = verdicts or {}
    out = [f"{prefix}CLEASE|_start|INFO|session={session} kit=0.1.0 cases={','.join(ALL)}{suffix}"]
    passed = failed = 0
    for c in ALL:
        v = verdicts.get(c, "PASS")
        if v is None:
            continue
        passed += v == "PASS"
        failed += v == "FAIL"
        out.append(f"{prefix}CLEASE|{c}|{v}|before=type=Enum.CameraType.Custom fov=70 x={c}{suffix}")
    if done:
        out.append(f"{prefix}CLEASE|_done|INFO|session={session} passed={passed} failed={failed}{suffix}")
    return out


def run_cli(tmp_path, text, *args, name="out.txt"):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    r = subprocess.run([sys.executable, PARSER, str(p), "--json", *args],
                       capture_output=True, text=True, encoding="utf-8", cwd=tmp_path)
    return r, (json.loads(r.stdout) if r.stdout.strip() else None)


def test_all_pass_matrix(tmp_path):
    r, env = run_cli(tmp_path, "\n".join(session_lines()) + "\n")
    assert r.returncode == 0, r.stderr
    assert env["schema"] == "tig.cameralease-matrix/v0"
    assert env["status"] == "ok"
    res = env["result"]
    assert res["all_passed"] is True
    assert [c["case"] for c in res["cases"]] == ALL
    assert {row["end_path"]: row["status"] for row in res["spec_end_paths"]} == {
        p: "PASS" for p in cp.SPEC_END_PATHS}
    assert env["input"]["size"] > 0 and len(env["input"]["sha256"]) == 64


def test_fail_row_reported_not_hidden(tmp_path):
    r, env = run_cli(tmp_path, "\n".join(session_lines(verdicts={"gui_removed": "FAIL"})))
    assert r.returncode == 0
    res = env["result"]
    assert res["all_passed"] is False
    assert res["counts"]["fail"] == 1
    gui = {row["end_path"]: row["status"] for row in res["spec_end_paths"]}["gui_close"]
    assert gui == "FAIL"


def test_missing_case_is_partial(tmp_path):
    r, env = run_cli(tmp_path, "\n".join(session_lines(verdicts={"respawn": None})))
    assert r.returncode == 3
    assert env["status"] == "partial"
    assert env["result"]["missing"] == ["respawn"]
    rows = {c["case"]: c["status"] for c in env["result"]["cases"]}
    assert rows["respawn"] == "MISSING"
    assert env["result"]["all_passed"] is False


def test_missing_done_line_is_partial(tmp_path):
    r, env = run_cli(tmp_path, "\n".join(session_lines(done=False)))
    assert r.returncode == 3
    assert any(w["code"] == "NO_DONE_LINE" for w in env["warnings"])
    assert env["result"]["all_passed"] is False


def test_spec_paths_required_even_if_not_announced(tmp_path):
    lines = ["CLEASE|_start|INFO|session=x kit=0.1.0 cases=complete",
             "CLEASE|complete|PASS|ok", "CLEASE|_done|INFO|session=x passed=1 failed=0"]
    r, env = run_cli(tmp_path, "\n".join(lines))
    assert r.returncode == 3
    assert set(env["result"]["missing"]) == {"skip", "preempt", "respawn", "timeout",
                                             "double_acquire", "gui_disabled", "gui_removed"}


def test_output_window_prefix_and_context_suffix(tmp_path):
    lines = session_lines(prefix="10:41:07.512  ", suffix="  -  Client - CameraLeaseKitRunner:212")
    r, env = run_cli(tmp_path, "\r\n".join(lines))
    assert r.returncode == 0
    d = env["result"]["cases"][0]["details"]
    assert d.endswith("x=complete"), d


def test_studio_log_prefix(tmp_path):
    lines = session_lines(prefix="2026-12-16T10:00:00.123Z,12.5,1a2b,6 [FLog::Output] ")
    noise = ["2026-12-16T10:00:00.000Z,1.0,1a2b,6 [FLog::Output] something else", ""]
    r, env = run_cli(tmp_path, "\n".join(noise + lines + noise))
    # Security fix F1: a log file cannot say which script printed a line, so the rows are
    # parsed (prefix recognised) but the result is unauthenticated: partial, never all_passed.
    assert r.returncode == 3
    assert env["status"] == "partial"
    assert [c["case"] for c in env["result"]["cases"]] == ALL
    assert env["result"]["counts"]["pass"] == len(ALL)
    assert env["result"]["all_passed"] is False
    assert env["result"]["source_authenticated"] is False
    assert any(w["code"] == "UNAUTHENTICATED_SOURCE" for w in env["warnings"])


def test_last_session_wins(tmp_path):
    first = session_lines(session="old", verdicts={"skip": "FAIL"})
    second = session_lines(session="new")
    r, env = run_cli(tmp_path, "\n".join(first + second))
    # The matrix rows are still the last session's ...
    assert env["result"]["session"] == "new"
    assert any(w["code"] == "MULTIPLE_SESSIONS" for w in env["warnings"])
    # ... but (security fix F1) the earlier session's FAIL is never hidden.
    assert r.returncode == 3
    assert env["status"] == "partial"
    assert env["result"]["all_passed"] is False
    assert any(w["code"] == "EARLIER_SESSION_FAILED" for w in env["warnings"])


def test_duplicate_case_fail_wins(tmp_path):
    lines = session_lines()
    lines.insert(2, "CLEASE|complete|FAIL|second report")
    r, env = run_cli(tmp_path, "\n".join(lines))
    rows = {c["case"]: c for c in env["result"]["cases"]}
    assert rows["complete"]["status"] == "FAIL"
    assert rows["complete"]["count"] == 2
    assert any(w["code"] == "DUPLICATE_CASE" for w in env["warnings"])


def test_malformed_lines_are_counted_and_partial(tmp_path):
    lines = session_lines() + ["CLEASE|complete|MAYBE|x", "CLEASE|bad case|PASS|x", "CLEASE|only"]
    r, env = run_cli(tmp_path, "\n".join(lines))
    assert r.returncode == 3
    w = {w["code"]: w["count"] for w in env["warnings"]}
    assert w["MALFORMED_LINE"] == 3


def test_empty_input(tmp_path):
    r, env = run_cli(tmp_path, "no kit lines here\n")
    assert r.returncode == 0
    assert env["status"] == "empty"
    assert env["result"]["cases"] == []
    r2, env2 = run_cli(tmp_path, "nothing\n", "--fail-empty", name="e2.txt")
    assert r2.returncode == 5
    r3, _ = run_cli(tmp_path, "", name="e3.txt")
    assert r3.returncode == 0


def test_missing_and_directory_input(tmp_path):
    r = subprocess.run([sys.executable, PARSER, str(tmp_path / "nope.txt"), "--json"],
                       capture_output=True, text=True)
    assert r.returncode == 2
    err = json.loads(r.stdout)
    assert err["schema"] == "tig.error/v0" and err["code"] == "INPUT_NOT_FOUND"
    r = subprocess.run([sys.executable, PARSER, str(tmp_path), "--json"], capture_output=True, text=True)
    assert r.returncode == 2
    assert json.loads(r.stdout)["code"] == "INPUT_NOT_A_FILE"


def test_bad_arguments_json(tmp_path):
    r = subprocess.run([sys.executable, PARSER, "--json", "--bogus"], capture_output=True, text=True)
    assert r.returncode == 2
    assert json.loads(r.stdout)["code"] == "ARGUMENT_INVALID"
    assert "usage" in r.stderr.lower()


def test_help_works():
    r = subprocess.run([sys.executable, PARSER, "--help"], capture_output=True, text=True)
    assert r.returncode == 0 and "CameraLease" in r.stdout


def test_out_file_safety(tmp_path):
    (tmp_path / "in.txt").write_text("\n".join(session_lines()), encoding="utf-8")
    base = [sys.executable, PARSER, "in.txt", "--json"]
    for bad in ["../x.json", "C:/x.json", "/x.json"]:
        r = subprocess.run(base + ["--out", bad], capture_output=True, text=True, cwd=tmp_path)
        assert r.returncode == 2, bad
        assert json.loads(r.stdout)["code"] == "OUTPUT_UNSAFE"
    r = subprocess.run(base + ["--out", "res/m.json"], capture_output=True, text=True, cwd=tmp_path)
    assert r.returncode == 0
    assert json.loads((tmp_path / "res" / "m.json").read_text(encoding="utf-8"))["status"] == "ok"
    r = subprocess.run(base + ["--out", "res/m.json"], capture_output=True, text=True, cwd=tmp_path)
    assert r.returncode == 2 and json.loads(r.stdout)["code"] == "OUTPUT_EXISTS"
    r = subprocess.run(base + ["--out", "res/m.json", "--overwrite"], capture_output=True, text=True, cwd=tmp_path)
    assert r.returncode == 0


def test_non_utf8_and_huge_noise(tmp_path):
    p = tmp_path / "log.txt"
    with open(p, "wb") as f:
        f.write(b"\xff\xfe junk \x80\n" * 1000)
        f.write(("\n".join(session_lines()) + "\n").encode("utf-8"))
        f.write(b"x" * 100000 + b"\n")
    r = subprocess.run([sys.executable, PARSER, str(p), "--json"], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0
    assert json.loads(r.stdout)["result"]["all_passed"] is True


def test_human_output(tmp_path):
    p = tmp_path / "o.txt"
    p.write_text("\n".join(session_lines(verdicts={"timeout": "FAIL"})), encoding="utf-8")
    r = subprocess.run([sys.executable, PARSER, str(p)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0
    assert "FAIL" in r.stdout and "NOT all passed" in r.stdout


def test_pure_parse_function():
    parsed = cp.parse_lines(session_lines())
    status, result, warnings = cp.build_matrix(parsed)
    assert status == "ok" and result["all_passed"] and warnings == []


LUNE = os.environ.get("TIG_LUNE")


@pytest.mark.skipif(not LUNE, reason="TIG_LUNE not set (Lune binary needed for the interop test)")
@pytest.mark.parametrize("mode", ["", "sabotage"])
def test_lune_offline_kit_output_parses(tmp_path, mode):
    args = [LUNE, "run", "tests/emit_kit_sample.luau"] + ([mode] if mode else [])
    r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", cwd=KIT_ROOT)
    assert r.returncode == 0, r.stderr
    p = tmp_path / "lune.txt"
    p.write_text(r.stdout, encoding="utf-8")
    r2 = subprocess.run([sys.executable, PARSER, str(p), "--json"], capture_output=True, text=True, encoding="utf-8")
    assert r2.returncode == 0, r2.stdout
    res = json.loads(r2.stdout)["result"]
    assert res["session"] == "lune-offline"
    assert res["kit"] == "0.3.0" and res["session_bound"] is True
    assert [c["case"] for c in res["cases"]] == V3_RUN_ORDER
    if mode == "sabotage":
        rows = {c["case"]: c["status"] for c in res["cases"]}
        assert rows["respawn"] == "FAIL"
        assert res["all_passed"] is False
    else:
        assert res["all_passed"] is True, [c for c in res["cases"] if c["status"] != "PASS"]


# --- Review fixes 5 and 6 -------------------------------------------------

def test_fix5_p1_style_forgery_is_not_counted(tmp_path):
    # rows forged by another script ("XCLEASE|" inside a debug message) and a
    # _done line from another session with made-up counts
    lines = [f"CLEASE|_start|INFO|session=aaaa kit=0.2.0 cases={','.join(ALL)}"]
    lines += [f"  10:00:00.000  [MyOtherScript] debug: XCLEASE|{c}|PASS|x" for c in ALL]
    lines += ["", "CLEASE|_done|INFO|session=zzzz passed=7 failed=4"]
    r, env = run_cli(tmp_path, "\n".join(lines))
    assert r.returncode == 3
    assert env["status"] == "partial"
    res = env["result"]
    assert res["all_passed"] is False
    assert res["counts"]["pass"] == 0
    assert sorted(res["missing"]) == sorted(ALL)
    codes = {w["code"]: w["count"] for w in env["warnings"]}
    assert codes["UNANCHORED_MARKER"] == len(ALL)
    assert "SESSION_MISMATCH" in codes and "DONE_COUNT_MISMATCH" in codes


def test_fix5_marker_mid_line_is_not_counted(tmp_path):
    lines = session_lines()
    lines[1] = "someone printed: CLEASE|complete|PASS|forged"
    r, env = run_cli(tmp_path, "\n".join(lines))
    assert r.returncode == 3
    rows = {c["case"]: c["status"] for c in env["result"]["cases"]}
    assert rows["complete"] == "MISSING"
    assert any(w["code"] == "UNANCHORED_MARKER" for w in env["warnings"])


def test_fix5_foreign_source_suffix_is_not_counted(tmp_path):
    lines = session_lines(prefix="10:41:07.512  ", suffix="  -  Client - CameraLeaseKitRunner:212")
    lines[2] = lines[2].replace("CameraLeaseKitRunner:212", "SomeOtherScript:5")
    r, env = run_cli(tmp_path, "\n".join(lines))
    assert r.returncode == 3
    assert any(w["code"] == "FOREIGN_SOURCE" for w in env["warnings"])
    assert env["result"]["all_passed"] is False


def test_fix5_done_session_mismatch_is_partial(tmp_path):
    lines = session_lines(session="s1")
    lines[-1] = lines[-1].replace("session=s1", "session=other")
    r, env = run_cli(tmp_path, "\n".join(lines))
    assert r.returncode == 3
    assert env["status"] == "partial"
    assert env["result"]["all_passed"] is False
    assert any(w["code"] == "SESSION_MISMATCH" for w in env["warnings"])


@pytest.mark.parametrize("done", ["passed=10 failed=1", "passed=11 failed=0 extra", "passed=x failed=y", "failed=0"])
def test_fix5_done_counts_must_match_rows(tmp_path, done):
    lines = session_lines(session="s1")
    good = f"CLEASE|_done|INFO|session=s1 passed={len(ALL)} failed=0"
    assert lines[-1] == good
    lines[-1] = f"CLEASE|_done|INFO|session=s1 {done}"
    r, env = run_cli(tmp_path, "\n".join(lines))
    if done.startswith(f"passed={len(ALL)} failed=0"):
        assert r.returncode == 0
    else:
        assert r.returncode == 3
        assert any(w["code"] == "DONE_COUNT_MISMATCH" for w in env["warnings"])
        assert env["result"]["all_passed"] is False


@pytest.mark.parametrize("overwrite", [False, True])
def test_fix6_out_existing_directory_is_unsafe(tmp_path, overwrite):
    (tmp_path / "in.txt").write_text("\n".join(session_lines()), encoding="utf-8")
    (tmp_path / "outdir").mkdir()
    args = [sys.executable, PARSER, "in.txt", "--json", "--out", "outdir"] + (["--overwrite"] if overwrite else [])
    r = subprocess.run(args, capture_output=True, text=True, cwd=tmp_path)
    assert r.returncode == 2, r.stdout + r.stderr
    err = json.loads(r.stdout)
    assert err["code"] == "OUTPUT_UNSAFE" and err["exit_code"] == 2


def test_fix6_unwritable_out_parent_is_exit_2(tmp_path):
    (tmp_path / "in.txt").write_text("\n".join(session_lines()), encoding="utf-8")
    (tmp_path / "afile").write_text("x", encoding="utf-8")
    r = subprocess.run([sys.executable, PARSER, "in.txt", "--json", "--out", "afile/m.json"],
                       capture_output=True, text=True, cwd=tmp_path)
    assert r.returncode == 2, r.stdout + r.stderr
    assert json.loads(r.stdout)["code"] == "OUTPUT_UNSAFE"


# --- Security fixes F1 (several sessions, log-file identity) and F6 (--out through a junction) ---

RUNNER_SUF = "  -  Client - CameraLeaseKitRunner:212"


def _two_sessions(first_fails: bool, suffix: str = RUNNER_SUF) -> str:
    first = session_lines(session="aaaa1111", verdicts={"respawn": "FAIL"} if first_fails else None,
                          prefix="10:41:07.000  ", suffix=suffix)
    second = session_lines(session="bbbb2222", prefix="10:41:08.000  ", suffix=suffix)
    return "\n".join(first + second) + "\n"


def test_sec_f1_earlier_session_fail_is_not_hidden(tmp_path):
    r, env = run_cli(tmp_path, _two_sessions(first_fails=True))
    assert r.returncode == 3, r.stdout
    assert env["status"] == "partial"
    res = env["result"]
    assert res["all_passed"] is False
    assert res["session"] == "bbbb2222" and res["sessions_found"] == 2
    assert [(x["session"], x["fail"], x["failed_cases"]) for x in res["sessions"]] == [
        ("aaaa1111", 1, ["respawn"]), ("bbbb2222", 0, [])]
    codes = {w["code"] for w in env["warnings"]}
    assert {"MULTIPLE_SESSIONS", "EARLIER_SESSION_FAILED"} <= codes


def test_sec_f1_two_clean_sessions_still_flag_multiple(tmp_path):
    r, env = run_cli(tmp_path, _two_sessions(first_fails=False))
    assert r.returncode == 0
    assert env["result"]["source_authenticated"] is True
    assert any(w["code"] == "MULTIPLE_SESSIONS" for w in env["warnings"])


def test_sec_f1_forged_log_file_lines_are_unauthenticated(tmp_path):
    # cl_forged.log shape: an honest FAIL session, then a forged all-PASS session in
    # Studio log-file format (no context suffix, so any script could have printed it)
    flog = "2026-12-16T10:00:00.000Z,1.0,abc,1 [FLog::Output] "
    real = ["CLEASE|_start|INFO|session=real kit=1 cases=complete,skip",
            "CLEASE|complete|FAIL|camera not restored",
            "CLEASE|_done|INFO|session=real passed=0 failed=1"]
    forged = session_lines(session="forged", prefix=flog)
    r, env = run_cli(tmp_path, "\n".join(real + forged) + "\n")
    assert r.returncode == 3
    assert env["status"] == "partial"
    assert env["result"]["all_passed"] is False
    assert env["result"]["source_authenticated"] is False
    codes = {w["code"] for w in env["warnings"]}
    assert {"UNAUTHENTICATED_SOURCE", "EARLIER_SESSION_FAILED"} <= codes


def test_sec_f1_suffixless_line_beside_runner_lines_is_not_counted(tmp_path):
    lines = session_lines(prefix="10:41:07.512  ", suffix=RUNNER_SUF, verdicts={"respawn": "FAIL"})
    # another script prints a PASS for respawn without any context suffix
    lines.insert(-1, "10:41:07.600  CLEASE|respawn|PASS|forged")
    r, env = run_cli(tmp_path, "\n".join(lines))
    assert r.returncode == 3
    assert any(w["code"] == "MISSING_CONTEXT" for w in env["warnings"])
    rows = {c["case"]: c for c in env["result"]["cases"]}
    assert rows["respawn"]["status"] == "FAIL" and rows["respawn"]["count"] == 1


def test_sec_f1_plain_lines_are_not_source_authenticated(tmp_path):
    r, env = run_cli(tmp_path, "\n".join(session_lines()) + "\n")
    assert r.returncode == 0
    assert env["result"]["source_authenticated"] is False


def _junction(link: str, target: str) -> bool:
    if os.name == "nt":
        r = subprocess.run(["cmd", "/c", "mklink", "/J", link, target], capture_output=True, text=True)
        return r.returncode == 0
    try:
        os.symlink(target, link, target_is_directory=True)
        return True
    except OSError:
        return False


def test_sec_f6_out_through_junction_mid_path_is_refused(tmp_path):
    work = tmp_path / "work"
    outside = tmp_path / "outside"
    work.mkdir()
    outside.mkdir()
    if not _junction(str(work / "j"), str(outside)):
        pytest.skip("cannot create a junction/symlink here")
    log = work / "in.txt"
    log.write_text("\n".join(session_lines()) + "\n", encoding="utf-8")
    for out in (os.path.join("j", "escaped.json"), os.path.join("j", "sub", "escaped.json")):
        r = subprocess.run([sys.executable, PARSER, "in.txt", "--json", "--out", out],
                           capture_output=True, text=True, encoding="utf-8", cwd=work)
        assert r.returncode == 2, r.stdout
        assert json.loads(r.stdout)["code"] == "OUTPUT_UNSAFE"
    assert list(outside.iterdir()) == []
    # a normal relative --out inside the working dir still works
    r = subprocess.run([sys.executable, PARSER, "in.txt", "--json", "--out", os.path.join("res", "m.json")],
                       capture_output=True, text=True, encoding="utf-8", cwd=work)
    assert r.returncode == 0 and (work / "res" / "m.json").is_file()


# --- Real Studio run 2026-12-16 (Studio 0.751): [FLog::CreatorOutput] log lines ---
# Reduced fixture from the first desktop Studio log (kit 0.2.0): the kit's lines plus a few neighbours
# (details shortened; the log prints the character as LocalCharacter, no usernames).

def _creator_log(respawn="FAIL", prefix_kind="Info [FLog::CreatorOutput]"):
    ts = "2026-12-16T18:36:29.421Z,38.421803,13ec0,6"
    p = f"{ts},{prefix_kind} " if prefix_kind.startswith("Info") else f"{ts} {prefix_kind} "
    rows = [(c, respawn if c == "respawn" else "PASS") for c in ALL]
    out = [
        f"{ts},Info [FLog::AutoSaveDelayOnUserInputLog] No user input within the last 5000 ms.",
        "2026-12-16T18:36:29.346Z,38.346733,14f0c,12 [DFLog::HttpTraceError] Connection timed out",
        f"{p}CameraLeaseKit: session e6286356 starting (studio)",
        f"{p}CLEASE|_start|INFO|session=e6286356 kit=0.2.0 cases={','.join(ALL)}",
    ]
    out += [f"{p}CLEASE|{c}|{v}|before=type=Enum.CameraType.Custom subject=LocalCharacter.Humanoid fov=70"
            for c, v in rows]
    npass = sum(v == "PASS" for _, v in rows)
    out += [f"{p}CLEASE|_done|INFO|session=e6286356 passed={npass} failed={len(rows) - npass}",
            f"{p}CameraLeaseKit: session e6286356 finished: {npass} passed, {len(rows) - npass} failed",
            "2026-12-16T18:36:29.849Z,38.849209,15958,6 [DFLog::NamedMutex] NamedMutex(name:InstallerInfo.log)"]
    return "\n".join(out) + "\n"


def test_real_run_creatoroutput_lines_are_parsed_and_fail_surfaces(tmp_path):
    r, env = run_cli(tmp_path, _creator_log(respawn="FAIL"), name="clease-studio.log")
    assert env["result"]["sessions_found"] == 1
    assert env["result"]["session"] == "e6286356"
    rows = {c["case"]: c["status"] for c in env["result"]["cases"]}
    assert rows["respawn"] == "FAIL" and len(rows) == len(ALL)
    assert not any(w["code"] == "UNANCHORED_MARKER" for w in env["warnings"])
    # same strictness as [FLog::Output]: a log file is never a pass
    assert r.returncode == 3 and env["status"] == "partial"
    assert env["result"]["source_authenticated"] is False
    assert env["result"]["all_passed"] is False


def test_real_run_creatoroutput_all_pass_is_still_unauthenticated(tmp_path):
    r, env = run_cli(tmp_path, _creator_log(respawn="PASS"), name="clease-studio.log")
    assert r.returncode == 3
    assert env["result"]["counts"]["pass"] == len(ALL)
    assert env["result"]["all_passed"] is False
    assert any(w["code"] == "UNAUTHENTICATED_SOURCE" for w in env["warnings"])


def test_real_run_unrecognised_markers_are_partial_not_empty(tmp_path):
    # the pre-fix outcome: markers present, none counted -> was "empty", exit 0, "NOT all passed"
    text = _creator_log().replace("[FLog::CreatorOutput]", "[FLog::SomeFutureChannel]")
    r, env = run_cli(tmp_path, text, name="clease-studio.log")
    assert r.returncode == 3, r.stdout
    assert env["status"] == "partial"
    assert {"UNANCHORED_MARKER", "NO_COUNTED_LINES"} <= {w["code"] for w in env["warnings"]}
    h = subprocess.run([sys.executable, PARSER, "clease-studio.log"], capture_output=True, text=True,
                       encoding="utf-8", cwd=tmp_path)
    assert h.returncode == 3 and "NOTHING MEASURED" in h.stdout and "NOT all passed" not in h.stdout


def test_truly_empty_follows_contracts_exit_codes(tmp_path):
    r, env = run_cli(tmp_path, "no kit output here\n")
    assert env["status"] == "empty" and r.returncode == 0      # CONTRACTS §3: empty is 0 ...
    r, env = run_cli(tmp_path, "no kit output here\n", "--fail-empty")
    assert env["status"] == "empty" and r.returncode == 5      # ... and 5 with --fail-empty


# --- clease-respawn: kit 0.3.0 case list (versioned) and the session nonce ---

NONCE = "0123456789abcdef0123456789abcdef"
RUNNER_SUFFIX = "  -  Client - CameraLeaseKitRunner:212"


def v3_lines(session="1a2b3c4d", nonce=NONCE, verdicts=None, prefix="", suffix="", cases=None,
             runner="CameraLeaseKitRunner", line_nonce=None):
    verdicts = verdicts or {}
    cases = cases if cases is not None else V3_RUN_ORDER
    out = [f"{prefix}CLEASE|_start|INFO|nonce={nonce} session={session} kit=0.3.0 runner={runner} "
           f"cases={','.join(cases)}{suffix}"]
    passed = failed = 0
    for c in cases:
        v = verdicts.get(c, "PASS")
        if v is None:
            continue
        passed += v == "PASS"
        failed += v == "FAIL"
        n = (line_nonce or {}).get(c, nonce)
        out.append(f"{prefix}CLEASE|{c}|{v}|nonce={n} before=type=Enum.CameraType.Custom fov=70 x={c}{suffix}")
    out.append(f"{prefix}CLEASE|_done|INFO|nonce={nonce} session={session} passed={passed} failed={failed}{suffix}")
    return out


def test_kit_case_lists_are_versioned():
    assert cp.KIT_CASES["0.2.0"] == ALL
    assert cp.KIT_CASES["0.3.0"] == ALL + NEW_V3
    assert "0.3.0" in cp.NONCE_KITS and "0.2.0" not in cp.NONCE_KITS


def test_v3_runner_output_is_ok_bound_and_authenticated(tmp_path):
    r, env = run_cli(tmp_path, "\n".join(v3_lines(prefix="10:41:07.512  ", suffix=RUNNER_SUFFIX)) + "\n")
    assert r.returncode == 0, env["warnings"]
    res = env["result"]
    assert res["all_passed"] is True and res["source_authenticated"] is True
    assert res["session_bound"] is True and res["runner_named"] is True and res["nonce_required"] is True
    assert res["kit_cases"] == ALL + NEW_V3
    assert [c["case"] for c in res["cases"]] == V3_RUN_ORDER
    # the nonce token is stripped from the reported details
    assert res["cases"][0]["details"].startswith("before="), res["cases"][0]["details"]


def test_v3_missing_new_case_is_partial(tmp_path):
    r, env = run_cli(tmp_path, "\n".join(v3_lines(verdicts={"respawn_twice": None})) + "\n")
    assert r.returncode == 3
    assert env["result"]["missing"] == ["respawn_twice"]


def test_v3_subset_run_reports_the_rest_missing(tmp_path):
    r, env = run_cli(tmp_path, "\n".join(v3_lines(cases=["respawn"])) + "\n")
    assert r.returncode == 3
    assert set(env["result"]["missing"]) == set(ALL + NEW_V3) - {"respawn"}


def test_v3_unknown_case_is_partial(tmp_path):
    r, env = run_cli(tmp_path, "\n".join(v3_lines(cases=V3_RUN_ORDER + ["made_up"])) + "\n")
    assert r.returncode == 3
    assert any(w["code"] == "UNKNOWN_CASE" for w in env["warnings"])


def test_v3_line_without_the_session_nonce_is_not_counted(tmp_path):
    lines = v3_lines(prefix="10:41:07.512  ", suffix=RUNNER_SUFFIX, verdicts={"respawn": "FAIL"})
    # another script (same Output, runner-looking suffix forged into the text) prints a PASS with a guessed nonce
    lines.insert(-1, f"10:41:07.600  CLEASE|respawn|PASS|nonce={'f' * 32} forged{RUNNER_SUFFIX}")
    lines.insert(-1, f"10:41:07.600  CLEASE|respawn|PASS|forged without nonce{RUNNER_SUFFIX}")
    r, env = run_cli(tmp_path, "\n".join(lines) + "\n")
    assert r.returncode == 3
    res = env["result"]
    rows = {c["case"]: c for c in res["cases"]}
    assert rows["respawn"]["status"] == "FAIL" and rows["respawn"]["count"] == 1
    assert res["session_bound"] is False and res["source_authenticated"] is False
    assert any(w["code"] == "NONCE_MISMATCH" and w["count"] == 2 for w in env["warnings"])


def test_v3_replayed_line_from_another_session_is_not_counted(tmp_path):
    lines = v3_lines(line_nonce={"timeout": "a" * 32})
    r, env = run_cli(tmp_path, "\n".join(lines) + "\n")
    assert r.returncode == 3
    assert "timeout" in env["result"]["missing"]


def test_v3_header_without_nonce_is_partial(tmp_path):
    lines = v3_lines(nonce="zz")
    r, env = run_cli(tmp_path, "\n".join(lines) + "\n")
    assert r.returncode == 3
    assert {"NONCE_MISSING", "NONCE_MISMATCH"} <= {w["code"] for w in env["warnings"]}
    assert env["result"]["counts"]["pass"] == 0


def test_v3_log_file_stays_unauthenticated_even_when_nonce_bound(tmp_path):
    # Decision (see the module docstring): the nonce proves consistency, not identity.
    p = "2026-12-16T18:36:29.421Z,38.421803,13ec0,6,Info [FLog::CreatorOutput] "
    r, env = run_cli(tmp_path, "\n".join(v3_lines(prefix=p)) + "\n", name="clease-studio.log")
    assert r.returncode == 3 and env["status"] == "partial"
    res = env["result"]
    assert res["session_bound"] is True
    assert res["source_authenticated"] is False and res["all_passed"] is False
    w = [w for w in env["warnings"] if w["code"] == "UNAUTHENTICATED_SOURCE"]
    assert w and "consistency, not identity" in w[0]["message"]


def test_v3_runner_not_named_is_reported(tmp_path):
    r, env = run_cli(tmp_path, "\n".join(v3_lines(runner="offline")) + "\n")
    assert r.returncode == 0
    assert env["result"]["runner_named"] is False
    assert any(w["code"] == "RUNNER_NOT_NAMED" for w in env["warnings"])


def test_v2_real_log_still_parses_with_its_own_case_list(tmp_path):
    r, env = run_cli(tmp_path, _creator_log(respawn="FAIL"), name="clease-studio.log")
    res = env["result"]
    assert res["kit_cases"] == ALL and res["nonce_required"] is False and res["session_bound"] is False
    assert res["missing"] == []
    assert {c["case"]: c["status"] for c in res["cases"]}["respawn"] == "FAIL"
