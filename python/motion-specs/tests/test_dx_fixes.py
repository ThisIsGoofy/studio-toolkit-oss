"""DX fix (fresh-clone evaluation, item 6/11): `--json` is accepted before the command, as in
tig-evidence and tig-kb (`tig-motion --json validate x`), with the same single JSON object on stdout."""
from __future__ import annotations

from conftest import EXAMPLE, run_subprocess


def test_json_before_the_command_gives_the_result(cli):
    before, after = cli("--json", "validate", EXAMPLE), cli("validate", EXAMPLE, "--json")
    assert before.code == after.code == 0
    assert before.json == after.json
    assert before.json["command"] == "validate"


def test_json_before_the_command_gives_the_error_object(cli, tmp_path):
    r = cli("--json", "validate", tmp_path / "missing.motion.json")
    assert r.code == 2
    assert r.json["schema"] == "tig.error/v0" and r.json["code"] == "INPUT_NOT_FOUND"


def test_json_before_the_command_in_a_real_process(tmp_path):
    r = run_subprocess("-m", "motion_specs", "--json", "diff", str(EXAMPLE), str(EXAMPLE), cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    assert r.stdout.count("\n") == 1 and r.stdout.lstrip().startswith("{")


def test_without_json_stays_human(cli):
    r = cli("validate", EXAMPLE)
    assert r.code == 0 and not r.out.lstrip().startswith("{")
