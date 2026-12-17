"""Required acceptance tests (specs/evidence.md section 4), one function per required name."""
from __future__ import annotations

import hashlib
import itertools
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import RULE_CASES, base_record, git, make_escape_link, run_subprocess, sha256_bytes, write_artifact, write_record
from evidence_core import canonical_bytes, compute_record_id
from evidence_core.canonical import with_record_id

DATA42 = b"0123456789" * 4 + b"ab"  # 42 bytes


def _measured_record(tmp_path: Path, claimed: int = 42, verifier: str = "test.fake_measure",
                     **extra) -> tuple[Path, Path]:
    root = tmp_path / "root"
    root.mkdir()
    art = write_artifact(root, "out/data.bin", DATA42)
    rec = base_record(
        claim={"statement": f"data.bin has {claimed} bytes", "kind": "measurement",
               "metrics": [{"name": "bytes", "value": claimed, "unit": "B"}],
               "verifier": {"name": verifier,
                            "params": {"artifact": "out/data.bin", "measure": "byte_count", "metric": "bytes"}}},
        artifacts=[art], status="verified", evidence_label="PLAYED", device={"class": "desktop"}, **extra)
    return write_record(tmp_path / "rec.json", rec), root


def test_roundtrip_new_validate_verify(tmp_path, run_cli, fake_measure):
    root = tmp_path / "root"
    root.mkdir()
    write_artifact(root, "out/data.bin", DATA42)
    out = tmp_path / "records" / "rec.json"
    r = run_cli("new", "--json", "--claim", "data.bin has 42 bytes", "--kind", "measurement",
                "--status", "verified", "--label", "PLAYED", "--device-class", "desktop",
                "--metric", "bytes", "42", "B", "--verifier", "test.fake_measure",
                "--verifier-params", json.dumps({"artifact": "out/data.bin", "measure": "byte_count", "metric": "bytes"}),
                "--root", root, "--artifact", "out/data.bin", "--no-git", "--out", out)
    assert r.code == 0, r.out + r.err
    env = r.obj
    assert env["schema"] == "tig.evidence-result/v0" and env["status"] == "ok"
    rec = json.loads(out.read_text(encoding="utf-8"))
    assert rec["record_id"] == env["result"]["record_id"] == compute_record_id(rec)
    assert rec["artifacts"] == [{"path": "out/data.bin", "sha256": sha256_bytes(DATA42), "size": 42}]

    r = run_cli("validate", "--json", out)
    assert r.code == 0, r.out
    assert r.obj["result"]["valid"] is True

    r = run_cli("verify", "--json", out, "--root", root, "--rerun")
    assert r.code == 0, r.out
    res = r.obj["result"]
    assert res["valid"] is True and res["identity_verified"] is True
    assert res["claim_verified"] is True
    assert res["measured"] == {"bytes": 42}
    assert r.obj["status"] == "ok"

    # Human mode works too.
    r = run_cli("verify", out, "--root", root, "--rerun")
    assert r.code == 0 and "claim_verified: True" in r.out


@pytest.mark.parametrize("mutation", [
    ("claim", lambda r: r["claim"].__setitem__("statement", r["claim"]["statement"] + "!")),
    ("status", lambda r: r.__setitem__("status", "experimental")),
    ("created_at", lambda r: r.__setitem__("created_at", "2026-12-16T10:00:01Z")),
    ("device", lambda r: r["device"].__setitem__("os", "x")),
    ("artifact sha", lambda r: r["artifacts"][0].__setitem__("sha256", "0" * 64)),
    ("artifact size", lambda r: r["artifacts"][0].__setitem__("size", 41)),
    ("metric", lambda r: r["claim"]["metrics"][0].__setitem__("value", 43)),
    ("metric float", lambda r: r["claim"]["metrics"][0].__setitem__("value", 42.0)),
    ("notes added", lambda r: r.__setitem__("notes", "")),
    ("record_id", lambda r: r.__setitem__("record_id", "f" * 64)),
])
def test_record_id_tamper_detected(tmp_path, run_cli, mutation):
    rec_path, root = _measured_record(tmp_path)
    rec = json.loads(rec_path.read_text(encoding="utf-8"))
    mutation[1](rec)
    write_record(rec_path, rec)
    r = run_cli("validate", "--json", rec_path)
    assert r.code == 2
    assert r.obj["code"] == "EVIDENCE_INVALID"
    assert "R5" in r.problem_codes()
    r = run_cli("verify", "--json", rec_path, "--root", root, "--rerun")
    assert r.code == 2 and "R5" in r.problem_codes()


def test_artifact_tamper_detected(tmp_path, run_cli, fake_measure):
    rec_path, root = _measured_record(tmp_path)
    p = root / "out" / "data.bin"
    for offset in (0, 20, 41):
        data = bytearray(DATA42)
        data[offset] ^= 0x01
        p.write_bytes(bytes(data))
        for flags in ([], ["--rerun"], ["--check-build"]):
            r = run_cli("verify", "--json", rec_path, "--root", root, *flags)
            assert r.code == 7, (offset, flags, r.out)
            assert r.obj["status"] == "failed"
            assert "EVIDENCE_TAMPERED" in r.problem_codes()
            assert r.obj["result"]["identity_verified"] is False
            assert r.obj["result"]["claim_verified"] is not True


def test_artifact_size_and_missing(tmp_path, run_cli, fake_measure):
    rec_path, root = _measured_record(tmp_path)
    p = root / "out" / "data.bin"
    p.write_bytes(DATA42[:-1])  # truncated
    r = run_cli("verify", "--json", rec_path, "--root", root, "--rerun")
    assert r.code == 7 and "EVIDENCE_TAMPERED" in r.problem_codes()
    assert "size" in json.dumps(r.obj["result"]["problems"])
    p.write_bytes(DATA42 + b"x")  # extended
    r = run_cli("verify", "--json", rec_path, "--root", root, "--rerun")
    assert r.code == 7 and "EVIDENCE_TAMPERED" in r.problem_codes()
    p.unlink()  # missing
    r = run_cli("verify", "--json", rec_path, "--root", root, "--rerun")
    assert r.code == 7 and "EVIDENCE_TAMPERED" in r.problem_codes()
    assert "missing" in json.dumps(r.obj["result"]["problems"])


def test_fabricated_claim_rejected(tmp_path, run_cli, fake_measure):
    rec_path, root = _measured_record(tmp_path, claimed=100)
    r = run_cli("verify", "--json", rec_path, "--root", root, "--rerun")
    assert r.code == 7, r.out
    res = r.obj["result"]
    assert "CLAIM_FAILED" in r.problem_codes()
    assert res["identity_verified"] is True  # the hashes are honest; the claim is not
    assert res["claim_verified"] is False
    assert res["measured"] == {"bytes": 42}
    # CSV mean: claim 100, the numbers in the artifact average 42.
    root2 = tmp_path / "csv"
    root2.mkdir()
    art = write_artifact(root2, "m.csv", b"40,44\n41,43\n")
    rec = base_record(claim={"statement": "mean is 100", "kind": "measurement",
                             "metrics": [{"name": "mean", "value": 100, "unit": "ms", "tolerance": 0.5}],
                             "verifier": {"name": "test.fake_measure",
                                          "params": {"artifact": "m.csv", "measure": "csv_mean", "metric": "mean"}}},
                      artifacts=[art])
    write_record(tmp_path / "csv.json", rec)
    r = run_cli("verify", "--json", tmp_path / "csv.json", "--root", root2, "--rerun")
    assert r.code == 7 and "CLAIM_FAILED" in r.problem_codes()
    assert r.obj["result"]["measured"] == {"mean": 42.0}


def test_hash_only_not_claim_verified(tmp_path, run_cli):
    root = tmp_path / "root"
    root.mkdir()
    art = write_artifact(root, "a.txt", b"hello")
    rec = base_record(artifacts=[art], status="verified", evidence_label="PLAYED", device={"class": "physical"})
    write_record(tmp_path / "r.json", rec)
    for flags in ([], ["--rerun"]):
        r = run_cli("verify", "--json", tmp_path / "r.json", "--root", root, *flags)
        assert r.code == 3, r.out
        res = r.obj["result"]
        assert res["identity_verified"] is True
        assert res["claim_verified"] is None
        assert r.obj["status"] == "partial"
    # The identity-only built-in verifier never sets claim_verified either.
    rec = base_record(artifacts=[art], claim={"statement": "a.txt is the build output", "kind": "observation",
                                              "verifier": {"name": "file.sha256", "params": {"artifact": "a.txt"}}})
    write_record(tmp_path / "r2.json", rec)
    r = run_cli("verify", "--json", tmp_path / "r2.json", "--root", root, "--rerun")
    assert r.code == 3
    assert r.obj["result"]["identity_verified"] is True
    assert r.obj["result"]["claim_verified"] is None
    assert "IDENTITY_ONLY" in {w["code"] for w in r.obj["warnings"]}


def test_json_metric_low_independence(tmp_path, run_cli):
    root = tmp_path / "root"
    root.mkdir()
    art = write_artifact(root, "report.json", json.dumps({"results": {"fps": [30, 59.5]}}).encode())
    claim = {"statement": "fps is 59.5", "kind": "measurement",
             "metrics": [{"name": "fps", "value": 59.5, "unit": "1/s"}],
             "verifier": {"name": "json.metric", "params": {"artifact": "report.json", "pointer": "/results/fps/1",
                                                            "metric": "fps"}}}
    write_record(tmp_path / "r.json", base_record(claim=claim, artifacts=[art]))
    r = run_cli("verify", "--json", tmp_path / "r.json", "--root", root, "--rerun")
    assert r.code == 3, r.out
    assert r.obj["result"]["claim_verified"] is None
    assert r.obj["result"]["measured"] == {"fps": 59.5}
    assert "INDEPENDENCE_LOW" in {w["code"] for w in r.obj["warnings"]}
    # A record that contradicts its own report still fails.
    claim["metrics"][0]["value"] = 120
    write_record(tmp_path / "r2.json", base_record(claim=claim, artifacts=[art]))
    r = run_cli("verify", "--json", tmp_path / "r2.json", "--root", root, "--rerun")
    assert r.code == 7 and "CLAIM_FAILED" in r.problem_codes()


def test_unknown_verifier_unverifiable(tmp_path, run_cli):
    rec_path, root = _measured_record(tmp_path, verifier="media.motion-events")
    for flags in ([], ["--rerun"], ["--rerun", "--check-build"]):
        r = run_cli("verify", "--json", rec_path, "--root", root, *flags)
        assert r.code == 3, (flags, r.out)
        assert r.code != 0
        assert r.obj["result"]["claim_verified"] is None
    r = run_cli("verify", "--json", rec_path, "--root", root, "--rerun")
    assert "EVIDENCE_UNVERIFIABLE" in {w["code"] for w in r.obj["warnings"]}


def _all_flag_combinations():
    flags = ["--rerun", "--check-build", "--strict-build"]
    for n in range(len(flags) + 1):
        yield from itertools.combinations(flags, n)


def test_never_executes_record_commands(tmp_path, run_cli, fake_measure, monkeypatch):
    marker = tmp_path / "PWNED"
    payload = f"open({str(marker)!r},'w').close()"
    argv = [sys.executable, "-c", payload]
    root = tmp_path / "root"
    root.mkdir()
    art = write_artifact(root, "a.bin", DATA42)
    receipt = {"kind": "tool-run", "tool": "python", "argv": argv, "exit_code": 0,
               "started": "2026-12-16T10:00:00Z", "ended": "2026-12-16T10:00:01Z",
               "summary": {"cmd": payload, "shell": f"python -c \"{payload}\""}}
    records = {
        "measured": base_record(artifacts=[art], receipts=[receipt], claim={
            "statement": "42 bytes", "kind": "test-run", "metrics": [{"name": "bytes", "value": 42, "unit": "B"}],
            "verifier": {"name": "test.fake_measure", "params": {"artifact": "a.bin", "measure": "byte_count",
                                                                   "metric": "bytes"}}}),
        "verifier_named_like_a_command": base_record(artifacts=[art], receipts=[receipt], claim={
            "statement": "x", "kind": "test-run",
            "verifier": {"name": sys.executable, "params": {"argv": argv, "cmd": payload}}}),
        "subprocess_name": base_record(artifacts=[art], receipts=[receipt], claim={
            "statement": "x", "kind": "test-run",
            "verifier": {"name": "subprocess.run", "params": {"args": argv}}}),
        "no_verifier": base_record(receipts=[receipt], notes=payload),
    }

    real_popen = subprocess.Popen
    calls: list[list[str]] = []

    class SpyPopen(real_popen):  # type: ignore[misc, valid-type]
        def __init__(self, args, *a, **k):
            calls.append(list(args) if not isinstance(args, (str, bytes)) else [args])
            super().__init__(args, *a, **k)

    monkeypatch.setattr(subprocess, "Popen", SpyPopen)
    for name in ("system", "startfile", "execv", "execve", "execvp", "spawnv", "spawnl", "popen"):
        if hasattr(os, name):
            monkeypatch.setattr(os, name, lambda *a, **k: pytest.fail(f"os.{name} called"), raising=False)

    for name, rec in records.items():
        path = write_record(tmp_path / f"{name}.json", rec)
        r = run_cli("validate", "--json", path)
        assert r.code in (0, 2), r.out
        for combo in _all_flag_combinations():
            r = run_cli("verify", "--json", path, "--root", root, *combo)
            assert r.code in (0, 2, 3, 7), (name, combo, r.out)
            assert not marker.exists(), (name, combo)
    for c in calls:  # the only subprocess ever started is git, for --check-build
        assert os.path.basename(c[0]).lower().startswith("git"), c
        assert payload not in c and c[0] != sys.executable
    assert not marker.exists()

    # The real CLI in a fresh interpreter, too.
    path = tmp_path / "measured.json"
    for combo in _all_flag_combinations():
        cp = run_subprocess("verify", "--json", path, "--root", root, *combo)
        assert cp.returncode in (2, 3, 7), cp.stdout + cp.stderr
        assert not marker.exists()


def test_unsafe_artifact_paths(tmp_path, run_cli):
    root = tmp_path / "root"
    root.mkdir()
    write_artifact(root, "ok.bin", b"x")
    (tmp_path / "x").write_bytes(b"outside")
    bad = ["../x", "/etc/passwd", "C:\\x", "C:/x", "c:x", "a\\b", "a\x00b", "a/../../x", "./a", "a//b",
           "a/", "\\\\server\\share\\x", "con.txt", "a/aux", "ok.bin:stream", "a/b. ", "", "..", "\x07"]
    for p in bad:
        rec = base_record(artifacts=[{"path": p, "sha256": sha256_bytes(b"x"), "size": 1}])
        path = write_record(tmp_path / "r.json", rec)
        r = run_cli("validate", "--json", path)
        assert r.code == 2, repr(p)
        assert r.obj["code"] == "EVIDENCE_INVALID"
        assert "PATH_UNSAFE" in r.problem_codes() or "SCHEMA" in r.problem_codes(), (p, r.obj)
        r = run_cli("verify", "--json", path, "--root", root)
        assert r.code == 2, repr(p)
        assert not (tmp_path / "PWNED").exists()
    # `new` refuses the same paths.
    for p in ["../x", "a\\b", "/etc/passwd"]:
        r = run_cli("new", "--json", "--claim", "c", "--root", root, "--artifact", p, "--no-git",
                    "--out", tmp_path / "n.json")
        # an --artifact argument is an input: ARGUMENT_INVALID (DX item 11; was OUTPUT_UNSAFE)
        assert r.code == 2 and r.obj["code"] == "ARGUMENT_INVALID", (p, r.out)
        assert r.obj["details"]["reason"] == "unsafe_path" and r.obj["details"]["path"] == p
        assert not (tmp_path / "n.json").exists()

    # A link inside the root that points outside it: a symlink, or a Windows junction when
    # symlinks need privileges this account does not have.
    rel = make_escape_link(root, tmp_path / "outside")
    if rel is None:
        pytest.skip("neither symlinks nor junctions are available (the string-level cases above ran)")
    rec = base_record(artifacts=[{"path": rel, "sha256": sha256_bytes(b"outside"), "size": 7}])
    path = write_record(tmp_path / "r.json", rec)
    r = run_cli("verify", "--json", path, "--root", root)
    assert r.code == 2, r.out
    assert "PATH_UNSAFE" in r.problem_codes()
    r = run_cli("new", "--json", "--claim", "c", "--root", root, "--artifact", rel, "--no-git",
                "--out", tmp_path / "n.json")
    assert r.code == 2 and r.obj["code"] == "ARGUMENT_INVALID" and r.obj["details"]["reason"] == "unsafe_path"
    assert not (tmp_path / "n.json").exists()


def _rule_record(**kw):
    return base_record(**kw)


@pytest.mark.parametrize("case", sorted(RULE_CASES))
def test_rules_r1_to_r4(tmp_path, run_cli, case):
    overrides, expected = RULE_CASES[case]
    path = write_record(tmp_path / "r.json", _rule_record(**overrides))
    r = run_cli("validate", "--json", path)
    assert r.code == 2, r.out
    assert r.problem_codes() == expected, r.obj["details"]["problems"]


def test_rules_r1_to_r4_all_listed(tmp_path, run_cli):
    rec = _rule_record(status="production", evidence_label="NOT_TESTED", device={"class": "emulator"},
                       extra_field=1)
    path = write_record(tmp_path / "r.json", rec)
    r = run_cli("validate", "--json", path)
    assert r.code == 2
    problems = r.obj["details"]["problems"]
    codes = [p["code"] for p in problems]
    assert {"R1", "R3", "R4", "R6"} <= set(codes)
    assert codes.count("R1") == 3  # live, label and device are each reported
    # A valid counterpart passes, so the failures above are caused by the rules alone.
    ok = _rule_record(status="production", evidence_label="PLAYED", device={"class": "physical"},
                      live={"build_id": "b1", "source": "analytics", "window_start": "2026-12-01T00:00:00Z",
                            "window_end": "2026-12-02T00:00:00Z"})
    r = run_cli("validate", "--json", write_record(tmp_path / "ok.json", ok))
    assert r.code == 0, r.out


def test_strict_unknown_fields(tmp_path, run_cli):
    r = run_cli("validate", "--json", write_record(tmp_path / "a.json", base_record(extra=1)))
    assert r.code == 2 and "R6" in r.problem_codes()
    r = run_cli("validate", "--json", write_record(tmp_path / "b.json", base_record(
        claim={"statement": "s", "kind": "observation", "secret_cmd": "rm -rf /"})))
    assert r.code == 2 and "UNKNOWN_FIELD" in r.problem_codes()
    r = run_cli("validate", "--json", write_record(tmp_path / "c.json", base_record(notes="free text \u2713")))
    assert r.code == 0


def test_build_identity_git(tmp_path, run_cli, git_exe, fake_measure):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(git_exe, repo, "init", "-q")
    (repo / "data.bin").write_bytes(DATA42)
    (repo / "other.txt").write_text("v1\n", encoding="utf-8")
    git(git_exe, repo, "add", "-A")
    git(git_exe, repo, "commit", "-q", "-m", "one")
    head = git(git_exe, repo, "rev-parse", "HEAD")
    tree = git(git_exe, repo, "rev-parse", "HEAD^{tree}")
    common = ["new", "--json", "--claim", "42 bytes", "--kind", "measurement", "--metric", "bytes", "42", "B",
              "--verifier", "test.fake_measure",
              "--verifier-params", json.dumps({"artifact": "data.bin", "measure": "byte_count", "metric": "bytes"}),
              "--root", repo, "--artifact", "data.bin"]
    r = run_cli(*common, "--out", tmp_path / "clean.json")
    assert r.code == 0, r.out
    clean = json.loads((tmp_path / "clean.json").read_text(encoding="utf-8"))
    assert clean["build"]["vcs"] == "git"
    assert clean["build"]["commit"] == head
    assert clean["build"]["tree"] == tree
    assert clean["build"]["dirty"] is False

    (repo / "other.txt").write_text("v2\n", encoding="utf-8")
    r = run_cli(*common, "--out", tmp_path / "dirty.json")
    assert r.code == 0
    assert json.loads((tmp_path / "dirty.json").read_text(encoding="utf-8"))["build"]["dirty"] is True

    # Same commit: --check-build matches.
    r = run_cli("verify", "--json", tmp_path / "clean.json", "--root", repo, "--rerun", "--check-build")
    assert r.code == 0, r.out
    assert r.obj["result"]["build_matches"] is True

    git(git_exe, repo, "commit", "-q", "-am", "two")
    r = run_cli("verify", "--json", tmp_path / "clean.json", "--root", repo, "--rerun", "--check-build")
    # Lead decision (review fix 3): a mismatch is a warning, and the run is only partial (exit 3),
    # even though the claim itself re-measured correctly.
    assert r.code == 3, r.out
    assert r.obj["status"] == "partial"
    assert r.obj["result"]["build_matches"] is False
    assert r.obj["result"]["claim_verified"] is True
    assert "BUILD_MISMATCH" in {w["code"] for w in r.obj["warnings"]}

    r = run_cli("verify", "--json", tmp_path / "clean.json", "--root", repo, "--rerun", "--strict-build")
    assert r.code == 7, r.out
    errs = [p for p in r.obj["result"]["problems"] if p["code"] == "BUILD_MISMATCH"]
    assert errs and all(p["severity"] == "error" for p in errs)

    # No repository at all: vcs none.
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "data.bin").write_bytes(DATA42)
    r = run_cli("new", "--json", "--claim", "c", "--root", plain, "--artifact", "data.bin",
                "--out", tmp_path / "plain.json")
    assert r.code == 0
    # (if the temp folder itself sits in a repository this reads that one; both are valid records)
    assert r.obj["result"]["build"]["vcs"] in ("none", "git")
    r = run_cli("new", "--json", "--claim", "c", "--root", plain, "--artifact", "data.bin", "--no-git",
                "--out", tmp_path / "plain2.json")
    assert r.obj["result"]["build"] == {"vcs": "none"}


def test_canonical_json_stable():
    a = {"schema": "tig.evidence-record/v0", "created_at": "2026-12-16T10:00:00Z",
         "claim": {"statement": "caf\u00e9 \u65e5\u672c \U0001F600 e\u0301", "kind": "measurement",
                   "metrics": [{"name": "x", "value": 0.1, "unit": "s"},
                               {"name": "y", "value": 1e-7, "unit": "s", "tolerance": 1.5e300},
                               {"name": "z", "value": -0.0, "unit": ""}]},
         "status": "experimental", "evidence_label": "NOT_TESTED", "device": {"class": "none"},
         "build": {"vcs": "none"}}
    b = {k: a[k] for k in reversed(list(a))}
    b["claim"] = {k: a["claim"][k] for k in reversed(list(a["claim"]))}
    assert compute_record_id(a) == compute_record_id(b)
    assert canonical_bytes(a) == canonical_bytes(b)
    # Stable through a JSON round trip, whatever the formatting or escaping used on disk.
    for text in (json.dumps(a), json.dumps(a, ensure_ascii=False, indent=4), json.dumps(b, indent=1)):
        assert compute_record_id(json.loads(text)) == compute_record_id(a)
    cb = canonical_bytes(a)
    assert "caf\u00e9".encode("utf-8") in cb and b"\\u00e9" not in cb  # UTF-8, not \u escapes
    assert b"0.1" in cb and b"1e-07" in cb and b"1.5e+300" in cb and b"-0.0" in cb  # Python repr floats
    assert b": " not in cb and b", " not in cb
    # Expected canonical form of a small object, written out by hand.
    assert canonical_bytes({"b": [1, 2.5, True, None], "a": "\u00e9"}) == '{"a":"\u00e9","b":[1,2.5,true,null]}'.encode()
    # Integers and floats differ; NFC and NFD strings differ (byte-exact, no normalisation).
    assert compute_record_id({**a, "notes": "1"}) != compute_record_id({**a, "notes": "1.0"})
    assert compute_record_id({**a, "notes": "\u00e9"}) != compute_record_id({**a, "notes": "e\u0301"})
    # record_id itself is excluded.
    assert compute_record_id(with_record_id(a)) == compute_record_id(a)
    # Known-answer: the id is the SHA-256 of the canonical bytes.
    assert compute_record_id(a) == hashlib.sha256(canonical_bytes(a)).hexdigest()


MALFORMED = {
    "truncated": lambda good: good[: len(good) // 2],
    "empty": lambda good: "",
    "not_object": lambda good: "[1, 2, 3]",
    "wrong_types": lambda good: json.dumps({**json.loads(good), "status": 5, "artifacts": "x",
                                            "claim": {"statement": 1, "kind": []}}),
    "size_string": lambda good: json.dumps({**json.loads(good), "artifacts": [
        {"path": "a", "sha256": "0" * 64, "size": "12"}]}),
    "huge_int": lambda good: good.replace('"build"', '"notes": 1, "build"').replace(
        '"notes": 1', '"notes": ' + "9" * 5000),
    "huge_size": lambda good: json.dumps({**json.loads(good), "artifacts": [
        {"path": "a", "sha256": "0" * 64, "size": 1}]}).replace('"size": 1', '"size": 99999999999999999999'),
    "float_overflow": lambda good: json.dumps({**json.loads(good), "artifacts": [
        {"path": "a", "sha256": "0" * 64, "size": 1}]}).replace('"size": 1', '"size": 1e999'),
    "nan": lambda good: good.replace('"build"', '"x": NaN, "build"'),
    "deep_65": lambda good: json.dumps({**json.loads(good), "notes": "x"}).replace(
        '"notes": "x"', '"notes": ' + "[" * 65 + "]" * 65),
    "deep_100000": lambda good: "[" * 100000 + "]" * 100000,
    "deep_object_100000": lambda good: '{"a":' * 100000 + "1" + "}" * 100000,
    "duplicate_key": lambda good: good.replace('"build"', '"status": "verified", "build"'),
    "lone_surrogate": lambda good: good.replace('"build"', '"notes": "\\ud800", "build"'),
}


@pytest.mark.parametrize("case", sorted(MALFORMED))
def test_malformed_json(tmp_path, run_cli, case):
    good = json.dumps(base_record())
    text = MALFORMED[case](good)
    path = tmp_path / "bad.json"
    path.write_text(text, encoding="utf-8", errors="surrogatepass")
    root = tmp_path
    for cmd in (["validate", "--json", path], ["verify", "--json", path, "--root", root, "--rerun"]):
        r = run_cli(*cmd)
        assert r.code == 2, (case, r.out, r.err)
        assert r.obj["schema"] == "tig.error/v0"
        assert r.obj["code"] == "EVIDENCE_INVALID"
        assert "Traceback" not in r.err


def test_malformed_json_subprocess_no_traceback(tmp_path):
    for case in ("truncated", "deep_100000", "huge_int"):
        text = MALFORMED[case](json.dumps(base_record()))
        path = tmp_path / f"{case}.json"
        path.write_text(text, encoding="utf-8")
        cp = run_subprocess("validate", "--json", path)
        assert cp.returncode == 2, cp.stderr
        assert "Traceback" not in cp.stderr
        assert json.loads(cp.stdout)["code"] == "EVIDENCE_INVALID"


def test_run_receipt(tmp_path, run_cli):
    out = tmp_path / "receipt.json"
    payload = b"hello\x00world \xe2\x9c\x93\n" * 1000
    code = ("import sys; sys.stdout.buffer.write(%r); sys.stdout.flush(); "
            "sys.stderr.write('to stderr'); sys.exit(3)") % payload
    result_file = tmp_path / "result.json"
    result_file.write_bytes(b'{"ok": true}')
    r = run_cli("run-receipt", "--json", "--out", out, "--kind", "test-run", "--tool-version", "9.9",
                "--result-file", result_file, "--", sys.executable, "-c", code)
    assert r.code == 0, r.out + r.err
    rec = json.loads(out.read_text(encoding="utf-8"))
    assert rec == r.obj["result"]["receipt"]
    assert rec["kind"] == "test-run"
    assert rec["argv"] == [sys.executable, "-c", code]
    assert rec["tool"] == os.path.basename(sys.executable)
    assert rec["tool_version"] == "9.9"
    assert rec["exit_code"] == 3
    assert rec["stdout_sha256"] == hashlib.sha256(payload).hexdigest()
    assert rec["summary"]["stdout_bytes"] == len(payload)
    assert rec["result_sha256"] == hashlib.sha256(b'{"ok": true}').hexdigest()
    from evidence_core.timeutil import parse_rfc3339
    s, e = parse_rfc3339(rec["started"]), parse_rfc3339(rec["ended"])
    assert s is not None and e is not None and s <= e
    assert rec["started"].endswith("Z")
    # It never overwrites, and it can be attached to a record that then validates.
    r = run_cli("run-receipt", "--json", "--out", out, "--", sys.executable, "-c", "pass")
    assert r.code == 2 and r.obj["code"] == "OUTPUT_EXISTS"
    root = tmp_path / "root"
    root.mkdir()
    r = run_cli("new", "--json", "--claim", "tests ran", "--kind", "test-run", "--status", "verified",
                "--label", "SIMULATED", "--device-class", "ci", "--root", root, "--receipt", out, "--no-git",
                "--out", tmp_path / "rec.json")
    assert r.code == 0, r.out
    r = run_cli("validate", "--json", tmp_path / "rec.json")
    assert r.code == 0, r.out
    # A command that does not exist is an input error, not a receipt.
    r = run_cli("run-receipt", "--json", "--out", tmp_path / "r2.json", "--", "no-such-command-tig-xyz")
    assert r.code == 2 and r.obj["code"] == "INPUT_NOT_FOUND"
    assert not (tmp_path / "r2.json").exists()


def test_cli_help_and_json_errors(tmp_path, run_cli, monkeypatch):
    for args in ([], ["new"], ["validate"], ["verify"], ["run-receipt"]):
        cp = run_subprocess(*args, "--help")
        assert cp.returncode == 0, cp.stderr
        assert "usage:" in cp.stdout
    cp = run_subprocess("--version")
    assert cp.returncode == 0 and "tig-evidence" in cp.stdout

    good = write_record(tmp_path / "good.json", base_record())
    bad = write_record(tmp_path / "bad.json", base_record(status="nope"))
    (tmp_path / "exists.json").write_text("{}", encoding="utf-8")
    big = tmp_path / "big.json"
    big.write_text(" " * 2048 + "{}", encoding="utf-8")
    cases = [
        ([], "ARGUMENT_INVALID", 2),
        (["frobnicate"], "ARGUMENT_INVALID", 2),
        (["validate"], "ARGUMENT_INVALID", 2),
        (["validate", tmp_path / "missing.json"], "INPUT_NOT_FOUND", 2),
        (["validate", tmp_path], "INPUT_NOT_A_FILE", 2),
        (["validate", bad], "EVIDENCE_INVALID", 2),
        (["validate", big, "--max-record-bytes", "1024"], "RESOURCE_LIMIT", 6),
        (["validate", good, "--max-record-bytes", "0"], "ARGUMENT_INVALID", 2),
        (["verify", good], "ARGUMENT_INVALID", 2),
        (["verify", good, "--root", tmp_path / "nope"], "INPUT_NOT_FOUND", 2),
        (["verify", good, "--root", good], "INPUT_NOT_A_FILE", 2),
        (["verify", good, "--root", tmp_path, "--", "x"], "ARGUMENT_INVALID", 2),
        (["new", "--claim", "c", "--root", tmp_path, "--out", tmp_path / "exists.json"], "OUTPUT_EXISTS", 2),
        (["new", "--claim", "c", "--root", tmp_path, "--out", tmp_path / "n.json", "--artifact", "nope.bin"],
         "INPUT_NOT_FOUND", 2),
        (["new", "--claim", "c", "--root", tmp_path / "nope", "--out", tmp_path / "n.json"], "INPUT_NOT_FOUND", 2),
        (["new", "--claim", "c", "--root", tmp_path, "--out", tmp_path / "n.json", "--created-at", "yesterday"],
         "ARGUMENT_INVALID", 2),
        (["new", "--claim", "c", "--root", tmp_path, "--out", tmp_path / "n.json", "--no-git",
          "--status", "verified"], "EVIDENCE_INVALID", 2),
        (["new", "--claim", "c", "--root", tmp_path, "--out", tmp_path / "n.json", "--verifier", "x",
          "--verifier-params", "[1]"], "ARGUMENT_INVALID", 2),
        (["run-receipt", "--out", tmp_path / "r.json"], "ARGUMENT_INVALID", 2),
        (["run-receipt", "--out", tmp_path / "r.json", "--", "no-such-command-tig-xyz"], "INPUT_NOT_FOUND", 2),
    ]
    for args, code, exit_code in cases:
        r = run_cli(*args[:1], "--json", *args[1:]) if args else run_cli("--json")
        assert r.code == exit_code, (args, r.out, r.err)
        obj = r.obj  # exactly one JSON object on stdout
        assert obj["schema"] == "tig.error/v0", args
        assert obj["tool"] == "tig-evidence"
        assert obj["code"] == code, (args, obj)
        assert obj["exit_code"] == exit_code
        assert isinstance(obj["message"], str) and obj["message"]
        assert isinstance(obj["details"], dict)
        assert "Traceback" not in r.err
    assert not (tmp_path / "n.json").exists()

    # A few through a real interpreter.
    cp = run_subprocess("--json", "validate", tmp_path / "missing.json")
    assert cp.returncode == 2 and json.loads(cp.stdout)["code"] == "INPUT_NOT_FOUND"
    cp = run_subprocess("validate", "--json", bad)
    assert cp.returncode == 2 and json.loads(cp.stdout)["code"] == "EVIDENCE_INVALID"

    # INTERNAL: a traceback on stderr and an error object on stdout, exit 1.
    from evidence_core import cli as cli_mod

    def boom(*a, **k):
        raise RuntimeError("simulated bug")
    monkeypatch.setattr(cli_mod, "validate_record", boom)
    r = run_cli("validate", "--json", good)
    assert r.code == 1
    assert r.obj["schema"] == "tig.error/v0" and r.obj["code"] == "INTERNAL" and r.obj["exit_code"] == 1
    assert "Traceback" in r.err
