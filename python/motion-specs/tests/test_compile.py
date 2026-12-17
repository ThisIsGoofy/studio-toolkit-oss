from __future__ import annotations

import copy
import json

from conftest import EXAMPLE, write_json


def _lines_without_hash(text: str) -> list[str]:
    return [l for l in text.splitlines() if not l.startswith("-- source sha256:")]


def test_compile_deterministic(cli, tmp_path, example_doc):
    outs = []
    for i in range(3):
        r = cli("compile", EXAMPLE, "--out", tmp_path / f"o{i}", "--json")
        assert r.code == 0, r.err
        outs.append((tmp_path / f"o{i}" / "MotionTokens.luau").read_bytes())
    assert outs[0] == outs[1] == outs[2]
    text = outs[0].decode("utf-8")
    assert b"\r\n" not in outs[0]
    assert r.json["result"]["sha256"] and r.json["result"]["output"] == "MotionTokens.luau"
    # no machine path, time stamp or file name in the output
    assert str(tmp_path) not in text and "studio-ui.motion.json" not in text
    # key order in the source does not change the data written
    shuffled = copy.deepcopy(example_doc)
    shuffled["motions"] = dict(reversed(list(shuffled["motions"].items())))
    shuffled["tokens"] = dict(reversed(list(shuffled["tokens"].items())))
    p = write_json(tmp_path / "shuffled.motion.json", shuffled)
    assert cli("compile", p, "--out", tmp_path / "s").code == 0
    assert _lines_without_hash((tmp_path / "s" / "MotionTokens.luau").read_text(encoding="utf-8")) == _lines_without_hash(text)
    # resolved data, sorted motions, steps in file order
    assert text.index('["button.press"]') < text.index('["list.items_in"]') < text.index('["toast.out"]')
    assert 'schema = "tig.motion-tokens/v0"' in text
    assert "duration = 0.24," in text and "by = true," in text


def test_compile_refuses_overwrite_and_bad_specs(cli, tmp_path, example_doc):
    out = tmp_path / "o"
    assert cli("compile", EXAMPLE, "--out", out).code == 0
    r = cli("compile", EXAMPLE, "--out", out, "--json")
    assert r.code == 2 and r.json["code"] == "OUTPUT_EXISTS"
    assert cli("compile", EXAMPLE, "--out", out, "--overwrite").code == 0
    f = tmp_path / "afile"
    f.write_text("x")
    r = cli("compile", EXAMPLE, "--out", f, "--json")
    assert r.code == 2 and r.json["code"] == "OUTPUT_UNSAFE"
    bad = copy.deepcopy(example_doc)
    bad["motions"]["panel.open"]["steps"][0]["duration"] = 0
    r = cli("compile", write_json(tmp_path / "bad.motion.json", bad), "--out", tmp_path / "o2", "--json")
    assert r.code == 2 and r.json["details"]["errors"][0]["code"] == "BAD_DURATION"
    assert not (tmp_path / "o2" / "MotionTokens.luau").exists()


def test_compile_escapes_strings(tmp_path):
    from motion_specs.compile import lua_number, lua_string

    assert lua_string('a"b\\c\nd\x01') == '"a\\"b\\\\c\\nd\\001"'
    assert lua_string("ボタン.押す") == '"ボタン.押す"'
    assert lua_string("x y") == '"x\\u{2028}y"'
    assert lua_number(0.1) == "0.1" and lua_number(3.0) == "3" and lua_number(-0.0) == "-0" and lua_number(1e-7) == "1e-07"
    assert float(lua_number(0.1 + 0.2)) == 0.1 + 0.2
