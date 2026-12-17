"""Adversarial tests beyond the required list: hostile front matter, huge and binary files, link loops,
letter-case collisions, marker strings, concurrent installs, CLI contract paths."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from conftest import FAKE_AGENT, FAKE_ENGINE, SRC, clean_kb, make_junction, note, write

from agent_kb import cli, frontmatter, install, kb as kbmod, lint

TODAY = "2026-12-16"
PY = sys.executable


def q(s: str) -> str:
    return f'"{s}"'


def lint_json(run_cli, kb: Path, *extra: str) -> dict:
    r = run_cli("lint", kb, "--today", TODAY, "--json", *extra)
    o = r.obj
    o["_code"] = r.code
    return o


def codes_for(o: dict, note_rel: str) -> set[str]:
    return {f["code"] for f in o["result"]["findings"] if f["note"] == note_rel}


# --- front matter injection ----------------------------------------------------------------------

@pytest.mark.parametrize("fm_text, expect_codes", [
    ("status: !!python/object/apply:os.system ['echo pwned']\n", {"FRONT_MATTER_INVALID"}),
    ("evidence: &anchor PLAYED\n", {"FRONT_MATTER_INVALID"}),
    ("status: |\n  verified\n", {"FRONT_MATTER_INVALID"}),
    ("status: {a: 1}\n", {"FRONT_MATTER_INVALID"}),
    ("status: verified\nstatus: outdated\n", {"FRONT_MATTER_INVALID"}),
    ("status: [verified, outdated]\n", {"STATUS_INVALID"}),
    ("status: 'verified\n", {"STATUS_INVALID"}),
    ("status: verified # trailing comment\nreviewed: 2026-12-01\n", set()),
    ("status: \"verified\"\nevidence: [PLAYED, SIMULATED]\nreviewed: '2026-12-01'\n", set()),
    ("evidence: [PLAYED, \"NOT, A LABEL\"]\n", {"EVIDENCE_INVALID"}),
    ("evidence: [PLAYED, [nested]]\n", {"FRONT_MATTER_INVALID"}),
    ("nested:\n  key: value\n", {"FRONT_MATTER_INVALID"}),
    ("__class__: x\n", set()),
    ("bad key: x\n", {"FRONT_MATTER_INVALID"}),
    ("reviewed: 2026-02-30\n", {"REVIEWED_INVALID"}),
    ("reviewed: 2027-01-01\n", {"REVIEWED_IN_FUTURE"}),
    ("review_every_days: -5\nreviewed: 2026-12-01\n", {"REVIEW_PERIOD_INVALID"}),
    ("review_every_days: 7\n", {"REVIEWED_MISSING"}),
    ("superseded_by: ../../etc/passwd\n", {"SUPERSEDED_BY_MISSING"}),
    ("status: " + "v" * 5000 + "\n", {"FRONT_MATTER_INVALID"}),
])
def test_front_matter_injection(tmp_path, run_cli, fm_text, expect_codes):
    kb = clean_kb(tmp_path / "kb")
    write(kb / "topics" / "beta.md", "---\n" + fm_text + "---\n[home](../START_HERE.md)\n")
    o = lint_json(run_cli, kb)
    assert codes_for(o, "topics/beta.md") == expect_codes, o["result"]["findings"]


def test_front_matter_parser_never_evaluates(tmp_path):
    fm = frontmatter.parse("---\nx: !!python/object/apply:os.system ['exit 1']\ntitle: ok\n---\nbody\n")
    assert fm.data == {"title": "ok"} and fm.problems
    # Unterminated: the whole text is body, nothing is parsed.
    fm = frontmatter.parse("---\nstatus: verified\nno closing line\n")
    assert fm.present and not fm.terminated and fm.data == {}
    # A '---' inside a value does not close the block early.
    fm = frontmatter.parse("---\ntitle: a --- b\n---\n")
    assert fm.data["title"] == "a --- b"
    # Over-long front matter is rejected, not parsed.
    big = "---\n" + "k: v\n" * (frontmatter.MAX_FRONT_MATTER_LINES + 50) + "---\nbody"
    fm = frontmatter.parse(big)
    assert not fm.terminated and fm.problems
    # A BOM before the opening line is accepted.
    fm = frontmatter.parse("\ufeff---\r\ntitle: bom\r\n---\r\n")
    assert fm.data == {"title": "bom"}


def test_unterminated_front_matter_finding(tmp_path, run_cli):
    kb = clean_kb(tmp_path / "kb")
    write(kb / "topics" / "beta.md", "---\nstatus: nonsense\n[home](../START_HERE.md)\n")
    o = lint_json(run_cli, kb)
    assert codes_for(o, "topics/beta.md") == {"FRONT_MATTER_INVALID"}


# --- huge, binary and non-UTF-8 files ------------------------------------------------------------

def test_huge_note_is_bounded(tmp_path, run_cli):
    kb = clean_kb(tmp_path / "kb")
    big = kb / "topics" / "huge.md"
    with open(big, "wb") as fh:
        line = b"[home](../START_HERE.md) filler text filler text filler text\n"
        for _ in range((6 * 1024 * 1024) // len(line) + 1):
            fh.write(line)
    write(kb / "START_HERE.md", (kb / "START_HERE.md").read_text(encoding="utf-8") + "[h](topics/huge.md)\n")
    t0 = time.perf_counter()
    o = lint_json(run_cli, kb)
    assert time.perf_counter() - t0 < 10
    assert codes_for(o, "topics/huge.md") == {"NOTE_TOO_LARGE"}
    # A lower cap applies to every note.
    o = lint_json(run_cli, kb, "--max-note-bytes", "50")
    assert "NOTE_TOO_LARGE" in codes_for(o, "START_HERE.md")
    qs = write(tmp_path / "q.json", json.dumps([{"id": 1, "query": "filler", "relevant": ["topics/huge.md"]}]))
    r = run_cli("bench", kb, "--queries", qs, "--json")
    assert r.code == 0
    assert any(w["code"] == "NOTES_NOT_INDEXED" for w in r.obj["warnings"])
    assert r.obj["result"]["queries"][0]["retrieved"] == []


def test_binary_and_non_utf8_notes(tmp_path, run_cli):
    kb = clean_kb(tmp_path / "kb")
    write(kb / "topics" / "bin.md", b"---\x00\x01\x02\xff\xfe" * 100)
    write(kb / "topics" / "latin.md", "---\ntitle: caf\xe9\n---\n".encode("latin-1"))
    write(kb / "image.png", bytes(range(256)) * 10)
    write(kb / "README.MD", note("Upper-case extension", "[home](START_HERE.md)\n", reviewed="2026-12-01"))
    o = lint_json(run_cli, kb)
    assert codes_for(o, "topics/bin.md") == {"NOTE_BINARY", "ORPHAN"}
    assert codes_for(o, "topics/latin.md") == {"NOTE_NOT_UTF8", "ORPHAN"}
    assert not codes_for(o, "image.png")
    assert codes_for(o, "README.MD") == {"ORPHAN"}
    assert o["result"]["notes"] == 6


def test_kb_json_hostile(tmp_path, run_cli):
    kb = clean_kb(tmp_path / "kb")
    for content in (b"{not json", b"[1, 2]", b"\xff\xfe{}", b"[" * 100000, b'{"entry": "../../outside.md"}',
                    b'{"stale_after_days": true}', b'{"entry": "./START_HERE.md"}'):
        write(kb / "kb.json", content)
        o = lint_json(run_cli, kb)
        assert "KB_CONFIG_INVALID" in codes_for(o, "kb.json"), content[:30]
        assert o["_code"] == 3
    # An unknown key is INFO: reported, exit 0; --strict makes it fail.
    write(kb / "kb.json", b'{"name": "x", "unknown": 1}')
    o = lint_json(run_cli, kb)
    assert codes_for(o, "kb.json") == {"KB_CONFIG_UNKNOWN_KEY"} and o["_code"] == 0 and o["status"] == "ok"
    assert lint_json(run_cli, kb, "--strict")["_code"] == 3


# --- links, loops and letter case ----------------------------------------------------------------

def test_link_loop_and_directory_links(tmp_path, run_cli):
    kb = clean_kb(tmp_path / "kb")
    made = make_junction(kb / "topics" / "loop", kb)
    outside = tmp_path / "outside"
    write(outside / "secret.md", "secret\n")
    made2 = make_junction(kb / "escape", outside)
    if os.name == "nt":
        assert made and made2, "a junction must be creatable on Windows"
    if not (made or made2):
        pytest.skip("no directory links on this system")
    write(kb / "topics" / "alpha.md", note("Alpha", "[loop](loop/START_HERE.md) [esc](../escape/secret.md)\n",
                                           reviewed="2026-12-01"))
    o = lint_json(run_cli, kb)
    assert o["result"]["notes"] == 3  # nothing counted twice, nothing from outside
    assert any(w["code"] == "LINK_SKIPPED" for w in o["warnings"])
    broken = {f["target"] for f in o["result"]["findings"] if f["code"] == "BROKEN_LINK"}
    assert broken == {"loop/START_HERE.md", "../escape/secret.md"}


def test_link_case_mismatch(tmp_path, run_cli):
    kb = clean_kb(tmp_path / "kb")
    write(kb / "START_HERE.md", note("Start", "[a](Topics/Alpha.md) [b](topics/beta.md)\n", reviewed="2026-12-01"))
    o = lint_json(run_cli, kb)
    f = [x for x in o["result"]["findings"] if x["code"] == "LINK_CASE_MISMATCH"]
    assert len(f) == 1 and f[0]["target"] == "Topics/Alpha.md"
    # The link still counts for reachability, so alpha is not an orphan.
    assert "ORPHAN" not in codes_for(o, "topics/alpha.md")


def test_path_case_collision_model():
    # Two notes that differ only by case cannot both exist on a default Windows or macOS folder, so the
    # resolver is exercised on an in-memory model of a case-sensitive file system.
    notes = {}
    for rel, body in (("START_HERE.md", "[x](Guide.md) [y](GUIDE.md) [z](guide.MD)\n"),
                      ("Guide.md", "one\n"), ("GUIDE.md", "two\n")):
        n = kbmod.Note(rel=rel, size=len(body), text=body)
        n.fm = frontmatter.parse(body)
        n.links = kbmod.extract_links(body)
        notes[rel] = n
    model = kbmod.Kb(root=".", config=kbmod.KbConfig(), notes=notes, warnings=[], case_collisions=[])
    assert model.case_collisions == [["GUIDE.md", "Guide.md"]]
    res = lint.run(model, lint.parse_date(TODAY))
    by = {(f["note"], f["code"]) for f in res["findings"]}
    assert ("Guide.md", "PATH_CASE_COLLISION") in by and ("GUIDE.md", "PATH_CASE_COLLISION") in by
    # guide.MD is ambiguous (two case-insensitive matches), so it is broken, not silently picked.
    assert any(f["code"] == "BROKEN_LINK" and f["target"] == "guide.MD" for f in res["findings"])


def test_links_in_code_and_odd_targets(tmp_path, run_cli):
    kb = clean_kb(tmp_path / "kb")
    body = ("```\n[not a link](missing1.md)\n```\n"
            "~~~~\n[nor this](missing2.md)\n~~~~\n"
            "Inline `[code](missing3.md)` is skipped.\n"
            "[web](https://example.com/x.md) [mail](mailto:a@b.md) [abs](/abs.md) [drive](C:/x.md)\n"
            "[anchor](#section) [img](pic.png) [with title](../START_HERE.md \"Home\")\n"
            "[frag](../START_HERE.md#top) [query](../START_HERE.md?x=1) [angle](<../START_HERE.md>)\n"
            "[ref]: ../START_HERE.md\n"
            "[escape](../../../outside.md) [real broken](nope.md)\n")
    write(kb / "topics" / "alpha.md", note("Alpha", body, reviewed="2026-12-01"))
    o = lint_json(run_cli, kb)
    broken = sorted(f["target"] for f in o["result"]["findings"] if f["code"] == "BROKEN_LINK")
    assert broken == ["../../../outside.md", "nope.md"]


def test_superseded_by_resolution(tmp_path, run_cli):
    kb = clean_kb(tmp_path / "kb")
    write(kb / "topics" / "old.md", note("Old", "[home](../START_HERE.md)\n", status="outdated",
                                         superseded_by="beta.md", reviewed="2026-12-01"))
    write(kb / "topics" / "old2.md", note("Old2", "x\n", status="outdated",
                                          superseded_by="topics/alpha.md", reviewed="2026-12-01"))
    write(kb / "START_HERE.md", (kb / "START_HERE.md").read_text(encoding="utf-8")
          + "[o](topics/old.md) [o2](topics/old2.md)\n")
    o = lint_json(run_cli, kb)
    assert codes_for(o, "topics/old.md") == set() and codes_for(o, "topics/old2.md") == set()


def test_no_entry_and_empty_kb(tmp_path, run_cli):
    kb = tmp_path / "empty"
    kb.mkdir()
    o = lint_json(run_cli, kb)
    assert o["_code"] == 0 and o["status"] == "empty" and o["result"]["notes"] == 0
    write(kb / "a.md", note("A", "x\n", reviewed="2026-12-01"))
    o = lint_json(run_cli, kb)
    assert codes_for(o, "START_HERE.md") == {"ENTRY_MISSING"}
    assert any(w["code"] == "ORPHAN_CHECK_SKIPPED" for w in o["warnings"])


def test_max_notes_resource_limit(tmp_path, run_cli):
    kb = clean_kb(tmp_path / "kb")
    r = run_cli("lint", kb, "--today", TODAY, "--max-notes", "2", "--json")
    assert r.code == 6 and r.obj["code"] == "RESOURCE_LIMIT" and r.obj["details"]["limit"] == 2


# --- install: markers, kb.json values, concurrency -----------------------------------------------

def test_marker_strings_inside_text(tmp_path, run_cli):
    root = tmp_path / "proj"
    kb = clean_kb(root / "kb")
    write(kb / "topics" / "alpha.md", note("Alpha", "<!-- tig-kb:kb:start -->\n<!-- tig-kb:kb:end -->\n"))
    original = ("# Rules\nInline mention <!-- tig-kb:kb:start --> in a sentence is not a marker.\n"
                "`<!-- tig-kb:kb:end -->` neither.\n<!-- tig-kb:other:start -->\nkeep me\n<!-- tig-kb:other:end -->\n")
    target = write(root / "AGENTS.md", original)
    r = run_cli("install", target, "--kb", kb, "--root", root, "--apply", "--json")
    assert r.code == 0 and r.obj["result"]["action"] == "appended"
    text = target.read_text(encoding="utf-8")
    assert text.startswith(original)
    assert run_cli("uninstall", target, "--marker", "kb", "--root", root, "--apply").code == 0
    assert target.read_text(encoding="utf-8") == original
    # Ambiguous markers (two starts) are refused and the file is untouched.
    bad = original + "<!-- tig-kb:kb:start -->\nx\n<!-- tig-kb:kb:start -->\n<!-- tig-kb:kb:end -->\n"
    target.write_text(bad, encoding="utf-8", newline="")
    for args in (("install", target, "--kb", kb), ("uninstall", target, "--marker", "kb")):
        r = run_cli(*args, "--root", root, "--apply", "--json")
        assert r.code == 2 and r.obj["code"] == "INPUT_UNSUPPORTED"
        assert target.read_text(encoding="utf-8") == bad
    # End before start is refused too.
    target.write_text("<!-- tig-kb:kb:end -->\n<!-- tig-kb:kb:start -->\n", encoding="utf-8")
    assert run_cli("install", target, "--kb", kb, "--root", root, "--apply").code == 2
    # Bad marker names are argument errors.
    for m in ("", "a b", "x-->", "a" * 65, "ä"):
        r = run_cli("install", target, "--kb", kb, "--root", root, "--marker", m, "--json")
        assert r.code == 2 and r.obj["code"] == "ARGUMENT_INVALID", m


def test_install_kb_json_values_sanitised(tmp_path, run_cli):
    root = tmp_path / "proj"
    kb = clean_kb(root / "kb")
    write(kb / "kb.json", json.dumps({"name": "Team --> <!-- tig-kb:kb:end --> `x`",
                                      "entry": "START_HERE.md",
                                      "search_command": "rg {query} --> injected"}))
    target = write(root / "AGENTS.md", "# A\n")
    # Review fix 10: unsafe values are refused (exit 2, naming the field), never dropped or altered.
    r = run_cli("install", target, "--kb", kb, "--root", root, "--apply", "--include-search-command", "--json")
    assert r.code == 2 and r.obj["code"] == "ARGUMENT_INVALID" and r.obj["details"]["field"] == "name"
    assert target.read_text(encoding="utf-8") == "# A\n"
    write(kb / "kb.json", json.dumps({"name": "Team", "search_command": "rg {query} --> injected"}))
    r = run_cli("install", target, "--kb", kb, "--root", root, "--apply", "--include-search-command", "--json")
    assert r.code == 2 and r.obj["details"]["field"] == "search_command"
    # Without the opt-in the search command is not used, so it is not checked either.
    r = run_cli("install", target, "--kb", kb, "--root", root, "--apply", "--json")
    assert r.code == 0 and "injected" not in target.read_text(encoding="utf-8")
    # search_command is only copied when the user opts in.
    write(kb / "kb.json", json.dumps({"name": "Team", "entry": "START_HERE.md", "search_command": "kbsearch {query}"}))
    run_cli("install", target, "--kb", kb, "--root", root, "--apply")
    assert "kbsearch" not in target.read_text(encoding="utf-8")
    run_cli("install", target, "--kb", kb, "--root", root, "--apply", "--include-search-command")
    assert "kbsearch {query}" in target.read_text(encoding="utf-8")


def test_install_refuses_unsafe_kb_path(tmp_path, run_cli):
    root = tmp_path / "proj"
    kb = clean_kb(root / "kb`x")
    target = write(root / "AGENTS.md", "# A\n")
    r = run_cli("install", target, "--kb", kb, "--root", root, "--apply", "--json")
    assert r.code == 2 and r.obj["code"] == "ARGUMENT_INVALID"
    assert target.read_text(encoding="utf-8") == "# A\n"


def test_install_create_and_missing(tmp_path, run_cli):
    root = tmp_path / "proj"
    kb = clean_kb(root / "kb")
    target = root / "NEW.md"
    r = run_cli("install", target, "--kb", kb, "--root", root, "--apply", "--json")
    assert r.code == 2 and r.obj["code"] == "INPUT_NOT_FOUND" and not target.exists()
    r = run_cli("install", target, "--kb", kb, "--root", root, "--apply", "--create", "--json")
    assert r.code == 0 and target.exists() and r.obj["result"]["backup"] is None
    r = run_cli("install", root / "kb", "--kb", kb, "--root", root, "--apply", "--json")
    assert r.code == 2 and r.obj["code"] == "INPUT_NOT_A_FILE"


def test_backup_names_with_identical_timestamps(tmp_path, monkeypatch):
    monkeypatch.setattr(install, "_utc_stamp", lambda: "20261216T000000.000000Z")
    target = str(tmp_path / "AGENTS.md")
    names = [install.write_backup(target, f"state {i}".encode()) for i in range(5)]
    assert len(set(names)) == 5
    assert [Path(n).read_bytes() for n in names] == [f"state {i}".encode() for i in range(5)]
    assert Path(names[1]).name.endswith("-1")


def test_concurrent_installs_identical_timestamps(tmp_path, monkeypatch):
    monkeypatch.setattr(install, "_utc_stamp", lambda: "20261216T000000.000000Z")
    root = tmp_path / "proj"
    kb = clean_kb(root / "kb")
    target = write(root / "AGENTS.md", "# Shared\n")
    errors: list[BaseException] = []
    barrier = threading.Barrier(8)

    def worker(i: int) -> None:
        try:
            barrier.wait()
            install.run_install(str(target), str(kb), marker=f"m{i}", apply=True, root=str(root), create=False,
                                include_search_command=False, absolute_path=False)
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    text = target.read_text(encoding="utf-8")
    assert all(f"<!-- tig-kb:m{i}:start -->" in text for i in range(8))
    backups = sorted(p for p in root.iterdir() if ".tig-kb-backup-" in p.name)
    assert len(backups) == 8
    contents = [b.read_bytes() for b in backups]
    assert len(set(contents)) == 8  # every backup is a different earlier state; none overwritten
    assert b"# Shared\n" in contents
    assert not any(p.name.endswith(".tig-kb-lock") or ".tig-kb-tmp-" in p.name for p in root.iterdir())


def test_stale_lock_is_reported(tmp_path, run_cli, monkeypatch):
    monkeypatch.setattr(install, "LOCK_WAIT_S", 0.2)
    root = tmp_path / "proj"
    kb = clean_kb(root / "kb")
    target = write(root / "AGENTS.md", "# A\n")
    write(root / "AGENTS.md.tig-kb-lock", "999999")
    r = run_cli("install", target, "--kb", kb, "--root", root, "--apply", "--json")
    assert r.code == 2 and r.obj["code"] == "OUTPUT_EXISTS"
    assert target.read_text(encoding="utf-8") == "# A\n"


def test_plan_functions_roundtrip_fuzz():
    import random

    rnd = random.Random(1216)
    pieces = ["a", "b", "\n", "\r\n", "\r", " ", "\ufeff", "ع", "<!-- x -->", "#", "\t", "\n\n"]
    for _ in range(2000):
        s = "".join(rnd.choice(pieces) for _ in range(rnd.randint(0, 12)))
        if "\ufeff" in s[1:]:
            s = s[0] + s[1:].replace("\ufeff", "")
        new, action, _scan = install.plan_install(
            s, "kb", lambda nl, added: install.build_block("kb", "kb", kbmod.KbConfig(), nl, added_before=added))
        assert action == "appended" and new.startswith(s)
        back, act2 = install.plan_uninstall(new, "kb")
        assert act2 == "removed" and back == s, repr(s)


# --- doctor and bench adversarial ----------------------------------------------------------------

def test_doctor_prompt_cannot_add_arguments(tmp_path, run_cli, monkeypatch):
    kb = clean_kb(tmp_path / "kb")
    log = tmp_path / "agent.log"
    monkeypatch.setenv("FAKE_AGENT_LOG", str(log))
    evil = 'x" --evil "; rm -rf / & del /q * | echo $(whoami) `id` {cwd} [miss]'
    qs = write(tmp_path / "q.json", json.dumps([{"id": 1, "question": evil, "expect": {"contains": "zzz"}}]))
    cmd = f"{q(PY)} {q(str(FAKE_AGENT))} {{prompt}}"
    r = run_cli("doctor", kb, "--agent-cmd", cmd, "--questions", qs, "--yes", "--json")
    assert r.code == 0
    row = r.obj["result"]["questions"][0]
    assert len(row["argv"]) == 3 and row["outcome"] == "missed"
    assert json.loads(log.read_text(encoding="utf-8").splitlines()[0])["argv_len"] == 2


def test_doctor_prompt_on_stdin_and_bad_inputs(tmp_path, run_cli):
    kb = clean_kb(tmp_path / "kb")
    write(kb / "topics" / "alpha.md", note("Alpha", "kumquat\n"))
    qs = write(tmp_path / "q.json", json.dumps([{"id": 1, "question": "[find:kumquat]",
                                                 "expect": {"note": "topics/alpha.md"}}]))
    cmd = f"{q(PY)} {q(str(FAKE_AGENT))}"  # no {prompt}: the prompt goes to stdin
    r = run_cli("doctor", kb, "--agent-cmd", cmd, "--questions", qs, "--yes", "--json")
    assert r.code == 0 and r.obj["result"]["questions"][0]["outcome"] == "found"
    # Missing program: an error row, not a crash.
    r = run_cli("doctor", kb, "--agent-cmd", "definitely-not-a-program-xyz {prompt}", "--questions", qs,
                "--yes", "--json")
    assert r.code == 3 and r.obj["result"]["questions"][0]["outcome"] == "error"
    for bad in ([{"id": 1, "question": "x"}], [{"id": 1, "question": "x", "expect": {"note": "/abs.md"}}],
                [{"id": 1, "question": "x", "expect": {"note": "a.md", "contains": "b"}}],
                [{"id": 1, "question": "x", "expect": {"contains": "a"}}, {"id": 1, "question": "y",
                                                                           "expect": {"contains": "b"}}],
                {"not": "a list"}):
        write(qs, json.dumps(bad))
        r = run_cli("doctor", kb, "--agent-cmd", cmd, "--questions", qs, "--yes", "--json")
        assert r.code == 2 and r.obj["code"] == "INPUT_UNSUPPORTED", bad
    for template in ("", "   ", 'unclosed "quote'):
        r = run_cli("doctor", kb, "--agent-cmd", template, "--questions", qs, "--dry-run", "--json")
        assert r.code == 2


def test_doctor_source_line_scoring(tmp_path):
    from agent_kb.doctor import cited_notes

    kb_dir = clean_kb(tmp_path / "kb")
    write(kb_dir / "a.md", "root a\n")
    write(kb_dir / "sub" / "a.md", "sub a\n")
    k = kbmod.load(str(kb_dir))
    absdir = os.path.abspath(kb_dir)

    def c(ans: str) -> list:
        return cited_notes(ans, k, absdir)

    assert c("Answer.\nSOURCE: topics/alpha.md") == ["topics/alpha.md"]
    assert c("**SOURCE:** `topics\\alpha.md`.") == ["topics/alpha.md"]
    assert c("source: ./TOPICS/Alpha.md") == ["topics/alpha.md"]  # unique case-insensitive match
    assert c("SOURCE: " + os.path.join(absdir, "topics", "alpha.md")) == ["topics/alpha.md"]
    assert c("SOURCE: topics/alpha.md, topics/beta.md") == ["topics/alpha.md", "topics/beta.md"]
    assert c("SOURCE: sub/a.md") == ["sub/a.md"]  # not a.md
    assert c("I used a.md and topics/alpha.md, see above") == []  # mentions outside SOURCE lines
    assert c("SOURCE: none") == []
    assert c("SOURCE: topics/alpha.md.bak") == ["topics/alpha.md.bak"]


def test_doctor_with_instructions_file(tmp_path, run_cli):
    kb = clean_kb(tmp_path / "kb")
    instr = write(tmp_path / "MY.md", "# no block here\n")
    qs = write(tmp_path / "q.json", json.dumps([{"id": 1, "question": "[show]", "expect": {"contains": "no block"}}]))
    cmd = f"{q(PY)} {q(str(FAKE_AGENT))} {{prompt}}"
    r = run_cli("doctor", kb, "--agent-cmd", cmd, "--questions", qs, "--instructions", instr,
                "--instructions-name", "CLAUDE.md", "--yes", "--json")
    assert r.code == 0 and r.obj["result"]["questions"][0]["outcome"] == "found"
    assert any(w["code"] == "INSTRUCTIONS_NO_BLOCK" for w in r.obj["warnings"])
    assert '["CLAUDE.md"]' in r.obj["result"]["questions"][0]["answer_excerpt"]
    r = run_cli("doctor", kb, "--agent-cmd", cmd, "--questions", qs, "--instructions-name", "../x.md", "--yes",
                "--json")
    assert r.code == 2


def test_bench_bad_queries_and_engine_args(tmp_path, run_cli):
    kb = clean_kb(tmp_path / "kb")
    qs = tmp_path / "q.json"
    for bad in ([{"id": 1, "query": "x", "relevant": []}], [{"id": 1, "query": "", "relevant": ["a.md"]}],
                [{"id": 1, "query": "x", "relevant": ["../a.md"]}], [{"id": True, "query": "x", "relevant": ["a.md"]}],
                "nope"):
        write(qs, json.dumps(bad))
        r = run_cli("bench", kb, "--queries", qs, "--json")
        assert r.code == 2 and r.obj["code"] == "INPUT_UNSUPPORTED", bad
    write(qs, json.dumps([{"id": 1, "query": "x", "relevant": ["a.md"]}]))
    assert run_cli("bench", kb, "--queries", qs, "--engine", "command", "--json").code == 2
    assert run_cli("bench", kb, "--queries", qs, "--engine-cmd", "x", "--json").code == 2
    assert run_cli("bench", kb, "--queries", qs, "--k", "0", "--json").code == 2
    write(qs, "[]")
    r = run_cli("bench", kb, "--queries", qs, "--json")
    assert r.code == 0 and r.obj["status"] == "empty"


def test_bench_engine_timeout(tmp_path, run_cli):
    kb = clean_kb(tmp_path / "kb")
    qs = write(tmp_path / "q.json", json.dumps([{"id": 1, "query": "x", "relevant": ["START_HERE.md"]}]))
    cmd = f"{q(PY)} -c \"import time; time.sleep(60)\" {{query}}"
    t0 = time.perf_counter()
    r = run_cli("bench", kb, "--queries", qs, "--engine", "command", "--engine-cmd", cmd, "--timeout", "1", "--json")
    assert time.perf_counter() - t0 < 20
    assert r.code == 3 and "timed out" in r.obj["result"]["queries"][0]["error"]


# --- CLI contract --------------------------------------------------------------------------------

def test_cli_help_errors_and_internal(tmp_path, run_cli, monkeypatch):
    for args in (["--help"], ["lint", "--help"], ["install", "--help"], ["doctor", "--help"], ["bench", "--help"]):
        assert run_cli(*args).code == 0
    r = run_cli("--json")
    assert r.code == 2 and r.obj["code"] == "ARGUMENT_INVALID"
    r = run_cli("lint", "--json")
    assert r.code == 2 and r.obj["schema"] == "tig.error/v0" and "usage" in r.err
    r = run_cli("lint", tmp_path / "missing", "--json")
    assert r.code == 2 and r.obj["code"] == "INPUT_NOT_FOUND"
    f = write(tmp_path / "file.md", "x")
    r = run_cli("lint", f, "--json")
    assert r.code == 2 and r.obj["code"] == "INPUT_NOT_A_FILE"
    kb = clean_kb(tmp_path / "kb")

    def boom(*a, **k):
        raise RuntimeError("synthetic bug")

    monkeypatch.setattr(lint, "run", boom)
    r = run_cli("lint", kb, "--json")
    assert r.code == 1 and r.obj["code"] == "INTERNAL" and "Traceback" in r.err
    assert len(r.out.strip().splitlines()) == 1


def test_cli_subprocess_utf8_and_single_json(tmp_path):
    kb = clean_kb(tmp_path / "قاعدة")
    env = dict(os.environ, PYTHONPATH=str(SRC), PYTHONIOENCODING="cp1252")
    p = subprocess.run([PY, "-m", "agent_kb", "lint", str(kb), "--today", TODAY, "--json"], capture_output=True,
                       env=env, timeout=60)
    assert p.returncode == 0, p.stderr
    obj = json.loads(p.stdout.decode("utf-8"))
    assert obj["input"]["path"] == str(kb)
    p = subprocess.run([PY, "-m", "agent_kb", "lint", str(kb), "--today", TODAY], capture_output=True, env=env,
                       timeout=60)
    assert p.returncode == 0 and b"3 notes" in p.stdout
