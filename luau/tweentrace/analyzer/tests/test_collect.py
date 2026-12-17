"""collect: log discovery, waiting for TTRACE-DONE, per-session extraction,
report files and the evidence-record draft. All logs here are synthetic."""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

from synth import Seg, Spec, encode_chunks, make_dump
from tweentrace_analyzer import collect as col

ANALYZER = Path(__file__).resolve().parent.parent
_ts = [0]


def stamp(text: str) -> str:
    """A log-style prefix: timestamp, clock, thread, level, channel."""
    _ts[0] += 1
    return f"2026-12-16T10:{_ts[0] // 60 % 60:02d}:{_ts[0] % 60:02d}.{_ts[0] % 1000:03d}Z,{_ts[0] * 0.01:.6f},6f0c,6 [FLog::Output] {text}"


NOISE = [
    "[FLog::StudioKeyEvents] key pressed",
    "Info: loading plugin manager",
    "Warning: something unrelated | with a pipe TTRACE without a header",
    "TTRACE-PROGRESS|broken",  # malformed control line: ignored
]


def session_lines(session, dumps, *, finished=True, fail_index=None, device="desktop-studio", groups="all", drop_chunk=None, repeat=False):
    """Lines the runner prints for one session (control lines + chunks)."""
    n = len(dumps) + (1 if fail_index is not None else 0)
    out = [f"TTRACE-START|{session}|{n}|{device}|{groups}"]
    total = 0
    i = 0
    for d in dumps:
        i += 1
        if fail_index is not None and i == fail_index:
            out.append(f"TTRACE-PROGRESS|{session}|{i}/{n}|easing.broken|failed|{session}-{i:03d}|0")
            i += 1
        chunks = encode_chunks(d, limit=400)
        if drop_chunk is not None and d["run"] == drop_chunk:
            chunks = chunks[:1] + chunks[2:]
            n_chunks = len(chunks) + 1
        else:
            n_chunks = len(chunks)
        for c in chunks:
            out.append(c)
            if repeat:
                out.append(c)
        out.append(f"TweenTrace: {d['meta']['scenario']} done")
        out.append(f"TTRACE-PROGRESS|{session}|{i}/{n}|{d['meta']['scenario']}|ok|{d['run']}|{n_chunks}")
        total += n_chunks
    if finished:
        out.append(f"TTRACE-DONE|{session}|{n}|{total}")
    return out


def as_studio_log(*groups_of_lines) -> str:
    lines = []
    for k, group in enumerate(groups_of_lines):
        for j, l in enumerate(group):
            lines.append(stamp(l))
            if j % 5 == 0:
                lines.append(stamp(NOISE[(j + k) % len(NOISE)]))
    return "\r\n".join(lines) + "\r\n"


def dumps_for(session, n=2, device="desktop-studio"):
    out = []
    for i in range(1, n + 1):
        spec = Spec(run=f"{session}-{i:03d}", session=session, scenario=f"durations.linear_{i}", device_class=device,
                    segs=[Seg(duration=0.4 + 0.1 * i)], frames=60)
        d, _ = make_dump(spec)
        if device != "desktop-studio":
            d["meta"]["touch_enabled"] = True
        out.append(d)
    return out


def run_cli(*args, timeout=60):
    p = subprocess.run([sys.executable, "-m", "tweentrace_analyzer", *args], cwd=ANALYZER, capture_output=True, timeout=timeout)
    return p.returncode, p.stdout.decode("utf-8"), p.stderr.decode("utf-8")


# ------------------------------------------------------------- library level

def test_default_log_dir_per_platform(tmp_path):
    assert col.default_log_dir("win32", {"LOCALAPPDATA": str(tmp_path)}) == tmp_path / "Roblox" / "logs"
    assert col.default_log_dir("win32", {}) is None
    assert col.default_log_dir("darwin", {}, home=tmp_path) == tmp_path / "Library" / "Logs" / "Roblox"
    assert col.default_log_dir("linux", {}) is None


def test_newest_log_first_and_since_filter(tmp_path):
    old, new, other = tmp_path / "a_Studio.log", tmp_path / "b_Studio.log", tmp_path / "notes.json"
    for p in (old, new, other):
        p.write_text("x", encoding="utf-8")
    now = time.time()
    os.utime(old, (now - 100, now - 100))
    os.utime(new, (now, now))
    assert col.candidate_logs(tmp_path, None) == [new, old]
    assert col.candidate_logs(tmp_path, now - 10) == [new]
    with pytest.raises(col.CollectError):
        col.candidate_logs(tmp_path / "missing", None)


def test_two_sessions_in_one_log_are_kept_apart(tmp_path, criteria):
    a, b = dumps_for("aaa111", 2), dumps_for("bbb222", 3)
    log = tmp_path / "studio.log"
    log.write_text(as_studio_log(session_lines("aaa111", a), session_lines("bbb222", b)), encoding="utf-8")
    newest = col.pick_session([log], None)
    assert newest.session == "bbb222"  # default: the newest session
    dumps, problems = col.decode_session(newest)
    assert sorted(dumps) == ["bbb222-001", "bbb222-002", "bbb222-003"] and problems == []
    first = col.pick_session([log], "aaa111")
    dumps_a, problems_a = col.decode_session(first)
    assert sorted(dumps_a) == ["aaa111-001", "aaa111-002"] and problems_a == []


def test_wait_times_out_without_done_and_returns_last_seen(tmp_path):
    log = tmp_path / "studio.log"
    log.write_text(as_studio_log(session_lines("ccc333", dumps_for("ccc333", 1), finished=False)), encoding="utf-8")
    t = [0.0]
    sleeps = []

    def sleep(s):
        sleeps.append(s)
        t[0] += s

    sess, finished = col.wait_for_session(lambda: [log], None, timeout=5.0, poll=1.0, sleep=sleep, clock=lambda: t[0])
    assert sess.session == "ccc333" and finished is False
    assert len(sleeps) == 5  # polled until the deadline, no longer


def test_wait_sees_done_written_later(tmp_path):
    log = tmp_path / "studio.log"
    lines = session_lines("ddd444", dumps_for("ddd444", 1))
    log.write_text(as_studio_log(lines[:-1]), encoding="utf-8")
    t = [0.0]

    def sleep(s):  # the runner finishes while the collector waits
        t[0] += s
        with log.open("a", encoding="utf-8") as f:
            f.write(stamp(lines[-1]) + "\r\n")

    sess, finished = col.wait_for_session(lambda: [log], None, timeout=60.0, poll=1.0, sleep=sleep, clock=lambda: t[0])
    assert finished and sess.done["n"] == 1


def test_repeated_identical_lines_are_not_damage_but_conflicts_are(tmp_path):
    d = dumps_for("eee555", 1)
    log = tmp_path / "studio.log"
    log.write_text(as_studio_log(session_lines("eee555", d, repeat=True)), encoding="utf-8")
    sess = col.pick_session([log], None)
    dumps, problems = col.decode_session(sess)
    assert list(dumps) == ["eee555-001"] and problems == []
    assert sess.repeated_chunks > 0
    # a different payload under the same chunk number is still refused
    lines = session_lines("eee555", d)
    bad = lines[1].replace("|1/", "|1/", 1)
    m = re.match(r"(TTRACE\|[^|]+\|1/[0-9]+\|)(.)", bad)
    swapped = m.group(1) + ("x" if m.group(2) != "x" else "y") + bad[m.end():]
    log.write_text(as_studio_log(lines[:2] + [swapped] + lines[2:]), encoding="utf-8")
    dumps, problems = col.decode_session(col.pick_session([log], None))
    assert dumps == {} and problems[0]["reason"] == "DUPLICATE_CHUNK"


# ------------------------------------------------------------------- CLI

def test_collect_end_to_end_writes_report_summary_and_draft(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    older = logs / "0.1_older_Studio.log"
    older.write_text(as_studio_log(session_lines("old000", dumps_for("old000", 1))), encoding="utf-8")
    os.utime(older, (time.time() - 3600, time.time() - 3600))
    (logs / "1.2_newest_Studio.log").write_text(as_studio_log(session_lines("fff666", dumps_for("fff666", 3))), encoding="utf-8")
    out = tmp_path / "rapport été"
    code, stdout, err = run_cli("collect", "--log-dir", str(logs), "--out", str(out), "--timeout", "5", "--poll", "0.2", "--json")
    assert code == 0, err
    env = json.loads(stdout)
    assert env["command"] == "collect" and env["status"] == "ok" and env["finished"] is True
    assert env["session"]["session"] == "fff666"
    files = sorted(p.name for p in out.iterdir())
    assert files == sorted(["tweentrace-fff666-chunks.txt", "tweentrace-fff666-report.json", "tweentrace-fff666-summary.md", "tweentrace-fff666-evidence-draft.json"])
    report = json.loads((out / "tweentrace-fff666-report.json").read_text(encoding="utf-8"))
    assert report["result"]["runs"] == 3 and report["problems"] == []
    assert {w["name"] for w in report["worst"]} >= {"start_error", "end_error"}
    md = (out / "tweentrace-fff666-summary.md").read_text(encoding="utf-8")
    assert "# TweenTrace session fff666" in md and "durations.linear_3" in md
    # the extract alone is enough to redo the analysis with `analyze`
    code2, out2, err2 = run_cli("analyze", str(out / "tweentrace-fff666-chunks.txt"), "--json")
    assert code2 == 0, err2
    assert json.loads(out2)["result"]["runs"] == 3
    # evidence draft: only record fields, the right labels, hashes that match
    draft = json.loads((out / "tweentrace-fff666-evidence-draft.json").read_text(encoding="utf-8"))
    allowed = {"schema", "record_id", "created_at", "claim", "status", "evidence_label", "device", "build", "artifacts", "receipts",
               "approver", "live", "supersedes", "superseded_by", "outdated_reason", "notes"}
    assert set(draft) <= allowed and "record_id" not in draft and draft["notes"].startswith("DRAFT")
    assert draft["schema"] == "tig.evidence-record/v0" and draft["status"] == "experimental"
    assert (draft["device"]["class"], draft["evidence_label"]) == ("desktop", "PLAYED")
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", draft["created_at"])
    import hashlib
    for a in draft["artifacts"]:
        assert "/" not in a["path"] and "\\" not in a["path"] and ":" not in a["path"]
        assert hashlib.sha256((out / a["path"]).read_bytes()).hexdigest() == a["sha256"]
    rc = draft["receipts"][0]
    assert rc["exit_code"] == 0 and rc["argv"][0] == "tig-tweentrace"
    # no machine path in any written file
    for p in out.iterdir():
        text = p.read_text(encoding="utf-8")
        assert str(tmp_path) not in text and str(logs) not in text, p.name


def test_collect_refuses_to_overwrite(tmp_path):
    log = tmp_path / "s.log"
    log.write_text(as_studio_log(session_lines("ggg777", dumps_for("ggg777", 1))), encoding="utf-8")
    out = tmp_path / "out"
    assert run_cli("collect", "--log", str(log), "--out", str(out), "--timeout", "2")[0] == 0
    code, stdout, _ = run_cli("collect", "--log", str(log), "--out", str(out), "--timeout", "2", "--json")
    assert code == 2 and json.loads(stdout)["code"] == "OUTPUT_EXISTS"
    assert run_cli("collect", "--log", str(log), "--out", str(out), "--timeout", "2", "--overwrite")[0] == 0


def test_unfinished_run_is_partial_after_timeout(tmp_path):
    log = tmp_path / "s.log"
    log.write_text(as_studio_log(session_lines("hhh888", dumps_for("hhh888", 2), finished=False)), encoding="utf-8")
    out = tmp_path / "out"
    t0 = time.monotonic()
    code, stdout, _ = run_cli("collect", "--log", str(log), "--out", str(out), "--timeout", "1", "--poll", "0.2", "--json")
    assert time.monotonic() - t0 < 30
    assert code == 3
    env = json.loads(stdout)
    assert env["status"] == "partial" and env["finished"] is False
    assert any(p["code"] == "NOT_FINISHED" for p in env["problems"])
    report = json.loads((out / "tweentrace-hhh888-report.json").read_text(encoding="utf-8"))
    assert report["result"]["runs"] == 2  # what did finish is still analyzed


def test_no_session_at_all_is_input_no_stream(tmp_path):
    log = tmp_path / "s.log"
    log.write_text("\n".join(stamp(n) for n in NOISE) + "\n", encoding="utf-8")
    code, stdout, _ = run_cli("collect", "--log", str(log), "--out", str(tmp_path / "out"), "--timeout", "0.5", "--poll", "0.1", "--json")
    assert code == 2
    e = json.loads(stdout)
    assert e["code"] == "INPUT_NO_STREAM" and e["details"]["reason"] == "TIMEOUT"
    assert not (tmp_path / "out").exists()


def test_failed_scenario_and_missing_chunk_are_reported(tmp_path):
    d = dumps_for("iii999", 2)
    log = tmp_path / "s.log"
    log.write_text(as_studio_log(session_lines("iii999", d, fail_index=2, drop_chunk="iii999-001")), encoding="utf-8")
    code, stdout, _ = run_cli("collect", "--log", str(log), "--out", str(tmp_path / "o"), "--timeout", "2", "--json")
    assert code == 3
    env = json.loads(stdout)
    codes = {p["code"] for p in env["problems"]}
    assert {"SCENARIO_FAILED", "RUN_UNREADABLE"} <= codes
    report = json.loads((tmp_path / "o" / "tweentrace-iii999-report.json").read_text(encoding="utf-8"))
    assert report["result"]["runs"] == 1  # the good run survives the broken one


def test_emulator_session_draft_labels(tmp_path):
    log = tmp_path / "s.log"
    log.write_text(as_studio_log(session_lines("jjj000", dumps_for("jjj000", 1, device="emulator"), device="emulator", groups="representative")), encoding="utf-8")
    code, stdout, err = run_cli("collect", "--log", str(log), "--out", str(tmp_path / "o"), "--timeout", "2", "--json")
    assert code == 0, err
    draft = json.loads((tmp_path / "o" / "tweentrace-jjj000-evidence-draft.json").read_text(encoding="utf-8"))
    assert (draft["device"]["class"], draft["evidence_label"]) == ("emulator", "EMULATOR")


def test_collect_argument_errors(tmp_path):
    code, stdout, _ = run_cli("collect", "--out", str(tmp_path), "--session", "bad id", "--log", "x", "--json")
    assert code == 2 and json.loads(stdout)["code"] == "ARGUMENT_INVALID"
    code, stdout, _ = run_cli("collect", "--log", "a", "--log-dir", "b", "--out", str(tmp_path), "--json")
    assert code == 2 and json.loads(stdout)["code"] == "ARGUMENT_INVALID"
    code, stdout, _ = run_cli("collect", "--log", str(tmp_path), "--out", str(tmp_path / "o"), "--json")
    assert code == 2 and json.loads(stdout)["code"] == "INPUT_NOT_A_FILE"
