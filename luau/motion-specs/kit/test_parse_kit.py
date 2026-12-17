"""Tests for kit/parse_kit.py (stdlib unittest; also runs under pytest).

    python -m unittest kit/test_parse_kit.py        (from luau/motion-specs)
"""

from __future__ import annotations

import io
import json
import os
import re
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import parse_kit as pk  # noqa: E402

LOGP = "2026-12-16T10:00:00.123Z,12.500000,6f0c,6 [FLog::CreatorOutput] "


def session_lines(session="ab12cd34", prefix="", verdicts=None, done=True, human=True, skip=()):
    verdicts = verdicts or {}
    out = [f"{prefix}MotionSpecsKit: session {session} starting (studio)",
           f"{prefix}MSKIT|_start|INFO|session={session} kit=0.1.0 motion=0.0.0 engine=0.751.0.7510123 cases={','.join(pk.KIT_CASES)}"]
    passed = failed = 0
    for c in pk.KIT_CASES:
        if c in skip:
            continue
        v = verdicts.get(c, "PASS")
        if c == "delayed_start_value":
            obs = "delay_end" if v == "PASS" else "play"
            out.append(f"{prefix}MSKIT|{c}|INFO|observed={obs} write_at=0.050 samples=39")
            details = f"observed={obs}" + ("" if v == "PASS" else f" problems=observed={obs}: Motion's chained steps assume the start value is read when the delay ends")
        elif c == "tween_conflict_chain":
            details = "plain_at=0.033 reason=interrupted final=0,200,0,100 final_owner=motion_step2"
        else:
            details = "reason=completed" + ("" if v == "PASS" else " problems=handle finished interrupted, expected completed")
        out.append(f"{prefix}MSKIT|{c}|{v}|{details}")
        if v == "PASS":
            passed += 1
        else:
            failed += 1
    if done:
        out.append(f"{prefix}MSKIT|_done|INFO|session={session} passed={passed} failed={failed}")
    if human:
        out.append(f"{prefix}MotionSpecsKit: session {session} finished: {passed} passed, {failed} failed")
    return out


def run(lines):
    return pk.evaluate(pk.parse_lines(lines))


class ParseTests(unittest.TestCase):
    def test_complete_plain_output(self):
        r = run(session_lines())
        self.assertEqual(r["status"], "complete")
        self.assertEqual(r["exit_code"], 0)
        self.assertTrue(r["all_passed"])
        self.assertEqual((r["passed"], r["failed"]), (6, 0))
        self.assertEqual(r["findings"]["delayed_start_value_read_at"], "delay_end")
        self.assertEqual(r["findings"]["tween_conflict_chain_final_owner"], "motion_step2")
        self.assertEqual(r["engine"], "0.751.0.7510123")

    def test_studio_0751_creator_output_prefix(self):
        noise = [LOGP.replace("CreatorOutput", "StudioKeyEvents") + "key pressed", "",
                 "2026-12-16T10:00:00.000Z,1.0,6f0c,6 [FLog::Output] something else"]
        r = run(noise + session_lines(prefix=LOGP) + noise)
        self.assertEqual(r["status"], "complete", r["reasons"])
        self.assertEqual(r["session"], "ab12cd34")

    def test_legacy_output_prefix_and_timestamp(self):
        r = run(session_lines(prefix="2026-12-16T10:00:00.1Z,1.5,ab,6 [FLog::Output] "))
        self.assertEqual(r["status"], "complete")
        r2 = run(session_lines(prefix="10:41:07.512  "))
        self.assertEqual(r2["status"], "complete")

    def test_lines_logged_twice_count_once(self):
        doubled = []
        for line in session_lines(prefix=LOGP):
            doubled.append(line)
            doubled.append(line.replace("[FLog::CreatorOutput]", "[FLog::Output]"))
        r = run(doubled)
        self.assertEqual(r["status"], "complete", r["reasons"])
        self.assertEqual(r["passed"], 6)

    def test_fail_rows_keep_exit_zero_and_problems(self):
        r = run(session_lines(verdicts={"delayed_start_value": "FAIL", "completion": "FAIL"}))
        self.assertEqual(r["exit_code"], 0)
        self.assertFalse(r["all_passed"])
        self.assertEqual(r["failed"], 2)
        self.assertEqual(r["findings"]["delayed_start_value_read_at"], "play")
        row = {x["case"]: x for x in r["rows"]}["completion"]
        self.assertEqual(row["verdict"], "FAIL")
        self.assertEqual(row["problems"], "handle finished interrupted, expected completed")
        self.assertEqual(row["fields"], {"reason": "completed"})

    def test_empty_without_header(self):
        r = run(["nothing here", LOGP + "hello"])
        self.assertEqual((r["status"], r["exit_code"]), ("empty", 5))
        # kit lines with no header are not counted: still empty
        r2 = run([line for line in session_lines() if "_start" not in line])
        self.assertEqual((r2["status"], r2["exit_code"]), ("empty", 5))
        self.assertIn("NO_SESSION_HEADER", [w["code"] for w in r2["warnings"]])

    def test_missing_case_is_partial(self):
        r = run(session_lines(skip=("completion",), done=False, human=False))
        self.assertEqual((r["status"], r["exit_code"]), ("partial", 3))
        self.assertTrue(any("completion" in x for x in r["reasons"]))
        self.assertTrue(any("_done" in x for x in r["reasons"]))
        self.assertEqual({x["case"]: x["verdict"] for x in r["rows"]}["completion"], "MISSING")

    def test_done_counts_must_match(self):
        lines = session_lines()
        lines = [re.sub(r"passed=6 failed=0", "passed=5 failed=1", x) for x in lines]
        r = run(lines)
        self.assertEqual(r["exit_code"], 3)

    def test_human_line_counts_must_match(self):
        lines = [x.replace("finished: 6 passed", "finished: 4 passed") for x in session_lines()]
        self.assertEqual(run(lines)["exit_code"], 3)

    def test_last_session_wins(self):
        r = run(session_lines(session="old11111", verdicts={"completion": "FAIL"}) + session_lines(session="new22222"))
        self.assertEqual(r["session"], "new22222")
        self.assertEqual(r["sessions_in_input"], 2)
        self.assertTrue(r["all_passed"])
        # a newer, cut session makes the result partial (never falls back to the old one)
        r2 = run(session_lines(session="old11111") + session_lines(session="new22222", skip=("completion",), done=False))
        self.assertEqual((r2["session"], r2["exit_code"]), ("new22222", 3))

    def test_unanchored_and_foreign_lines_do_not_count(self):
        lines = session_lines(skip=("completion",))
        lines.insert(3, "Script error: blah MSKIT|completion|PASS|reason=completed")
        lines.insert(3, "MSKIT|completion|PASS|reason=completed - Client - SomethingElse:12")
        r = run(lines)
        self.assertEqual(r["exit_code"], 3)
        codes = {w["code"] for w in r["warnings"]}
        self.assertIn("UNANCHORED_MARKER", codes)
        self.assertIn("FOREIGN_SOURCE", codes)

    def test_context_suffix_naming_the_runner_counts(self):
        lines = [x + " - Client - MotionSpecsKitRunner:140" if "MSKIT|" in x else x for x in session_lines(prefix="10:41:07.512  ")]
        self.assertEqual(run(lines)["status"], "complete")

    def test_conflicting_duplicate_is_partial_and_fail_wins(self):
        lines = session_lines()
        lines.insert(4, "MSKIT|tween_conflict|FAIL|problems=x")
        r = run(lines)
        self.assertEqual(r["exit_code"], 3)
        self.assertEqual({x["case"]: x["verdict"] for x in r["rows"]}["tween_conflict"], "FAIL")

    def test_malformed_line_in_session_is_partial(self):
        lines = session_lines()
        lines.insert(3, "MSKIT|tween_conflict|MAYBE|x")
        self.assertEqual(run(lines)["exit_code"], 3)

    def test_split_details(self):
        kv, problems = pk.split_details("a=1 b=x,y problems=one thing; two=2 things")
        self.assertEqual(kv, {"a": "1", "b": "x,y"})
        self.assertEqual(problems, "one thing; two=2 things")
        self.assertEqual(pk.split_details("problems=only"), ({}, "only"))

    def test_kit_cases_match_runner_core(self):
        src = open(os.path.join(HERE, "RunnerCore.luau"), encoding="utf-8").read()
        block = re.search(r"RunnerCore\.CASES = \{(.*?)\}", src, re.S).group(1)
        self.assertEqual(re.findall(r'"([a-z_]+)"', block), pk.KIT_CASES)


@unittest.skipUnless(os.environ.get("TIG_LUNE"), "TIG_LUNE is not set")
class EndToEndTests(unittest.TestCase):
    """The real RunnerCore (simulated engine) -> Studio-style log -> parser."""

    def emit(self, *args):
        import subprocess
        pkg = os.path.dirname(HERE)
        r = subprocess.run([os.environ["TIG_LUNE"], "run", "tests/test_kit_emit.luau", *args],
                           cwd=pkg, capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.splitlines()

    def test_runner_lines_parse_complete(self):
        r = run(self.emit())
        self.assertEqual(r["status"], "complete", r["reasons"])
        self.assertTrue(r["all_passed"])
        self.assertEqual(r["findings"]["delayed_start_value_read_at"], "delay_end")
        self.assertEqual(r["engine"], "0.751.0.7510000")

    def test_runner_lines_with_a_failing_engine(self):
        r = run(self.emit("play"))
        self.assertEqual(r["status"], "complete", r["reasons"])
        self.assertFalse(r["all_passed"])
        self.assertEqual(r["findings"]["delayed_start_value_read_at"], "play")
        row = {x["case"]: x for x in r["rows"]}["delayed_start_value"]
        self.assertEqual(row["verdict"], "FAIL")
        self.assertIn("observed=play", row["problems"])


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, lines, mtime=None):
        p = os.path.join(self.dir, name)
        with open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines) + "\n")
        if mtime is not None:
            os.utime(p, (mtime, mtime))
        return p

    def main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = pk.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_file_json_and_out(self):
        p = self.write("run.log", session_lines(prefix=LOGP))
        outp = os.path.join(self.dir, "r.json")
        code, out, _ = self.main(p, "--json", "--out", outp)
        self.assertEqual(code, 0)
        doc = json.loads(out)
        self.assertEqual(doc["schema"], pk.SCHEMA)
        self.assertEqual(len(doc["source"]["sha256"]), 64)
        self.assertEqual(json.load(open(outp, encoding="utf-8"))["result"]["status"], "complete")
        code2, _, err = self.main(p, "--out", outp)
        self.assertEqual(code2, 2)
        self.assertIn("--overwrite", err)
        self.assertEqual(self.main(p, "--out", outp, "--overwrite")[0], 0)

    def test_latest_picks_newest_studio_last_log(self):
        now = time.time()
        self.write("0.751_20261216T100000Z_Studio_AAAA_last.log", session_lines(session="older000"), now - 100)
        self.write("0.751_20261216T110000Z_Studio_BBBB_last.log", session_lines(session="newer000", prefix=LOGP), now)
        self.write("0.751_20261216T120000Z_Player_CCCC_last.log", ["noise"], now + 100)
        code, out, _ = self.main("--latest", "--logs-dir", self.dir)
        self.assertEqual(code, 0)
        self.assertIn("newer000", out)
        self.assertIn("BBBB", out)

    def test_exit_codes(self):
        empty = self.write("empty.log", ["no kit here"])
        self.assertEqual(self.main(empty)[0], 5)
        partial = self.write("partial.log", session_lines(skip=("completion",)))
        self.assertEqual(self.main(partial)[0], 3)
        self.assertEqual(self.main(os.path.join(self.dir, "nope.log"))[0], 2)
        self.assertEqual(self.main()[0], 2)
        self.assertEqual(self.main(empty, "--latest")[0], 2)
        self.assertEqual(self.main("--latest", "--logs-dir", os.path.join(self.dir, "missing"))[0], 2)
        self.assertEqual(self.main(empty, "--bogus")[0], 2)


if __name__ == "__main__":
    unittest.main()
