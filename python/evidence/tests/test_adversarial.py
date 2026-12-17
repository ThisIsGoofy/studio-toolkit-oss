"""Extra adversarial tests beyond the required acceptance names."""
from __future__ import annotations

import json
import math
import os
import sys
import unicodedata
from pathlib import Path

import pytest

from conftest import RULE_CASES, base_record, run_subprocess, sha256_bytes, write_artifact, write_record
from evidence_core import verifiers
from evidence_core.jsonload import DEFAULT_MAX_BYTES
from evidence_core.schema import SchemaError, Validator, load_record_schema

H = "ab" * 32  # a valid lowercase 64-hex digest


def _validate(run_cli, tmp_path: Path, rec) -> tuple[int, set[str]]:
    r = run_cli("validate", "--json", write_record(tmp_path / "r.json", rec))
    return r.code, (r.problem_codes() if r.code else set())


# -- size, depth, encoding ------------------------------------------------------------------------

def test_huge_record_is_resource_limit(tmp_path, run_cli):
    rec = base_record(notes="x" * (DEFAULT_MAX_BYTES + 10))
    path = write_record(tmp_path / "big.json", rec)
    for args in (["validate", "--json", path], ["verify", "--json", path, "--root", tmp_path]):
        r = run_cli(*args)
        assert r.code == 6, r.out[:300]
        assert r.obj["code"] == "RESOURCE_LIMIT"


def test_many_artifacts_validate(tmp_path, run_cli):
    root = tmp_path / "root"
    root.mkdir()
    arts = [write_artifact(root, f"d{i % 50}/f{i}.bin", str(i).encode()) for i in range(3000)]
    path = write_record(tmp_path / "r.json", base_record(artifacts=arts))
    r = run_cli("verify", "--json", path, "--root", root)
    assert r.code == 3, r.out[:500]
    assert r.obj["result"]["artifacts_checked"] == 3000


def test_invalid_utf8_and_bom(tmp_path, run_cli):
    good = json.dumps(base_record(), ensure_ascii=False).encode("utf-8")
    p = tmp_path / "bad.json"
    p.write_bytes(good.replace(b'"build"', b'"notes": "\xff\xfe", "build"'))
    r = run_cli("validate", "--json", p)
    assert r.code == 2 and "NOT_UTF8" in r.problem_codes()
    p.write_bytes(b"\xef\xbb\xbf" + good)  # a UTF-8 BOM is tolerated; the id covers the parsed record
    assert run_cli("validate", "--json", p).code == 0


def test_duplicate_json_keys_rejected(tmp_path, run_cli):
    text = json.dumps(base_record()).replace('"status": "experimental"',
                                             '"status": "verified", "status": "experimental"')
    p = tmp_path / "d.json"
    p.write_text(text, encoding="utf-8")
    r = run_cli("validate", "--json", p)
    assert r.code == 2 and "DUPLICATE_KEY" in r.problem_codes()


@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity", "1e400", "-1e400", "9" * 25])
def test_non_finite_numbers(tmp_path, run_cli, literal):
    text = json.dumps(base_record()).replace('"build"', f'"notes": {literal}, "build"')
    p = tmp_path / "n.json"
    p.write_text(text, encoding="utf-8")
    r = run_cli("validate", "--json", p)
    assert r.code == 2 and "NUMBER_OUT_OF_RANGE" in r.problem_codes()


# -- field values -----------------------------------------------------------------------------------

@pytest.mark.parametrize("size", [-1, -(2 ** 63), True, 1.0, 1.5, "1", None])
def test_bad_sizes(tmp_path, run_cli, size):
    code, codes = _validate(run_cli, tmp_path, base_record(artifacts=[{"path": "a", "sha256": H, "size": size}]))
    assert code == 2 and "SCHEMA" in codes


@pytest.mark.parametrize("digest", ["g" * 64, H.upper(), H[:-1], H + "0", H + "\n", " " + H[1:], "", 5,
                                    "0x" + H[2:]])
def test_non_hex_hashes(tmp_path, run_cli, digest):
    code, codes = _validate(run_cli, tmp_path, base_record(artifacts=[{"path": "a", "sha256": digest, "size": 1}]))
    assert code == 2 and "SCHEMA" in codes
    rec = base_record()
    rec["record_id"] = digest
    code, codes = _validate(run_cli, tmp_path, rec)
    assert code == 2


def test_duplicate_artifact_paths(tmp_path, run_cli):
    for a, b in [("x.bin", "x.bin"), ("X.bin", "x.bin"), ("café.bin", "café.bin"),
                 ("dir/A", "DIR/a")]:
        arts = [{"path": a, "sha256": H, "size": 1}, {"path": b, "sha256": "cd" * 32, "size": 2}]
        code, codes = _validate(run_cli, tmp_path, base_record(artifacts=arts))
        assert code == 2 and codes == {"DUPLICATE_ARTIFACT_PATH"}, (a, b, codes)


@pytest.mark.parametrize("ts,ok", [
    ("2026-12-16T10:00:00Z", True), ("2026-12-16t10:00:00.123456789z", True),
    ("2026-12-16T10:00:00+00:00", True), ("2016-12-31T23:59:60Z", True),
    ("2026-12-16T10:00:00+02:00", False), ("2026-12-16T10:00:00-00:00", False),
    ("2026-02-30T10:00:00Z", False), ("2026-12-16 10:00:00Z", False), ("2026-12-16T24:00:00Z", False),
    ("2026-12-16T10:00:00", False), ("2026-12-16T10:00:00Z\n", False), ("yesterday", False), ("", False),
])
def test_created_at_rfc3339_utc(tmp_path, run_cli, ts, ok):
    code, _ = _validate(run_cli, tmp_path, base_record(created_at=ts))
    assert (code == 0) is ok, ts


def test_time_order_and_conditional_fields(tmp_path, run_cli):
    receipt = {"kind": "test-run", "tool": "t", "argv": ["t"], "exit_code": 0,
               "started": "2026-12-16T10:00:05Z", "ended": "2026-12-16T10:00:00+00:00"}
    code, codes = _validate(run_cli, tmp_path, base_record(receipts=[receipt]))
    assert code == 2 and codes == {"TIME_ORDER"}
    code, codes = _validate(run_cli, tmp_path, base_record(claim={"statement": "ship it", "kind": "decision"}))
    assert codes == {"APPROVER_REQUIRED"}
    code, codes = _validate(run_cli, tmp_path, base_record(status="outdated"))
    assert codes == {"OUTDATED_FIELDS_REQUIRED"}
    code, codes = _validate(run_cli, tmp_path, base_record(build={"vcs": "none", "commit": "a" * 40}))
    assert codes == {"BUILD_INCONSISTENT"}
    code, codes = _validate(run_cli, tmp_path, base_record(build={"vcs": "git", "commit": "A" * 40}))
    assert codes == {"SCHEMA"}


def test_unicode_artifact_paths_roundtrip(tmp_path, run_cli):
    root = tmp_path / "rööt 日本"
    root.mkdir()
    rel = "données/日本語 ✓/\U0001F600.bin"
    write_artifact(root, rel, b"unicode")
    out = tmp_path / "évidence.json"
    r = run_cli("new", "--json", "--claim", "✓ works", "--root", root, "--artifact", rel, "--no-git",
                "--out", out)
    assert r.code == 0, r.out
    rec = json.loads(out.read_text(encoding="utf-8"))
    assert rec["artifacts"][0]["path"] == rel
    r = run_cli("verify", "--json", out, "--root", root)
    assert r.code == 3 and r.obj["result"]["identity_verified"] is True
    # Through a real interpreter in human mode: UTF-8 output survives a pipe.
    cp = run_subprocess("verify", out, "--root", root)
    assert cp.returncode == 3, cp.stderr
    assert "évidence.json" in cp.stdout
    # A path naming the same file in another Unicode normal form is a different recorded path.
    nfd = unicodedata.normalize("NFD", rel)
    assert nfd != rel


def test_artifact_is_directory_or_device(tmp_path, run_cli):
    # Review fix 6: a recorded file replaced by a directory (or FIFO) is tampering: exit 7.
    root = tmp_path / "root"
    (root / "adir").mkdir(parents=True)
    r = run_cli("verify", "--json", write_record(tmp_path / "r.json", base_record(
        artifacts=[{"path": "adir", "sha256": H, "size": 0}])), "--root", root)
    assert r.code == 7, r.out
    assert r.obj["status"] == "failed"
    assert "EVIDENCE_TAMPERED" in r.problem_codes()
    assert r.obj["result"]["identity_verified"] is False
    # `new` refuses to record a directory as an artifact.
    r = run_cli("new", "--json", "--claim", "c", "--root", root, "--artifact", "adir", "--no-git",
                "--out", tmp_path / "n.json")
    assert r.code == 2 and r.obj["code"] == "INPUT_NOT_A_FILE"
    if hasattr(os, "mkfifo"):
        os.mkfifo(root / "fifo")
        r = run_cli("verify", "--json", write_record(tmp_path / "r.json", base_record(
            artifacts=[{"path": "fifo", "sha256": H, "size": 0}])), "--root", root)
        assert r.code == 7 and "EVIDENCE_TAMPERED" in r.problem_codes()


def test_root_case_variants_and_reserved_names(tmp_path, run_cli):
    for p in ["NUL", "nul.txt", "a/COM1.log", "a/LPT9", "a/CONIN$", "trailing.", "space ", "a:b", "x//y"]:
        code, codes = _validate(run_cli, tmp_path, base_record(artifacts=[{"path": p, "sha256": H, "size": 1}]))
        assert code == 2 and "PATH_UNSAFE" in codes, p


# -- verifiers ------------------------------------------------------------------------------------

@pytest.fixture
def custom_verifier():
    names = []

    def add(name, fn, schema=None, independence="independent"):
        verifiers.register(name, schema or {"type": "object"}, fn, independence=independence, replace=True)
        names.append(name)
    yield add
    for n in names:
        verifiers.unregister(n)


def _claim_record(tmp_path, name, metrics=None, params=None):
    root = tmp_path / "root"
    root.mkdir(exist_ok=True)
    art = write_artifact(root, "a.bin", b"12345")
    rec = base_record(artifacts=[art], claim={
        "statement": "s", "kind": "measurement",
        "metrics": metrics if metrics is not None else [{"name": "n", "value": 5, "unit": "B"}],
        "verifier": {"name": name, "params": params or {}}})
    return write_record(tmp_path / "r.json", rec), root


@pytest.mark.parametrize("behaviour", ["raise", "verifier_error", "not_dict", "bad_values", "undeclared",
                                       "absolute", "traversal", "missing_metric"])
def test_misbehaving_verifier_never_passes(tmp_path, run_cli, custom_verifier, behaviour):
    def fn(params, resolve):
        if behaviour == "raise":
            raise ZeroDivisionError("bug")
        if behaviour == "verifier_error":
            raise verifiers.VerifierError("cannot")
        if behaviour == "not_dict":
            return [("n", 5)]
        if behaviour == "bad_values":
            return {"n": [5]}
        if behaviour == "undeclared":
            resolve("other.bin")
        if behaviour == "absolute":
            resolve(str(tmp_path / "root" / "a.bin"))
        if behaviour == "traversal":
            resolve("../r.json")
        if behaviour == "missing_metric":
            return {"other": 5}
        return {"n": 5}
    custom_verifier("t.misbehave", fn)
    path, root = _claim_record(tmp_path, "t.misbehave")
    r = run_cli("verify", "--json", path, "--root", root, "--rerun")
    assert r.code == 3, r.out
    assert r.obj["result"]["claim_verified"] is None


def test_verifier_nan_and_tolerance(tmp_path, run_cli, custom_verifier):
    custom_verifier("t.value", lambda p, r: {"n": p["v"]},
                    {"type": "object", "properties": {"v": {"type": "number"}}, "required": ["v"]})
    path, root = _claim_record(tmp_path, "t.value", [{"name": "n", "value": 42.4, "unit": "", "tolerance": 0.5}],
                               {"v": 42})
    assert run_cli("verify", "--json", path, "--root", root, "--rerun").code == 0
    path, root = _claim_record(tmp_path, "t.value", [{"name": "n", "value": 42.4, "unit": "", "tolerance": 0.3}],
                               {"v": 42})
    assert run_cli("verify", "--json", path, "--root", root, "--rerun").code == 7
    custom_verifier("t.nan", lambda p, r: {"n": math.nan})
    path, root = _claim_record(tmp_path, "t.nan")
    r = run_cli("verify", "--json", path, "--root", root, "--rerun")
    assert r.code in (3, 7) and r.code != 0
    custom_verifier("t.bool", lambda p, r: {"n": True})
    path, root = _claim_record(tmp_path, "t.bool", [{"name": "n", "value": 1, "unit": ""}])
    assert run_cli("verify", "--json", path, "--root", root, "--rerun").code == 7


def test_verifier_params_validated(tmp_path, run_cli):
    path, root = _claim_record(tmp_path, "json.metric", params={"artifact": "../a.bin", "pointer": "/x",
                                                                 "metric": "n", "cmd": "calc.exe"})
    r = run_cli("validate", "--json", path)
    assert r.code == 2 and "VERIFIER_PARAMS_INVALID" in r.problem_codes()
    r = run_cli("verify", "--json", path, "--root", root, "--rerun")
    assert r.code == 2


@pytest.mark.parametrize("content,pointer", [
    (b"not json", "/x"), (b'{"x": "5"}', "/x"), (b'{"x": true}', "/x"), (b'{"x": 5}', "/y"),
    (b'{"x": [5]}', "/x/01"), (b'{"x": 5}', "x"), (b"[" * 70 + b"]" * 70, "/0"), (b'{"x": 5, "x": 6}', "/x"),
])
def test_json_metric_bad_inputs_unverifiable(tmp_path, run_cli, content, pointer):
    root = tmp_path / "root"
    root.mkdir()
    art = write_artifact(root, "m.json", content)
    rec = base_record(artifacts=[art], claim={"statement": "s", "kind": "measurement",
                                              "metrics": [{"name": "n", "value": 5, "unit": ""}],
                                              "verifier": {"name": "json.metric", "params": {
                                                  "artifact": "m.json", "pointer": pointer, "metric": "n"}}})
    r = run_cli("verify", "--json", write_record(tmp_path / "r.json", rec), "--root", root, "--rerun")
    assert r.code == 3, r.out
    assert r.obj["result"]["claim_verified"] is None


def test_registry_rules():
    reg = verifiers.Registry()
    with pytest.raises(ValueError):
        reg.register("Bad Name", {"type": "object"}, lambda p, r: {})
    with pytest.raises(ValueError):
        reg.register("../x", {"type": "object"}, lambda p, r: {})
    with pytest.raises(ValueError):
        reg.register("ok.name", {"type": "string"}, lambda p, r: {})
    with pytest.raises(SchemaError):
        reg.register("ok.name", {"type": "object", "patternProperties": {}}, lambda p, r: {})
    with pytest.raises(ValueError):
        reg.register("ok.name", {"type": "object"}, lambda p, r: {}, independence="trust-me")
    reg.register("ok.name", {"type": "object"}, lambda p, r: {})
    with pytest.raises(ValueError):
        reg.register("ok.name", {"type": "object"}, lambda p, r: {})
    assert reg.names() == ["ok.name"]


def test_fake_verifier_not_registered_by_default():
    cp = run_subprocess("--version")
    assert cp.returncode == 0
    import subprocess
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    out = subprocess.run([sys.executable, "-c",
                          "import evidence_core.verifiers as v; print(','.join(v.default_registry.names()))"],
                         capture_output=True, text=True, env=env, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().split(",") == ["file.sha256", "json.metric"]


# -- schema ----------------------------------------------------------------------------------------

def test_schema_file_matches_package_copy():
    repo_schema = Path(__file__).resolve().parents[3] / "schemas" / "evidence-record.v0.schema.json"
    if not repo_schema.exists():
        pytest.skip("not running inside the repository")
    assert json.loads(repo_schema.read_text(encoding="utf-8")) == load_record_schema()


def test_schema_validator_refuses_unknown_keywords():
    for bad in ({"type": "object", "patternProperties": {}}, {"type": "strnig"}, {"$ref": "http://x"},
                {"format": "email"}, {"pattern": "("}, {"minItems": -1}):
        with pytest.raises(SchemaError):
            Validator(bad)


def test_schema_conditionals_agree_with_rule_code():
    """The schema's allOf conditions (for external validators) reject the same rule cases."""
    v = Validator(load_record_schema())
    for name, (overrides, _codes) in RULE_CASES.items():
        assert v.errors(base_record(**overrides)), name
    for rec in (base_record(), base_record(status="production", evidence_label="PLAYED", device={"class": "physical"},
                                           live={"build_id": "b", "source": "s", "window_start": "2026-01-01T00:00:00Z",
                                                 "window_end": "2026-01-02T00:00:00Z"}),
                base_record(evidence_label="EMULATOR", device={"class": "emulator"})):
        assert v.errors(rec) == []
    assert v.errors(base_record(claim={"statement": "s", "kind": "decision"}))
    assert v.errors(base_record(status="outdated"))
    assert v.errors(base_record(build={"vcs": "none", "dirty": False}))


# -- outputs ---------------------------------------------------------------------------------------

def test_output_paths(tmp_path, run_cli):
    root = tmp_path / "root"
    root.mkdir()
    write_artifact(root, "a", b"1")
    (tmp_path / "outdir").mkdir()
    r = run_cli("new", "--json", "--claim", "c", "--root", root, "--no-git", "--overwrite",
                "--out", tmp_path / "outdir")
    assert r.code == 2 and r.obj["code"] == "OUTPUT_UNSAFE"
    out = tmp_path / "rec.json"
    assert run_cli("new", "--json", "--claim", "c1", "--root", root, "--no-git", "--out", out).code == 0
    first = out.read_text(encoding="utf-8")
    assert run_cli("new", "--json", "--claim", "c2", "--root", root, "--no-git", "--out", out).code == 2
    assert out.read_text(encoding="utf-8") == first
    assert run_cli("new", "--json", "--claim", "c2", "--root", root, "--no-git", "--overwrite",
                   "--out", out).code == 0
    assert json.loads(out.read_text(encoding="utf-8"))["claim"]["statement"] == "c2"
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".tig-evidence-")]


def test_verify_results_are_single_json_objects(tmp_path, run_cli):
    root = tmp_path / "root"
    root.mkdir()
    art = write_artifact(root, "a", b"1")
    path = write_record(tmp_path / "r.json", base_record(artifacts=[art]))
    r = run_cli("verify", "--json", path, "--root", root)
    assert r.code == 3
    obj = json.loads(r.out)  # raises if there is anything but one JSON document
    assert obj["schema"] == "tig.evidence-result/v0" and obj["command"] == "verify"
    assert obj["input"]["sha256"] == sha256_bytes(path.read_bytes())
    (root / "a").write_bytes(b"2")
    r = run_cli("verify", "--json", path, "--root", root)
    assert r.code == 7 and json.loads(r.out)["status"] == "failed"
