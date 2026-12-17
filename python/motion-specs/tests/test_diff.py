from __future__ import annotations

import copy

from conftest import EXAMPLE, write_json


def test_diff(cli, tmp_path, example_doc):
    b = copy.deepcopy(example_doc)
    b["tokens"]["duration.base"] = 0.3                       # changed value, used by 4 motions
    b["tokens"]["duration.press"] = "duration.fast"          # alias retargeted
    b["tokens"]["ease.spring"] = {"style": "Elastic", "direction": "Out"}   # added
    del b["tokens"]["duration.slow"]                         # removed (unused)
    del b["motions"]["toast.out"]                            # removed motion
    b["motions"]["chip.pop"] = {"steps": [{"property": "Rotation", "to": 5, "duration": "duration.fast", "ease": "ease.spring"}],
                                "tolerance": {"start_ms": 20, "end_ms": 20, "value_deg": 0.5}}
    b["motions"]["panel.close"]["tolerance"]["end_ms"] = 40   # changed field in a motion
    pb = write_json(tmp_path / "v2.motion.json", b)
    r = cli("diff", EXAMPLE, pb, "--json")
    assert r.code == 0, r.err
    res = r.json["result"]
    t, m = res["tokens"], res["motions"]
    assert [x["name"] for x in t["added"]] == ["ease.spring"]
    assert [x["name"] for x in t["removed"]] == ["duration.slow"]
    changed = {x["name"]: x for x in t["changed"]}
    assert set(changed) == {"duration.base", "duration.press"}
    assert changed["duration.base"]["from"] == 0.24 and changed["duration.base"]["to"] == 0.3
    assert changed["duration.base"]["affects"] == ["list.items_in", "panel.open", "toast.in", "toast.out"]
    assert changed["duration.press"]["resolved_from"] == 0.08 and changed["duration.press"]["resolved_to"] == 0.12
    assert changed["duration.press"]["affects"] == ["button.press"]
    assert m["added"] == ["chip.pop"] and m["removed"] == ["toast.out"]
    mc = {x["name"]: x["changes"] for x in m["changed"]}
    assert set(mc) == {"button.press", "list.items_in", "panel.close", "panel.open", "toast.in"}
    assert {"path": "/tolerance/end_ms", "from": 20.0, "to": 40.0} in mc["panel.close"]
    assert {"path": "/steps/0/duration", "from": 0.24, "to": 0.3} in mc["panel.open"]
    assert {"path": "/steps/1/delay", "from": 0.08, "to": 0.12} in mc["button.press"]
    # human output and the no-change case
    h = cli("diff", EXAMPLE, pb)
    assert "~ token duration.base: 0.24 -> 0.3" in h.out and "+ motion chip.pop" in h.out
    same = cli("diff", EXAMPLE, EXAMPLE, "--json")
    assert same.code == 0 and same.json["status"] == "empty" and same.json["result"]["change_count"] == 0
    # an invalid side is refused
    bad = copy.deepcopy(example_doc)
    bad["tokens"]["duration.base"] = "duration.base"
    r = cli("diff", EXAMPLE, write_json(tmp_path / "bad.motion.json", bad), "--json")
    assert r.code == 2 and r.json["details"]["errors"][0]["code"] == "TOKEN_CYCLE"
