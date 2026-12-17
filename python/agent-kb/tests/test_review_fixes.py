"""Regression tests for the independent review of Stream H (one section per defect number)."""
from __future__ import annotations

import ast
import json
import os
import re
import stat
import sys
import time
from pathlib import Path

import pytest

from conftest import FAKE_AGENT, SRC, clean_kb, note, write

from agent_kb import bench, doctor, frontmatter, install, kb as kbmod, lint, markdown, runner

TODAY = "2026-12-16"
PY = sys.executable
windows_only = pytest.mark.skipif(os.name != "nt", reason="cmd.exe batch-file handling is Windows only")


def q(s) -> str:
    return f'"{s}"'


def fast(fn, *args, limit: float = 2.0):
    t0 = time.perf_counter()
    out = fn(*args)
    dt = time.perf_counter() - t0
    assert dt < limit, f"{getattr(fn, '__name__', fn)} took {dt:.2f} s"
    return out


# --- 1. Windows batch shims ---------------------------------------------------------------------

def _queries(tmp: Path, text: str) -> Path:
    return write(tmp / "queries.json", json.dumps([{"id": 1, "query": text, "relevant": ["START_HERE.md"]}]))


@windows_only
def test_fix01_bench_refuses_batch_engine(tmp_path, run_cli, monkeypatch):
    kb = clean_kb(tmp_path / "kb")
    marker = tmp_path / "ENGINE_RAN"
    eng = write(tmp_path / "engine.cmd", f"@echo off\r\necho ran> \"{marker}\"\r\necho START_HERE.md\r\n")
    evil = 'a" & whoami & echo INJECTED_COMMAND_RAN & rem "'
    qs = _queries(tmp_path, evil)
    cmd = f"{q(eng)} {{query}} {{k}}"
    r = run_cli("bench", kb, "--queries", qs, "--engine", "command", "--engine-cmd", cmd, "--json")
    assert r.code == 2 and r.obj["code"] == "ARGUMENT_INVALID" and "--allow-batch-shim" in r.obj["message"]
    assert not marker.exists()
    # Allowed shim, but the query holds cmd.exe metacharacters: still refused, nothing runs.
    r = run_cli("bench", kb, "--queries", qs, "--engine", "command", "--engine-cmd", cmd, "--allow-batch-shim",
                "--json")
    assert r.code == 2 and r.obj["code"] == "ARGUMENT_INVALID" and '"&"' in r.obj["message"].replace("'", '"')
    assert not marker.exists()
    # Allowed shim with plain text: runs.
    qs = _queries(tmp_path, "plain words")
    r = run_cli("bench", kb, "--queries", qs, "--engine", "command", "--engine-cmd", cmd, "--allow-batch-shim",
                "--json")
    assert r.code == 0 and r.obj["result"]["queries"][0]["retrieved"] == ["START_HERE.md"] and marker.exists()


@windows_only
def test_fix01_batch_found_through_pathext_and_cmd_exe(tmp_path, monkeypatch):
    d = tmp_path / "bin"
    write(d / "myengine.cmd", "@echo off\r\n")
    monkeypatch.setenv("PATH", str(d) + os.pathsep + os.environ.get("PATH", ""))
    assert runner.is_batch_program("myengine")
    assert runner.is_batch_program("cmd") and runner.is_batch_program("C:/Windows/System32/CMD.EXE")
    assert runner.is_batch_program(str(d / "x.BAT"))
    assert not runner.is_batch_program(PY)
    with pytest.raises(Exception) as ei:
        runner.check_batch(["myengine", "x"], allow_batch_shim=False, what="t")
    assert ei.value.exit_code == 2
    for bad in ('a"b', "a&b", "a|b", "a<b", "a>b", "a^b", "%PATH%", "a!b", "a\nb", "a\rb"):
        with pytest.raises(Exception):
            runner.check_batch(["myengine", bad], allow_batch_shim=True, what="t")
    runner.check_batch(["myengine", "plain text/with-path_1.md"], allow_batch_shim=True, what="t")


@windows_only
def test_fix01_doctor_batch_agent_prompt_file(tmp_path, run_cli):
    kb = clean_kb(tmp_path / "kb")
    agent = write(tmp_path / "agent.cmd", '@echo off\r\ntype "%~1"\r\necho.\r\necho SOURCE: topics/alpha.md\r\n')
    qs = write(tmp_path / "q.json", json.dumps([{"id": "t", "question": "UNIQUEQUESTIONTOKEN",
                                                 "expect": {"note": "topics/alpha.md"}}]))
    # {prompt}: refused without the flag, and with it (the prompt has newlines), never silently truncated.
    r = run_cli("doctor", kb, "--agent-cmd", f"{q(agent)} {{prompt}}", "--questions", qs, "--yes", "--json")
    assert r.code == 2 and "--allow-batch-shim" in r.obj["message"]
    r = run_cli("doctor", kb, "--agent-cmd", f"{q(agent)} {{prompt}}", "--questions", qs, "--yes",
                "--allow-batch-shim", "--json")
    assert r.code == 2 and r.obj["code"] == "ARGUMENT_INVALID" and "file placeholder" in r.obj["message"]
    # {prompt_file}: the whole multi-line prompt arrives.
    r = run_cli("doctor", kb, "--agent-cmd", f"{q(agent)} {{prompt_file}}", "--questions", qs, "--yes",
                "--allow-batch-shim", "--json")
    assert r.code == 0, r.out
    row = r.obj["result"]["questions"][0]
    assert row["outcome"] == "found" and r.obj["result"]["prompt_via"] == "file"
    assert "UNIQUEQUESTIONTOKEN" in row["answer_excerpt"] and "SOURCE: followed by" in row["answer_excerpt"]


def test_fix01_prompt_file_placeholder_any_os(tmp_path, run_cli):
    kb = clean_kb(tmp_path / "kb")
    write(kb / "topics" / "alpha.md", note("Alpha", "pomegranate\n"))
    agent = write(tmp_path / "agent.py", "import sys\nt = open(sys.argv[1], encoding='utf-8').read()\n"
                                         "print('GOT ' + str(t.count(chr(10))) + ' newlines')\n"
                                         "print('SOURCE: topics/alpha.md' if 'pomegranate' in t else 'SOURCE: none')\n")
    qs = write(tmp_path / "q.json", json.dumps([{"id": 1, "question": "where is pomegranate?",
                                                 "expect": {"note": "topics/alpha.md"}}]))
    r = run_cli("doctor", kb, "--agent-cmd", f"{q(PY)} {q(agent)} {{prompt_file}}", "--questions", qs, "--yes",
                "--json")
    assert r.code == 0 and r.obj["result"]["questions"][0]["outcome"] == "found"
    assert "GOT 2 newlines" in r.obj["result"]["questions"][0]["answer_excerpt"]
    import tempfile

    assert not list(Path(tempfile.gettempdir()).glob("tig-kb-prompt-*"))  # the prompt folder is removed


# --- 2 and 3. Linear-time parsing; regex audit ---------------------------------------------------

MB = 1_000_000


def test_fix02_heading_hostile_line_linear():
    line = "# a" + " " * MB + "b"
    assert fast(markdown.heading_text, line) == "a" + " " * MB + "b"
    assert fast(markdown.heading_text, "#" * 6 + " x" + " #" * (MB // 2)) is not None
    assert markdown.heading_text("## Title ##") == "Title"
    assert markdown.heading_text("#5 not a heading") is None
    assert markdown.heading_text("####### seven") is None
    assert markdown.heading_text("    # indented code") is None
    assert markdown.heading_text("# C# ##") == "C#"


def test_fix02_heading_hostile_note_bench(tmp_path, run_cli):
    kb = tmp_path / "kb"
    write(kb / "n.md", "# a" + " " * MB + "b\n")
    qs = write(tmp_path / "q.json", json.dumps([{"id": 1, "query": "a", "relevant": ["n.md"]}]))
    t0 = time.perf_counter()
    r = run_cli("bench", kb, "--queries", qs, "--json")
    assert time.perf_counter() - t0 < 2.0
    assert r.code == 0 and r.obj["result"]["queries"][0]["retrieved"] == ["n.md"]


def test_fix03_unclosed_links_linear(tmp_path, run_cli):
    line = "[a](bbbbbbbbbb" * (MB // 14)
    assert fast(markdown.inline_link_targets, line) == []
    kb = clean_kb(tmp_path / "kb")
    write(kb / "topics" / "beta.md", note("Beta", line + "\n[home](../START_HERE.md)\n", reviewed="2026-12-01"))
    t0 = time.perf_counter()
    r = run_cli("lint", kb, "--today", TODAY, "--json")
    assert time.perf_counter() - t0 < 2.0
    assert r.code == 0, r.obj["result"]["findings"][:3]


HOSTILE = {
    # every regex left in the package, with an input built to trigger backtracking if it could
    "frontmatter.KEY_RE": lambda: frontmatter.KEY_RE.match("a" * MB + "!"),
    "kb.SCHEME_RE": lambda: kbmod.SCHEME_RE.match("a" * MB),
    "kb.safe_relpath drive regex": lambda: kbmod.safe_relpath("a" * 1000),
    "lint.DATE_RE": lambda: lint.DATE_RE.match("1" * MB),
    "lint.EVIDENCE_ID_RE": lambda: lint.EVIDENCE_ID_RE.match("a" * MB),
    "lint._positive_int": lambda: lint._positive_int("1" * MB),
    "install.MARKER_RE": lambda: install.MARKER_RE.match("a" * MB),
    "install.SAFE_TEXT_RE": lambda: install.SAFE_TEXT_RE.match("a" * MB + "`"),
    "doctor.INSTRUCTION_NAME_RE": lambda: doctor.INSTRUCTION_NAME_RE.match("a" * MB),
    "doctor split and drive regex": lambda: doctor.cited_notes("SOURCE: " + "a," * (MB // 2),
                                                               kbmod.Kb(".", kbmod.KbConfig(), {}, [], []), "."),
    "bench.TOKEN_RE": lambda: bench.tokenize("ab " * (MB // 3)),
    "bench drive regex": lambda: bench.parse_engine_output("C:" + "a" * MB, "."),
    "runner.PLACEHOLDER_RE": lambda: runner.fill(["{" + "a" * 31] * 1 + ["{aaaa" * (MB // 5)], {"a": "x"}),
    "markdown code spans": lambda: markdown.remove_code_spans("`a``b```c" * (MB // 9)),
    "markdown comments": lambda: markdown.strip_html_comments("<!-- " * (MB // 5)),
    "markdown ref definition": lambda: markdown.reference_definition_target("[" + "a" * MB),
    "markdown brackets": lambda: markdown.inline_link_targets("[" * MB + "](" + "(" * 1000),
    "markdown nested parens": lambda: markdown.inline_link_targets("[a](" + "(" * MB),
    "install.scan_markers": lambda: install.scan_markers("x" * MB + "\n" + "```\n" * 1000, "kb"),
    "frontmatter list": lambda: frontmatter._split_flow_list("'a'," * (MB // 4)),
    "frontmatter comment": lambda: frontmatter._strip_comment("'" + "a #" * (MB // 3)),
    "install backup suffix": lambda: install.BACKUP_SUFFIX_RE.fullmatch(".tig-kb-backup-" + "1" * MB + "T"),
}


@pytest.mark.parametrize("name", sorted(HOSTILE))
def test_fix03_regex_audit_hostile_inputs(name):
    fast(HOSTILE[name])


def test_fix03_regex_inventory_is_audited():
    """Every regular expression in the package must be in the audited list above; a new one fails this
    test until it gets its own hostile-input case."""
    audited = {
        "frontmatter.py": 1, "kb.py": 2, "lint.py": 3, "install.py": 3, "doctor.py": 3, "bench.py": 2,
        "runner.py": 1, "markdown.py": 0, "cli.py": 0, "_contracts.py": 0, "__init__.py": 0, "__main__.py": 0,
        "_netpath.py": 0,  # network audit: string checks only, no regular expression
    }
    found = {}
    for path in sorted((SRC / "agent_kb").glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        n = 0
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and \
                    isinstance(node.func.value, ast.Name) and node.func.value.id == "re" and \
                    node.func.attr in ("compile", "match", "search", "fullmatch", "sub", "split", "findall",
                                       "finditer"):
                n += 1
        found[path.name] = n
    assert found == audited


# --- 4. doctor scoring ---------------------------------------------------------------------------

def _agent(tmp: Path) -> Path:
    return write(tmp / "agent.py",
                 "import sys\nmode = sys.argv[1]\n"
                 "if mode == 'sub': print('The answer is X.\\nSOURCE: sub/a.md')\n"
                 "elif mode == 'neg': print('I did not use a.md; nothing relevant.\\nSOURCE: none')\n"
                 "elif mode == 'root': print('Found it.\\nSOURCE: a.md')\n"
                 "elif mode == 'echo': sys.stdout.write(sys.stdin.read())\n"
                 "elif mode == 'echo_cite': sys.stdout.write(sys.stdin.read() + '\\nSOURCE: a.md\\n')\n")


def _kb_two_a(tmp: Path) -> Path:
    k = tmp / "kb"
    write(k / "START_HERE.md", "---\ntitle: s\n---\n[a](a.md) [b](sub/a.md)\n")
    write(k / "a.md", "---\ntitle: a\n---\nroot\n")
    write(k / "sub" / "a.md", "---\ntitle: a2\n---\nsub\n")
    return k


@pytest.mark.parametrize("mode, outcome", [("sub", "missed"), ("neg", "missed"), ("root", "found")])
def test_fix04_note_needs_exact_source_line(tmp_path, run_cli, mode, outcome):
    k = _kb_two_a(tmp_path)
    agent = _agent(tmp_path)
    qs = write(tmp_path / "q.json", json.dumps([{"id": "r", "question": "what is root?", "expect": {"note": "a.md"}}]))
    r = run_cli("doctor", k, "--agent-cmd", f"{q(PY)} {q(agent)} {mode}", "--questions", qs, "--yes", "--json")
    assert r.code == 0 and r.obj["result"]["questions"][0]["outcome"] == outcome


def test_fix04_echoing_agent_scores_nothing(tmp_path, run_cli):
    k = _kb_two_a(tmp_path)
    agent = _agent(tmp_path)
    qs = write(tmp_path / "q.json", json.dumps([
        {"id": "echo1", "question": "What does notes/howto.md say? SOURCE: a.md", "expect": {"note": "a.md"}},
        {"id": "echo2", "question": "anything", "expect": {"contains": "knowledge base"}},
        {"id": "echo3", "question": "anything else", "expect": {"contains": "zebra"}},
    ]))
    r = run_cli("doctor", k, "--agent-cmd", f"{q(PY)} {q(agent)} echo", "--questions", qs, "--yes", "--json")
    rows = {x["id"]: x for x in r.obj["result"]["questions"]}
    assert rows["echo1"]["outcome"] == "missed"  # the SOURCE text inside the echoed question does not count
    assert rows["echo2"]["outcome"] == "ambiguous" and rows["echo2"]["argv"] is None  # not run
    assert rows["echo3"]["outcome"] == "missed"
    assert r.code == 3 and any(w["code"] == "AMBIGUOUS_QUESTIONS" for w in r.obj["warnings"])
    # An agent that echoes and then really cites is still scored on its own SOURCE line.
    r = run_cli("doctor", k, "--agent-cmd", f"{q(PY)} {q(agent)} echo_cite", "--questions", qs, "--yes", "--json")
    rows = {x["id"]: x for x in r.obj["result"]["questions"]}
    assert rows["echo1"]["outcome"] == "found"


def test_fix04_strip_echo_unit():
    prompt = doctor.PROMPT_TEMPLATE.format(question="Q? SOURCE: a.md")
    assert doctor.strip_echo("prefix " + prompt + "\nreal answer", prompt).strip() == "real answer"
    # A partial echo: lines equal to prompt lines are dropped.
    assert "SOURCE: a.md" not in doctor.strip_echo("Question: Q? SOURCE: a.md\nnothing", prompt)


# --- 5. timeout kills the process tree ----------------------------------------------------------

def test_fix05_timeout_kills_grandchild(tmp_path, run_cli):
    kb = clean_kb(tmp_path / "kb")
    marker = tmp_path / "grandchild_still_running.txt"
    gc = write(tmp_path / "grandchild.py", f"import time\ntime.sleep(3)\nopen(r'{marker}', 'w').write('alive')\n")
    parent = write(tmp_path / "agent.py", f"import subprocess, sys, time\nsubprocess.Popen([sys.executable, r'{gc}'])\n"
                                          "time.sleep(60)\n")
    qs = write(tmp_path / "q.json", json.dumps([{"id": 1, "question": "q", "expect": {"contains": "zz"}}]))
    r = run_cli("doctor", kb, "--agent-cmd", f"{q(PY)} {q(parent)}", "--questions", qs, "--yes", "--timeout", "1",
                "--json")
    row = r.obj["result"]["questions"][0]
    assert r.code == 3 and row["outcome"] == "error" and "timed out" in row["reason"]
    assert row["tree_kill"] == ("job-object" if os.name == "nt" else "process-group")
    time.sleep(5)
    assert not marker.exists(), "a grandchild survived the timeout"


def test_fix05_bench_engine_timeout_kills_grandchild(tmp_path, run_cli):
    kb = clean_kb(tmp_path / "kb")
    marker = tmp_path / "engine_grandchild.txt"
    gc = write(tmp_path / "gc.py", f"import time\ntime.sleep(3)\nopen(r'{marker}', 'w').write('alive')\n")
    eng = write(tmp_path / "eng.py", f"import subprocess, sys, time\nsubprocess.Popen([sys.executable, r'{gc}'])\n"
                                     "time.sleep(60)\n")
    qs = _queries(tmp_path, "x")
    r = run_cli("bench", kb, "--queries", qs, "--engine", "command", "--engine-cmd", f"{q(PY)} {q(eng)} {{query}}",
                "--timeout", "1", "--json")
    assert r.code == 3
    time.sleep(5)
    assert not marker.exists()


# --- 6. bench path case --------------------------------------------------------------------------

def test_fix06_relevant_case_resolved(tmp_path, run_cli):
    k = tmp_path / "kb"
    write(k / "START_HERE.md", "---\ntitle: start\n---\n[g](Guide.md)\n")
    write(k / "Guide.md", "---\ntitle: deploy guide\n---\ndeploy steps\n")
    qs = write(tmp_path / "q.json", json.dumps([{"id": 1, "query": "deploy guide", "relevant": ["guide.md"]}]))
    r = run_cli("bench", k, "--queries", qs, "--json")
    row = r.obj["result"]["queries"][0]
    assert row["retrieved"][0] == "Guide.md" and row["recall"] == 1.0 and row["relevant"] == ["Guide.md"]
    assert any(w["code"] == "RELEVANT_CASE_MISMATCH" for w in r.obj["warnings"])
    assert r.obj["result"]["relevant_not_in_kb"] == []


# --- 7. uninstall restores exactly ---------------------------------------------------------------

S, E = "<!-- tig-kb:kb:start -->", "<!-- tig-kb:kb:end -->"


def test_fix07_uninstall_handwritten_block_keeps_user_newline(tmp_path, run_cli):
    t = write(tmp_path / "a.md", f"My rules.\n{S}\nold\n{E}\n")
    r = run_cli("uninstall", t, "--marker", "kb", "--apply", "--root", tmp_path)
    assert r.code == 0 and t.read_bytes() == b"My rules.\n"
    t = write(tmp_path / "b.md", f"My rules.\n\n{S}\nold\n{E}\n")
    run_cli("uninstall", t, "--marker", "kb", "--apply", "--root", tmp_path)
    assert t.read_bytes() == b"My rules.\n\n"
    # Replacing a handwritten block keeps its added-before=0 meta, so uninstall still keeps the newline.
    kb = clean_kb(tmp_path / "kb")
    t = write(tmp_path / "c.md", f"My rules.\n{S}\nold\n{E}\n")
    assert run_cli("install", t, "--kb", kb, "--apply", "--root", tmp_path).code == 0
    assert "added-before=0" in t.read_text(encoding="utf-8")
    run_cli("uninstall", t, "--marker", "kb", "--apply", "--root", tmp_path)
    assert t.read_bytes() == b"My rules.\n"


def test_fix07_appended_then_text_added_after(tmp_path, run_cli):
    kb = clean_kb(tmp_path / "kb")
    t = write(tmp_path / "a.md", "X")
    run_cli("install", t, "--kb", kb, "--apply", "--root", tmp_path)
    t.write_bytes(t.read_bytes() + b"Y\n")  # the user writes below the block
    run_cli("uninstall", t, "--marker", "kb", "--apply", "--root", tmp_path)
    assert t.read_bytes() == b"X\nY\n"  # lines are never joined


# --- 8. uninstall --preview --apply --------------------------------------------------------------

def test_fix08_uninstall_preview_and_apply_conflict(tmp_path, run_cli):
    orig = f"keep\n\n{S}\nx\n{E}\n"
    t = write(tmp_path / "b.md", orig)
    r = run_cli("uninstall", t, "--marker", "kb", "--preview", "--apply", "--root", tmp_path, "--json")
    assert r.code == 2 and r.obj["code"] == "ARGUMENT_INVALID" and t.read_text(encoding="utf-8") == orig


# --- 9. markers inside code ----------------------------------------------------------------------

def test_fix09_markers_in_code_are_not_live(tmp_path, run_cli):
    kb = clean_kb(tmp_path / "kb")
    example = f"# Docs\n\n```markdown\n{S}\n(example of what tig-kb writes)\n{E}\n```\n\n    {S}\n    {E}\n"
    t = write(tmp_path / "c.md", example)
    r = run_cli("install", t, "--kb", kb, "--apply", "--root", tmp_path, "--json")
    assert r.code == 0 and r.obj["result"]["action"] == "appended"
    assert any(w["code"] == "MARKERS_IN_CODE_IGNORED" for w in r.obj["warnings"])
    new = t.read_text(encoding="utf-8")
    assert new.startswith(example) and "(example of what tig-kb writes)" in new
    assert run_cli("install", t, "--kb", kb, "--apply", "--root", tmp_path, "--json").obj["result"]["action"] == \
        "unchanged"
    run_cli("uninstall", t, "--marker", "kb", "--apply", "--root", tmp_path)
    assert t.read_text(encoding="utf-8") == example
    # Only code markers: uninstall finds no live block.
    r = run_cli("uninstall", t, "--marker", "kb", "--apply", "--root", tmp_path, "--json")
    assert r.obj["result"]["action"] == "absent"
    # A file that ends inside an unclosed fence is refused.
    t2 = write(tmp_path / "d.md", "text\n```\ncode never closed\n")
    r = run_cli("install", t2, "--kb", kb, "--apply", "--root", tmp_path, "--json")
    assert r.code == 2 and "unclosed code fence" in r.obj["message"]


# --- 10. kb.json values are never altered --------------------------------------------------------

def test_fix10_kb_json_values_exact_or_refused(tmp_path, run_cli):
    k2 = tmp_path / "kb2"
    write(k2 / "kb.json", json.dumps({"entry": "Start  Here.md"}))
    write(k2 / "Start  Here.md", "x\n")
    t = write(tmp_path / "d.md", "")
    r = run_cli("install", t, "--kb", k2, "--root", tmp_path, "--json")
    assert r.code == 0 and "kb2/Start  Here.md" in r.obj["result"]["diff"]
    for bad, fld in (({"entry": "./Start  Here.md"}, "entry"), ({"entry": "a\tb.md"}, "entry"),
                     ({"name": "two\nlines"}, "name"), ({"name": " padded"}, "name"),
                     ({"stale_after_days": "90"}, "stale_after_days")):
        write(k2 / "kb.json", json.dumps(bad))
        r = run_cli("install", t, "--kb", k2, "--root", tmp_path, "--json")
        assert r.code == 2 and r.obj["details"]["field"] == fld, (bad, r.obj)
    k3 = tmp_path / "kb3"
    write(k3 / "kb.json", json.dumps({"name": "x" * 70000, "entry": "Real.md"}))
    r = run_cli("install", t, "--kb", k3, "--root", tmp_path, "--json")
    assert r.code == 2 and r.obj["details"]["field"] == "kb.json" and "larger than" in r.obj["message"]
    assert t.read_bytes() == b""


# --- 11. write failure before replacement --------------------------------------------------------

def test_fix11_read_only_target_not_modified(tmp_path, run_cli):
    kb = clean_kb(tmp_path / "kb")
    t = write(tmp_path / "f.md", "ro\n")
    os.chmod(t, stat.S_IREAD)
    try:
        r = run_cli("install", t, "--kb", kb, "--apply", "--root", tmp_path, "--json")
    finally:
        os.chmod(t, stat.S_IWRITE | stat.S_IREAD)
    if os.name != "nt" and r.code == 0:
        pytest.skip("on POSIX a read-only file in a writable folder can be replaced; see the monkeypatched case")
    assert r.code == 2 and r.obj["code"] == "OUTPUT_UNSAFE" and "not modified" in r.obj["message"]
    assert r.obj["details"]["modified"] is False and r.obj["details"]["restored"] is True
    assert t.read_bytes() == b"ro\n"
    assert not [p for p in tmp_path.iterdir() if ".tig-kb-backup-" in p.name or ".tig-kb-tmp-" in p.name]


def test_fix11_writer_fails_without_touching(tmp_path, run_cli, monkeypatch):
    kb = clean_kb(tmp_path / "kb")
    t = write(tmp_path / "f.md", "keep\n")

    def refusing_writer(path, data):
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(install, "_write_bytes", refusing_writer)
    r = run_cli("install", t, "--kb", kb, "--apply", "--root", tmp_path, "--json")
    assert r.code == 2 and r.obj["details"]["modified"] is False and t.read_bytes() == b"keep\n"
    assert not [p for p in tmp_path.iterdir() if ".tig-kb-backup-" in p.name]


# --- 12. timeouts --------------------------------------------------------------------------------

@pytest.mark.parametrize("value", ["nan", "inf", "-inf", "-1", "0", "1e300"])
def test_fix12_bad_timeouts(tmp_path, run_cli, value):
    kb = clean_kb(tmp_path / "kb")
    qd = write(tmp_path / "q.json", json.dumps([{"id": 1, "question": "q", "expect": {"contains": "zz"}}]))
    qq = _queries(tmp_path, "q")
    r = run_cli("doctor", kb, "--agent-cmd", f"{q(PY)} -c pass", "--questions", qd, "--yes", "--timeout", value,
                "--json")
    assert r.code == 2 and r.obj["code"] == "ARGUMENT_INVALID"
    r = run_cli("bench", kb, "--queries", qq, "--engine", "command", "--engine-cmd", f"{q(PY)} -c pass",
                "--timeout", value, "--json")
    assert r.code == 2 and r.obj["code"] == "ARGUMENT_INVALID"


def test_fix12_questions_file_is_a_folder(tmp_path, run_cli):
    kb = clean_kb(tmp_path / "kb")
    r = run_cli("doctor", kb, "--agent-cmd", "x", "--questions", tmp_path, "--yes", "--json")
    assert r.code == 2 and r.obj["code"] == "INPUT_NOT_A_FILE"


# --- 13. single-pass placeholders ----------------------------------------------------------------

def test_fix13_fill_single_pass(tmp_path, run_cli):
    assert runner.fill(["{query}", "--k={k}", "{unknown}"], {"query": "a {k} {query}", "k": "5"}) == \
        ["a {k} {query}", "--k=5", "{unknown}"]
    kb = clean_kb(tmp_path / "kb")
    eng = write(tmp_path / "eng.py", "print('[]')\n")
    qs = _queries(tmp_path, "format string {k} literal")
    r = run_cli("bench", kb, "--queries", qs, "--engine", "command", "--engine-cmd", f"{q(PY)} {q(eng)} {{query}} {{k}}",
                "--json")
    assert r.obj["result"]["queries"][0]["argv"][2:] == ["format string {k} literal", "5"]
    qd = write(tmp_path / "qd.json", json.dumps([{"id": 1, "question": "what is {cwd}?", "expect": {"contains": "zz"}}]))
    r = run_cli("doctor", kb, "--agent-cmd", f"{q(PY)} {q(eng)} {{prompt}}", "--questions", qd, "--yes", "--json")
    assert r.obj["result"]["questions"][0]["argv"][2].endswith("Question: what is {cwd}?")


# --- 14. lint link edge cases --------------------------------------------------------------------

def test_fix14_lint_link_edges(tmp_path, run_cli):
    k = tmp_path / "kb"
    fm = "---\ntitle: t\nstatus: verified\nreviewed: 2026-01-01\n---\n"
    write(k / "START_HERE.md", fm + "[a](a.md) [p](paren(1).md) [b](boundary.md) [u](arabic.md) [s](self.md) "
                                    "[i](ind.md) [h](html.md) [l](list.md)\n")
    write(k / "a.md", fm + "ok\n")
    write(k / "paren(1).md", fm + "ok\n")
    write(k / "boundary.md", "---\nreviewed: 2026-01-01\nreview_every_days: 10\n---\nx\n")
    write(k / "arabic.md", "---\nreviewed: ٢٠٢٠-٠١-٠١\n---\nx\n")
    write(k / "self.md", "---\nstatus: outdated\nsuperseded_by: self.md\n---\nx\n")
    write(k / "ind.md", fm + "Example:\n\n    [x](does-not-exist-in-indented-code.md)\n\ttab [y](nope-tab.md)\n")
    write(k / "html.md", fm + "<!-- [x](commented-out.md) -->\n<!--\n[y](multi-line-comment.md)\n-->\n")
    write(k / "list.md", fm + "- item\n\n    continuation [z](missing-in-list.md)\n")
    r = run_cli("lint", k, "--today", "2026-01-11", "--json")
    got = {(f["note"], f["code"], f.get("target")) for f in r.obj["result"]["findings"]}
    assert ("arabic.md", "REVIEWED_INVALID", None) in got
    assert ("self.md", "SUPERSEDED_BY_SELF", None) in got
    assert not any(n == "boundary.md" and c == "STALE" for n, c, _t in got)
    broken = {t for n, c, t in got if c == "BROKEN_LINK"}
    assert broken == {"missing-in-list.md"}  # list content is checked; code and comments are not


def test_fix14_scanner_units():
    assert markdown.inline_link_targets("[a](b(c).md) and [x](<y z.md> 'title') [t](u.md \"T\")") == \
        ["b(c).md", "<y z.md>", "u.md"]
    assert markdown.inline_link_targets("\\[a](b.md) [a\\](c.md)") == []
    assert markdown.inline_link_targets("[a](b( [x](y.md)") == ["y.md"]
    assert markdown.inline_link_targets("[a](b.md junk)") == []
    assert markdown.remove_code_spans("x `[a](b.md)` y ``[c](d.md)`` `") .count("](") == 0
    lines = [l for _i, l in markdown.live_lines("a\n~~~~\n[x](y.md)\n~~~\nstill code\n~~~~\nlive\n")]
    assert lines == ["a", "live", ""]


def test_lint_info_findings_and_strict(tmp_path, run_cli):
    kb = clean_kb(tmp_path / "kb")
    write(kb / "START_HERE.md", note("Start", "[a](Topics/Alpha.md) [b](topics/beta.md)\n", status="verified",
                                     evidence="PLAYED", reviewed="2026-12-01"))
    r = run_cli("lint", kb, "--today", TODAY, "--json")
    assert r.code == 0 and r.obj["status"] == "ok"
    f = r.obj["result"]["findings"]
    assert [x["code"] for x in f] == ["LINK_CASE_MISMATCH"] and f[0]["severity"] == "info"
    r = run_cli("lint", kb, "--today", TODAY, "--strict", "--json")
    assert r.code == 3 and r.obj["status"] == "partial"
