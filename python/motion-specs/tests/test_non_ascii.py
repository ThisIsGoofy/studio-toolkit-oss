from __future__ import annotations

import copy
import json

from conftest import EXAMPLE, run_subprocess, write_json
from gen_dump import GenConfig, simulate, to_chunk_lines

NAMES = {"motion": "панель.открыть", "token": "длительность.база", "motion2": "ボタン.押す", "token2": "duración.rápida"}


def _doc(example_doc):
    d = copy.deepcopy(example_doc)
    d["name"] = "интерфейс-ui"
    d["tokens"][NAMES["token"]] = 0.24
    d["tokens"][NAMES["token2"]] = "duration.fast"
    m = copy.deepcopy(d["motions"]["panel.open"])
    m["steps"][0]["duration"] = NAMES["token"]
    m["steps"][1]["duration"] = NAMES["token2"]
    d["motions"][NAMES["motion"]] = m
    d["motions"][NAMES["motion2"]] = copy.deepcopy(d["motions"]["button.press"])
    return d


def test_non_ascii_names(cli, tmp_path, example_doc):
    folder = tmp_path / "файлы ünïcode 動き"
    doc = _doc(example_doc)
    spec = write_json(folder / "спец.motion.json", doc)
    r = cli("validate", spec, "--json")
    assert r.code == 0, r.out
    assert NAMES["motion"] in r.json["result"]["motions"]
    assert r.json["input"]["path"] == str(spec)
    # compile keeps the names readable and deterministic
    assert cli("compile", spec, "--out", folder / "out").code == 0
    text = (folder / "out" / "MotionTokens.luau").read_text(encoding="utf-8")
    assert f'["{NAMES["motion"]}"]' in text and f'["{NAMES["motion2"]}"]' in text
    # diff names the changed unicode token and the motion it affects
    d2 = copy.deepcopy(doc)
    d2["tokens"][NAMES["token"]] = 0.3
    r = cli("diff", spec, write_json(folder / "v2.motion.json", d2), "--json")
    ch = r.json["result"]["tokens"]["changed"]
    assert ch[0]["name"] == NAMES["token"] and ch[0]["affects"] == [NAMES["motion"]]
    # conform: the marker label carries the unicode name, through TTRACE chunks too
    dump = simulate(doc, NAMES["motion"], GenConfig(initial={"Size": [1.0, 0, 1.0, 0], "BackgroundTransparency": [0.0]}, object_name="Панель"))
    log = folder / "вывод.txt"
    log.write_text("\n".join(to_chunk_lines(dump)), encoding="utf-8")
    r = cli("conform", spec, "--motion", NAMES["motion"], "--dump", log, "--json")
    assert r.code == 0, r.out + r.err
    assert r.json["result"]["verdict"] == "INCOMPLETE" and r.json["result"]["object"] == "Панель"  # children step not judged
    assert [s["verdict"] for s in r.json["result"]["steps"]] == ["PASS", "PASS", "NOT_JUDGED"]
    # piped output survives on every OS (stdout reconfigured to UTF-8)
    p = run_subprocess("-m", "motion_specs", "conform", str(spec), "--motion", NAMES["motion"], "--dump", str(log))
    assert p.returncode == 0, p.stderr
    assert NAMES["motion"] in p.stdout and "Панель" in p.stdout
