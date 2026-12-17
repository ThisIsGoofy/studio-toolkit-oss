"""Security review sec-a defect 2: a re-measured claim must only verify against the bytes whose hash was
verified (TOCTOU between the identity check and the verifier). The concurrent writer is a test verifier that
changes the live file during its own call, so each case is deterministic."""
from __future__ import annotations

import json
from pathlib import Path

from conftest import base_record, write_artifact
from evidence_core import verify_record
from evidence_core.verifiers import Registry, register_builtins

GOOD = b'{"fps": 1}'
BAD = b'{"fps": 9}'  # same size, different value
SCHEMA = {"type": "object", "properties": {"artifact": {"type": "string"}}, "required": ["artifact"],
          "additionalProperties": False}


def _setup(tmp_path: Path, fn):
    root = tmp_path / "root"
    root.mkdir()
    art = write_artifact(root, "m.json", GOOD)
    reg = Registry()
    register_builtins(reg)
    reg.register("test.fps", SCHEMA, fn, independence="independent")
    rec = base_record(artifacts=[art], claim={
        "statement": "fps is 9", "kind": "measurement", "metrics": [{"name": "fps", "value": 9, "unit": "fps"}],
        "verifier": {"name": "test.fps", "params": {"artifact": "m.json"}}})
    return root, rec, reg


def test_file_changed_before_verifier_resolves_is_tampered(tmp_path):
    live = tmp_path / "root" / "m.json"

    def measure(params, resolve):
        live.write_bytes(BAD)  # concurrent writer: after the identity hash, before the verifier reads
        with open(resolve(params["artifact"]), "rb") as f:
            return {"fps": json.loads(f.read())["fps"]}

    root, rec, reg = _setup(tmp_path, measure)
    r = verify_record(rec, str(root), rerun=True, registry=reg)
    assert r.claim_verified is not True
    assert r.identity_verified is False
    assert r.exit_code == 7
    assert any(p["code"] == "EVIDENCE_TAMPERED" for p in r.problems), r.problems


def test_file_changed_after_resolve_does_not_reach_verifier(tmp_path):
    live = tmp_path / "root" / "m.json"

    def measure(params, resolve):
        path = resolve(params["artifact"])
        live.write_bytes(BAD)  # concurrent writer: after resolve, before the read
        with open(path, "rb") as f:
            return {"fps": json.loads(f.read())["fps"]}

    root, rec, reg = _setup(tmp_path, measure)
    r = verify_record(rec, str(root), rerun=True, registry=reg)
    # The verifier read the hashed bytes (fps 1), so the false claim (fps 9) fails.
    assert r.claim_verified is False
    assert r.measured == {"fps": 1}
    assert r.exit_code == 7


def test_unchanged_file_still_verifies(tmp_path):
    def measure(params, resolve):
        with open(resolve(params["artifact"]), "rb") as f:
            return {"fps": json.loads(f.read())["fps"] + 8}

    root, rec, reg = _setup(tmp_path, measure)
    r = verify_record(rec, str(root), rerun=True, registry=reg)
    assert r.claim_verified is True and r.identity_verified is True and r.exit_code == 0, r.problems
