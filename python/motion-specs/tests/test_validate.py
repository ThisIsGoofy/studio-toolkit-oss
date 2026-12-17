from __future__ import annotations

import copy
import json
import time

import pytest

from conftest import EXAMPLE, SPEC_EXAMPLE, run_subprocess, write_json


def _errors(res) -> list[dict]:
    obj = res.json
    assert obj["schema"] == "tig.error/v0"
    assert obj["exit_code"] == 2 and obj["code"] == "ARGUMENT_INVALID"
    return obj["details"]["errors"]


def _codes_at(errors: list[dict]) -> set[tuple[str, str]]:
    return {(e["code"], e["path"]) for e in errors}


def test_example_files_validate(cli, tmp_path):
    r = cli("validate", EXAMPLE, "--json")
    assert r.code == 0, r.err
    obj = r.json
    assert obj["status"] == "ok" and obj["result"]["valid"] is True
    assert len(obj["result"]["motions"]) == 6
    # the spec's own example is valid; its unused stagger is a warning, not an error
    r = cli("validate", write_json(tmp_path / "spec-example.motion.json", SPEC_EXAMPLE), "--json")
    assert r.code == 0, r.out
    assert [w["code"] for w in r.json["warnings"]] == ["STAGGER_UNUSED"]


def test_validate_reports_all_errors(cli, tmp_path):
    doc = {
        "schema": "tig.motion-spec/v0",
        "name": "broken",
        "extra_top": 1,
        "tokens": {
            "d.ok": 0.2,
            "d.zero": 0,
            "d.neg": -0.1,
            "ease.bad_style": {"style": "Quadratic", "direction": "Out"},
            "ease.bad_dir": {"style": "Quad", "direction": "Sideways"},
            "loop.a": "loop.b",
            "loop.b": "loop.a",
            "alias.missing": "no.such.token",
        },
        "motions": {
            "m.one": {
                "steps": [
                    {"property": "Size", "from": {"udim2": [0, 0, 0, 0]}, "to": 1, "duration": "d.zero", "ease": "ease.bad_style"},
                    {"property": "BackgroundTransparency", "from": {"udim2": [0, 0, 0, 0]}, "to": {"udim2": [0, 0, 0, 0]},
                     "duration": "d.neg", "ease": "ease.bad_dir", "delay": 0.5},
                    {"property": "Wobble", "to": 1, "duration": "unknown.duration", "ease": "loop.a"},
                    {"property": "BackgroundColor3", "to": {"color3": [1.5, 0, 0]}, "duration": 0.1, "ease": {"style": "Linear", "direction": "In"}, "bogus": True},
                    {"property": "Rotation", "to": 10, "duration": -1, "ease": {"style": "Spring", "direction": "In"}},
                ],
                "tolerance": {"start_ms": 20, "end_ms": 20},
            },
        },
    }
    p = write_json(tmp_path / "broken.motion.json", doc)
    r = cli("validate", p, "--json")
    assert r.code == 2
    errs = _errors(r)
    got = _codes_at(errs)
    expected = {
        ("UNKNOWN_FIELD", "/extra_top"),
        ("INVALID_ENUM", "/tokens/ease.bad_style/style"),
        ("INVALID_ENUM", "/tokens/ease.bad_dir/direction"),
        ("TOKEN_CYCLE", "/tokens/loop.a"),
        ("UNKNOWN_TOKEN", "/tokens/alias.missing"),
        ("BAD_DURATION", "/motions/m.one/steps/0/duration"),          # zero, through a token
        ("PROPERTY_TYPE_MISMATCH", "/motions/m.one/steps/0/to"),
        ("VALUE_TYPE_MISMATCH", "/motions/m.one/steps/0/to"),          # udim2 -> number
        ("BAD_DURATION", "/motions/m.one/steps/1/duration"),          # negative, through a token
        ("PROPERTY_TYPE_MISMATCH", "/motions/m.one/steps/1/from"),
        ("PROPERTY_TYPE_MISMATCH", "/motions/m.one/steps/1/to"),
        ("UNKNOWN_PROPERTY", "/motions/m.one/steps/2/property"),
        ("UNKNOWN_TOKEN", "/motions/m.one/steps/2/duration"),
        ("VALUE_OUT_OF_RANGE", "/motions/m.one/steps/3/to"),
        ("UNKNOWN_FIELD", "/motions/m.one/steps/3/bogus"),
        ("BAD_DURATION", "/motions/m.one/steps/4/duration"),          # negative literal
        ("INVALID_ENUM", "/motions/m.one/steps/4/ease/style"),
        ("MISSING_TOLERANCE", "/motions/m.one/tolerance/value_px"),
        ("MISSING_TOLERANCE", "/motions/m.one/tolerance/value_unit"),
    }
    missing = expected - got
    assert not missing, f"not reported: {sorted(missing)}\nall: {sorted(got)}"
    # one pass, every error, each once
    assert len(errs) == len({(e['code'], e['path'], e['message']) for e in errs})
    # human output lists them on stderr; nothing pretends success on stdout
    h = cli("validate", p)
    assert h.code == 2 and h.out == ""
    assert h.err.count("\n  ") >= len(expected)


def test_token_cycle_detected(cli, tmp_path):
    doc = copy.deepcopy(SPEC_EXAMPLE)
    doc["tokens"].update({
        "self.loop": "self.loop",
        "c3.a": "c3.b", "c3.b": "c3.c", "c3.c": "c3.a",
        "into.cycle": "c3.b",
        "into.cycle2": "into.cycle",
    })
    doc["motions"]["panel.open"]["steps"][0]["duration"] = "into.cycle2"
    r = cli("validate", write_json(tmp_path / "c.motion.json", doc), "--json")
    assert r.code == 2
    errs = _errors(r)
    cycles = [e for e in errs if e["code"] == "TOKEN_CYCLE"]
    assert sorted(e["path"] for e in cycles) == ["/tokens/c3.a", "/tokens/self.loop"]
    assert "c3.a -> c3.b -> c3.c -> c3.a" in next(e["message"] for e in cycles if e["path"] == "/tokens/c3.a")
    # a cycle is reported once, not again for every token or step that reaches it
    assert len(errs) == 2


def test_long_cycle_and_deep_chain_iterative(cli, tmp_path):
    n = 200_000
    tokens = {f"chain.{i}": f"chain.{i + 1}" for i in range(n)}
    tokens[f"chain.{n}"] = 0.24
    tokens.update({f"ring.{i}": f"ring.{(i + 1) % 50_000}" for i in range(50_000)})
    doc = copy.deepcopy(SPEC_EXAMPLE)
    doc["tokens"].update(tokens)
    doc["motions"]["panel.open"]["steps"][0]["duration"] = "chain.0"
    t = time.perf_counter()
    r = cli("validate", write_json(tmp_path / "deep.motion.json", doc), "--json")
    took = time.perf_counter() - t
    errs = _errors(r)
    assert [e["code"] for e in errs] == ["TOKEN_CYCLE"]
    assert "(50000 tokens)" in errs[0]["message"]
    assert took < 60, took
    # without the ring the deep chain resolves to its value and compiles
    for i in range(50_000):
        del doc["tokens"][f"ring.{i}"]
    p = write_json(tmp_path / "deep-ok.motion.json", doc)
    assert cli("validate", p).code == 0
    out = cli("compile", p, "--out", tmp_path / "o", "--json")
    assert out.code == 0
    assert "duration = 0.24," in (tmp_path / "o" / "MotionTokens.luau").read_text(encoding="utf-8")


@pytest.mark.slow
def test_huge_token_graph(cli, tmp_path):
    # 300k tokens: wide fan-in onto shared aliases, 500 motions using them
    tokens = {"base.d": 0.2, "base.e": {"style": "Cubic", "direction": "InOut"}}
    for i in range(150_000):
        tokens[f"d.{i}"] = "base.d" if i % 1000 == 0 else f"d.{i - i % 1000}"
        tokens[f"e.{i}"] = "base.e" if i % 1000 == 0 else f"e.{i - i % 1000}"
    motions = {
        f"item.{i}": {"steps": [{"property": "Rotation", "to": i, "duration": f"d.{i * 7}", "ease": f"e.{i * 11}"}],
                      "tolerance": {"start_ms": 20, "end_ms": 20, "value_deg": 0.5}}
        for i in range(500)
    }
    doc = {"schema": "tig.motion-spec/v0", "name": "huge", "tokens": tokens, "motions": motions}
    t = time.perf_counter()
    r = cli("validate", write_json(tmp_path / "huge.motion.json", doc), "--json")
    assert r.code == 0, r.out[:2000]
    assert r.json["result"]["tokens"] == 300_002
    assert time.perf_counter() - t < 120


def test_duplicate_motion_names_via_duplicate_keys(cli, tmp_path):
    text = json.dumps(SPEC_EXAMPLE)
    motion = json.dumps(SPEC_EXAMPLE["motions"]["panel.open"])
    # the same motion name twice, and a duplicated token and step key
    text = text.replace('"motions": {', '"motions": {"panel.open": ' + motion + ", ", 1)
    text = text.replace('"duration.fast": 0.12', '"duration.fast": 0.12, "duration.fast": 0.5', 1)
    p = tmp_path / "dup.motion.json"
    p.write_text(text, encoding="utf-8")
    r = cli("validate", p, "--json")
    assert r.code == 2
    got = _codes_at(_errors(r))
    assert ("DUPLICATE_KEY", "/motions/panel.open") in got
    assert ("DUPLICATE_KEY", "/tokens/duration.fast") in got


def test_relative_and_step_order_rules(cli, tmp_path):
    doc = copy.deepcopy(SPEC_EXAMPLE)
    doc["tokens"]["rel"] = {"by": {"udim2": [0, 4, 0, 4]}}
    doc["tokens"]["relrel"] = {"by": "rel"}
    steps = doc["motions"]["panel.open"]["steps"]
    steps.append({"property": "Size", "from": "rel", "to": {"udim2": [1, 0, 1, 0]}, "duration": 0.1, "ease": "ease.out", "delay": 0.1})
    steps.append({"property": "Size", "to": "relrel", "duration": 0.1, "ease": "ease.out", "delay": 0.5})
    steps.append({"property": "Size", "to": {"by": {"by": 1}}, "duration": 0.1, "ease": "ease.out", "delay": 0.7})
    r = cli("validate", write_json(tmp_path / "rel.motion.json", doc), "--json")
    got = {e["code"] for e in _errors(r)}
    assert {"BY_NOT_ALLOWED", "BY_NESTED"} <= got
    # overlap and 'from' on a later step
    doc = copy.deepcopy(SPEC_EXAMPLE)
    steps = doc["motions"]["panel.open"]["steps"]
    steps.append({"property": "Size", "from": {"udim2": [0, 0, 0, 0]}, "to": {"udim2": [1, 0, 1, 0]}, "duration": 0.1, "ease": "ease.out", "delay": 0.1})
    r = cli("validate", write_json(tmp_path / "ov.motion.json", doc), "--json")
    got = _codes_at(_errors(r))
    assert ("STEP_OVERLAP", "/motions/panel.open/steps/2") in got
    assert ("FROM_NOT_FIRST", "/motions/panel.open/steps/2/from") in got


@pytest.mark.parametrize("text,code", [
    ("{", "JSON_SYNTAX"),
    ('{"schema": NaN}', "NON_FINITE_NUMBER"),
    ('{"a": Infinity}', "NON_FINITE_NUMBER"),
    ("[" * 200_000 + "]" * 200_000, "JSON_TOO_DEEP"),
    ('[1, 2]', "SCHEMA"),
    ('{"schema": "tig.motion-spec/v0", "name": "x", "motions": {"m": {"steps": [{"property": "Rotation", "to": 1e999, "duration": 1, "ease": {"style": "Linear", "direction": "In"}}]}}}', "NON_FINITE_NUMBER"),
])
def test_malformed_input(cli, tmp_path, text, code):
    p = tmp_path / "bad.motion.json"
    p.write_text(text, encoding="utf-8")
    r = cli("validate", p, "--json")
    assert r.code == 2
    assert code in {e["code"] for e in _errors(r)}


def test_cli_contract(cli, tmp_path):
    r = cli("validate", tmp_path / "missing.json", "--json")
    assert r.code == 2 and r.json["code"] == "INPUT_NOT_FOUND"
    r = cli("validate", tmp_path, "--json")
    assert r.code == 2 and r.json["code"] == "INPUT_NOT_A_FILE"
    r = cli("validate", "--json")  # missing argument
    assert r.code == 2 and r.json["code"] == "ARGUMENT_INVALID"
    assert "usage" in r.err
    r = cli("bogus-command", "--json")
    assert r.code == 2 and r.json["schema"] == "tig.error/v0"
    p = tmp_path / "binary.motion.json"
    p.write_bytes(b"\xff\x00\xfe\x01garbage")
    r = cli("validate", p, "--json")
    assert r.code == 2


def test_help_needs_no_analyzer_or_numpy():
    code = (
        "import sys; from motion_specs.cli import main\n"
        "try:\n    main(['--help'])\nexcept SystemExit as e:\n    assert e.code == 0\n"
        "assert 'numpy' not in sys.modules and 'tweentrace_analyzer' not in sys.modules\n"
        "print('clean')\n"
    )
    p = run_subprocess("-c", code)
    assert p.returncode == 0, p.stderr
    assert "clean" in p.stdout and "validate" in p.stdout
    p = run_subprocess("-m", "motion_specs", "validate", str(EXAMPLE), "--json")
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout)["status"] == "ok"
