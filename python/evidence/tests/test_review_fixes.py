"""Regression tests for the independent review of Stream C (one section per review item)."""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

import pytest

from conftest import base_record, git, sha256_bytes, write_artifact, write_record
from evidence_core import verify_record
from evidence_core.paths import path_problem
from evidence_core.schema import Validator, load_record_schema

DATA42 = b"0123456789" * 4 + b"ab"


def _fake_claim(art_path: str, value=42, tolerance=None, measure="byte_count"):
    m = {"name": "bytes", "value": value, "unit": "B"}
    if tolerance is not None:
        m["tolerance"] = tolerance
    return {"statement": "s", "kind": "measurement", "metrics": [m],
            "verifier": {"name": "test.fake_measure",
                         "params": {"artifact": art_path, "measure": measure, "metric": "bytes"}}}


# -- 1. linear-time depth check ------------------------------------------------------------------

PATHOLOGICAL = {
    "escaped_quotes_unterminated": lambda n: '"' + '\\"' * n,
    "backslashes_unterminated": lambda n: '"' + "\\\\" * n,
    "escaped_quotes_in_array": lambda n: '["' + '\\"' * n,
    "many_short_strings": lambda n: "[" + '"\\"",' * n,
    "quotes_only": lambda n: '"' * (2 * n),
}


@pytest.mark.parametrize("case", sorted(PATHOLOGICAL))
def test_depth_check_is_linear_on_1mb_input(tmp_path, run_cli, case):
    text = PATHOLOGICAL[case](512 * 1024)  # about 1 MB
    assert len(text) >= 1_000_000
    p = tmp_path / "dos.json"
    p.write_text(text, encoding="utf-8")
    t0 = time.perf_counter()
    r = run_cli("validate", "--json", p)
    elapsed = time.perf_counter() - t0
    assert r.code == 2 and r.obj["code"] == "EVIDENCE_INVALID", r.out[:300]
    assert elapsed < 2.0, f"{case}: {elapsed:.2f} s"


def test_depth_check_linear_for_json_metric_artifacts(tmp_path, run_cli):
    root = tmp_path / "root"
    root.mkdir()
    art = write_artifact(root, "m.json", ('"' + '\\"' * 512 * 1024).encode())
    rec = base_record(artifacts=[art], claim={
        "statement": "s", "kind": "measurement", "metrics": [{"name": "n", "value": 1, "unit": ""}],
        "verifier": {"name": "json.metric", "params": {"artifact": "m.json", "pointer": "/x", "metric": "n"}}})
    t0 = time.perf_counter()
    r = run_cli("verify", "--json", write_record(tmp_path / "r.json", rec), "--root", root, "--rerun")
    assert time.perf_counter() - t0 < 2.0
    assert r.code == 3 and r.obj["result"]["claim_verified"] is None


def test_depth_check_still_counts_correctly():
    from evidence_core.jsonload import JSONLoadError, loads_strict
    assert loads_strict('{"a": "[[[[\\"]]]", "b": [[1]]}')["b"] == [[1]]  # brackets in strings ignored
    assert loads_strict("[" * 64 + "]" * 64) is not None
    with pytest.raises(JSONLoadError) as e:
        loads_strict('["\\\\", ' + "[" * 64 + "]" * 64 + "]")  # escaped backslash ends cleanly
    assert e.value.code == "JSON_TOO_DEEP"


# -- 2. no filter drivers or hooks from the checked repository -----------------------------------

def _sh_quote(s: str) -> str:
    return "'" + s.replace("'", "'\\''") + "'"


def test_check_build_never_runs_repo_filters(tmp_path, run_cli, git_exe, fake_measure):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(git_exe, repo, "init", "-q")
    (repo / ".gitattributes").write_text("* filter=evil\n", encoding="utf-8")
    (repo / "data.bin").write_bytes(DATA42)
    (repo / "other.txt").write_text("v1\n", encoding="utf-8")
    git(git_exe, repo, "add", "-A")
    git(git_exe, repo, "commit", "-q", "-m", "one")  # no driver configured yet: plain commit
    rec = base_record(artifacts=[{"path": "data.bin", "sha256": sha256_bytes(DATA42), "size": 42}],
                      claim=_fake_claim("data.bin"),
                      build={"vcs": "git", "commit": git(git_exe, repo, "rev-parse", "HEAD"),
                             "tree": git(git_exe, repo, "rev-parse", "HEAD^{tree}")})
    path = write_record(tmp_path / "rec.json", rec)

    # Now arm the repository: a clean filter and an fsmonitor hook that each create a marker.
    exe = Path(sys.executable).as_posix()
    filter_marker = tmp_path / "FILTER_RAN"
    fsmon_marker = tmp_path / "FSMONITOR_RAN"
    filter_cmd = f"{_sh_quote(exe)} -c \"open({filter_marker.as_posix()!r},'w').close(); " \
                 f"import sys; sys.stdout.write(sys.stdin.read())\""
    fsmon_cmd = f"{_sh_quote(exe)} -c \"open({fsmon_marker.as_posix()!r},'w').close()\""
    git(git_exe, repo, "config", "filter.evil.clean", filter_cmd)
    git(git_exe, repo, "config", "core.fsmonitor", fsmon_cmd)
    # Make the index stat information stale so that a status refresh would run the clean filter.
    (repo / "other.txt").write_text("v1\n", encoding="utf-8")
    (repo / "data.bin").write_bytes(DATA42)
    time.sleep(1.1)

    for flags in (["--check-build"], ["--strict-build"], ["--check-build", "--rerun"]):
        r = run_cli("verify", "--json", path, "--root", repo, *flags)
        assert r.code in (0, 3), (flags, r.out)
        assert r.obj["result"]["build_matches"] is True
        assert not filter_marker.exists(), flags
        assert not fsmon_marker.exists(), flags

    # Sanity: the trap is live, so the test above proves something. A plain `git status` runs it.
    import subprocess
    subprocess.run([git_exe, "status", "--porcelain"], cwd=repo, capture_output=True, timeout=60)
    if not (filter_marker.exists() or fsmon_marker.exists()):
        pytest.fail("the hostile repository did not trigger git itself; the regression test is not meaningful")


# -- 3. --check-build that cannot confirm the build is partial --------------------------------

def test_check_build_mismatch_or_unavailable_is_partial(tmp_path, run_cli, fake_measure):
    root = tmp_path / "root"
    root.mkdir()
    art = write_artifact(root, "a.bin", DATA42)
    path = write_record(tmp_path / "r.json", base_record(artifacts=[art], claim=_fake_claim("a.bin")))
    r = run_cli("verify", "--json", path, "--root", root, "--rerun")
    assert r.code == 0 and r.obj["status"] == "ok"
    r = run_cli("verify", "--json", path, "--root", root, "--rerun", "--check-build")
    assert r.code == 3, r.out
    assert r.obj["status"] == "partial"
    assert r.obj["result"]["claim_verified"] is True
    assert "BUILD_UNAVAILABLE" in {w["code"] for w in r.obj["warnings"]}
    r = run_cli("verify", "--json", path, "--root", root, "--rerun", "--strict-build")
    assert r.code == 7 and r.obj["status"] == "failed"


# -- 4 and 5. schema pattern agrees with the code; 8.3 short names; case-insensitive duplicates ---

UNSAFE_CORPUS = [
    "..", ".", "../x", "a/../x", "a/..", "./a", "a/./b", "a//b", "/a", "a/", "/", "//x",
    "C:/x", "C:\\x", "c:x", "a:b", "a\\b", "\\\\srv\\share", "a\x00b", "a\x1fb", "a\x7fb",
    "trailing.", "a/b.", "space ", "a/b /c", "...",
    "con", "CON", "Con.txt", "nul.tar.gz", "a/aux", "AUX .txt", "prn", "com1", "COM9.log", "lpt3",
    "LPT1.txt", "com\u00b9", "conin$", "CONOUT$.x", "a/NUL/b",
    "PROGRA~1", "a/FOO~12.txt", "x~0", "dir~9/file",
]
SAFE_CORPUS = [
    "a", "a.txt", "dir/sub/file.bin", ".hidden", "a.b.c", "con_trol.txt", "console", "com10", "lpt0",
    "nulls/x", "a~b", "~x", "x~", "~", "donn\u00e9es/\u65e5\u672c \u2713.bin", "a b/c d", ".a/.b",
]


def _relpath_pattern() -> re.Pattern:
    schema = load_record_schema()
    pat = schema["$defs"]["relpath"]["pattern"]
    v = Validator(schema)
    return v._compile(pat, "#/$defs/relpath")  # the same translation the validator applies


def test_schema_relpath_pattern_matches_code_rules():
    rx = _relpath_pattern()
    for p in UNSAFE_CORPUS:
        assert path_problem(p) is not None, f"code accepts {p!r}"
        assert not rx.search(p), f"schema pattern accepts {p!r}"
    for p in SAFE_CORPUS:
        assert path_problem(p) is None, f"code rejects {p!r}: {path_problem(p)}"
        assert rx.search(p), f"schema pattern rejects {p!r}"


def test_schema_relpath_pattern_is_fast_on_long_paths():
    rx = _relpath_pattern()
    for p in ("a" * 4000 + ".", ("ab/" * 1300) + "x.", ("a" * 200 + "/") * 20 + "con", "a" * 100000 + "~"):
        t0 = time.perf_counter()
        rx.search(p)
        assert time.perf_counter() - t0 < 0.5, p[:20]


def test_schema_package_copy_identical_bytes():
    repo_schema = Path(__file__).resolve().parents[3] / "schemas" / "evidence-record.v0.schema.json"
    if not repo_schema.exists():
        pytest.skip("not running inside the repository")
    pkg = Path(__file__).resolve().parents[1] / "src" / "evidence_core" / "evidence-record.v0.schema.json"
    assert repo_schema.read_bytes() == pkg.read_bytes()


@pytest.mark.parametrize("p", ["PROGRA~1/app.exe", "docs/REPORT~2.PDF", "a/b~0"])
def test_short_name_segments_rejected(tmp_path, run_cli, p):
    r = run_cli("validate", "--json", write_record(tmp_path / "r.json", base_record(
        artifacts=[{"path": p, "sha256": "ab" * 32, "size": 1}])))
    assert r.code == 2 and "PATH_UNSAFE" in r.problem_codes()


def test_case_variant_duplicates_rejected(tmp_path, run_cli):
    arts = [{"path": "Data/Report.BIN", "sha256": "ab" * 32, "size": 1},
            {"path": "data/report.bin", "sha256": "cd" * 32, "size": 2},
            {"path": "STRASSE.txt", "sha256": "ef" * 32, "size": 3},
            {"path": "stra\u00dfe.txt", "sha256": "01" * 32, "size": 4}]  # casefold: \u00df -> ss
    r = run_cli("validate", "--json", write_record(tmp_path / "r.json", base_record(artifacts=arts)))
    assert r.code == 2
    dups = [p for p in r.obj["details"]["problems"] if p["code"] == "DUPLICATE_ARTIFACT_PATH"]
    assert {d["path"] for d in dups} == {"/artifacts/1/path", "/artifacts/3/path"}


# -- 6. directory in place of an artifact: see test_adversarial.test_artifact_is_directory_or_device

# -- 7. tolerance larger than the claimed value ---------------------------------------------------

@pytest.mark.parametrize("value,tol,exit_code,warned", [
    (42, 50, 3, True),     # tolerance > |value|: verified but only partial
    (42, 42, 0, False),    # equal is not larger
    (42, 1, 0, False),
    (42.0, 0.0, 0, False),
    (40, 2, 0, False),
])
def test_tolerance_large_warning(tmp_path, run_cli, fake_measure, value, tol, exit_code, warned):
    root = tmp_path / "root"
    root.mkdir()
    art = write_artifact(root, "a.bin", DATA42)
    path = write_record(tmp_path / "r.json", base_record(artifacts=[art], claim=_fake_claim("a.bin", value, tol)))
    r = run_cli("verify", "--json", path, "--root", root, "--rerun")
    assert r.code == exit_code, r.out
    assert r.obj["result"]["claim_verified"] is True
    assert ("TOLERANCE_LARGE" in {w["code"] for w in r.obj["warnings"]}) is warned


def test_tolerance_on_zero_and_negative_claims(tmp_path, run_cli, custom_value_verifier):
    root = tmp_path / "root"
    root.mkdir()
    art = write_artifact(root, "a.bin", b"x")
    for value, tol, measured, exit_code in [(0, 0.1, 0, 3), (0, 0, 0, 0), (-5, 6, -5, 3), (-5, 1, -5, 0),
                                            (0, 0.1, 1, 7)]:
        claim = {"statement": "s", "kind": "measurement",
                 "metrics": [{"name": "n", "value": value, "unit": "", "tolerance": tol}],
                 "verifier": {"name": "t.const", "params": {"v": measured}}}
        path = write_record(tmp_path / "r.json", base_record(artifacts=[art], claim=claim))
        r = run_cli("verify", "--json", path, "--root", root, "--rerun")
        assert r.code == exit_code, (value, tol, measured, r.out)
        if exit_code == 3:
            assert "TOLERANCE_LARGE" in {w["code"] for w in r.obj["warnings"]}


@pytest.fixture
def custom_value_verifier():
    from evidence_core import verifiers
    verifiers.register("t.const", {"type": "object", "required": ["v"], "properties": {"v": {"type": "number"}}},
                       lambda p, r: {"n": p["v"]}, replace=True)
    yield
    verifiers.unregister("t.const")


# -- 8. empty --root ------------------------------------------------------------------------------

def test_empty_root_is_argument_invalid(tmp_path, run_cli):
    path = write_record(tmp_path / "r.json", base_record())
    r = run_cli("verify", "--json", path, "--root", "")
    assert r.code == 2 and r.obj["code"] == "ARGUMENT_INVALID"
    r = run_cli("new", "--json", "--claim", "c", "--root", "", "--no-git", "--out", tmp_path / "n.json")
    assert r.code == 2 and r.obj["code"] == "ARGUMENT_INVALID"
    assert not (tmp_path / "n.json").exists()
    rep = verify_record(json.loads(path.read_text(encoding="utf-8")), "")
    assert rep.exit_code == 2 and rep.error_code == "ARGUMENT_INVALID"
