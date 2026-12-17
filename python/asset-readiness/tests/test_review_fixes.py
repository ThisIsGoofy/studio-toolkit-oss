"""Regression tests for the independent review of Stream J (one block per defect).

Fixtures re-create the reviewer's cases in code (no files are copied from the review folder).
"""
from __future__ import annotations

import json
import sys
import struct
from pathlib import Path

import numpy as np
import pytest

from builders import Gltf, make_glb, png_bytes
from conftest import check_json, rule_result, run_cli, run_subprocess


def _tri_list_doc(ntri: int, generator: str = "t") -> tuple[dict, bytes]:
    pos = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0) * ntri
    doc = {"asset": {"version": "2.0", "generator": generator},
           "buffers": [{"byteLength": len(pos)}], "bufferViews": [{"buffer": 0, "byteLength": len(pos)}],
           "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3 * ntri, "type": "VEC3",
                          "min": [0, 0, 0], "max": [1, 1, 0]}],
           "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
           "nodes": [{"mesh": 0}], "scenes": [{"nodes": [0]}], "scene": 0}
    return doc, pos


def _limit(rules: dict) -> int:
    return next(r for r in rules["rules"] if r["id"] == "RBX-TRI-PER-MESH")["threshold"]


# ---------------------------------------------------------------- fix 1: anchored format detection
def test_fix1_fbx_spoofs_are_not_fbx(tmp_path: Path, rules: dict) -> None:
    n = _limit(rules) + 5000
    # OBJ whose first line is a comment containing an FBX header
    obj = tmp_path / "spoof.obj"
    obj.write_text("# ; FBX 7.4.0 exported then converted\nv 0 0 0\nv 1 0 0\nv 0 1 0\n" + "f 1 2 3\n" * n,
                   encoding="utf-8")
    # glTF / GLB whose generator string is an FBX header
    doc, pos = _tri_list_doc(n, generator="; FBX 7.4.0 project file")
    glb = tmp_path / "spoof.glb"
    glb.write_bytes(make_glb(doc, pos))
    (tmp_path / "tri.bin").write_bytes(pos)
    doc2 = json.loads(json.dumps(doc))
    doc2["buffers"][0]["uri"] = "tri.bin"
    gltf = tmp_path / "spoof.gltf"
    gltf.write_text(json.dumps(doc2), encoding="utf-8")
    # the same glTF under an unknown extension: content signature '{' -> glTF, never FBX
    other = tmp_path / "spoof.model"
    other.write_text(json.dumps(doc2), encoding="utf-8")
    for p, fmt in ((obj, "obj"), (glb, "glb"), (gltf, "gltf"), (other, "gltf")):
        code, res = check_json(p)
        f = res["result"]["files"][0]
        assert (code, f["format"], f["facts"]["totals"]["triangles"]) == (3, fmt, n), p.name
        assert rule_result(res, "RBX-TRI-PER-MESH")["result"] == "fail"
        code2, out, _ = run_cli("check", str(p))
        assert code2 == 3 and "NOT inspected" not in out


def test_fix1_fbx_detection_anchored(tmp_path: Path) -> None:
    # a real ASCII FBX header on the first non-blank line, .fbx extension -> FBX
    p = tmp_path / "a.fbx"
    p.write_bytes(b"\n\n  ; FBX 7.5.0 project file\nFBXHeaderExtension:  {\n FBXVersion: 7500\n}\n")
    code, res = check_json(p)
    assert code == 0 and res["result"]["files"][0]["facts"]["fbx"]["version"] == 7500
    # same header, no extension -> FBX by anchored signature
    q = tmp_path / "noext"
    q.write_bytes(p.read_bytes())
    code, res = check_json(q)
    assert code == 0 and res["result"]["files"][0]["format"] == "fbx"
    # FBX text that is not on the first non-blank line, or a binary magic not at offset 0 -> exit 2
    bad = tmp_path / "late.fbx"
    bad.write_bytes(b"hello\n; FBX 7.4.0 project file\nFBXVersion: 7400\n")
    code, res = check_json(bad)
    assert code == 2 and res["details"]["files"][0]["reason"] == "FBX_HEADER"
    bad.write_bytes(b"\x00" + b"Kaydara FBX Binary  \x00\x1a\x00" + struct.pack("<I", 7400))
    code, res = check_json(bad)
    assert code == 2 and res["details"]["files"][0]["reason"] == "FBX_HEADER"
    # a .obj that starts with an FBX header line: the extension's parser is used and succeeds
    o = tmp_path / "header.obj"
    o.write_text("; FBX 7.4.0 project file\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="utf-8")
    code, res = check_json(o)
    f = res["result"]["files"][0]
    assert code == 0 and f["format"] == "obj" and f["facts"]["totals"]["triangles"] == 1
    assert any(w["code"] == "EXTENSION_MISMATCH" for w in f["warnings"])
    # a .glb that is really a binary FBX: the GLB parser fails -> exit 2 naming both
    g = tmp_path / "fake.glb"
    g.write_bytes(b"Kaydara FBX Binary  \x00\x1a\x00" + struct.pack("<I", 7400) + bytes(64))
    code, res = check_json(g)
    d = res["details"]["files"][0]
    assert code == 2 and d["reason"] == "GLB_MAGIC" and d["details"]["content_signature"] == "fbx"


# ---------------------------------------------------------------- fix 2: any whitespace in OBJ/MTL
def test_fix2_obj_tabs_and_mixed_whitespace(tmp_path: Path, rules: dict) -> None:
    n = _limit(rules) + 5000
    lines = ["v\t0 0 0", "v\t1 0 0", "v\t0 1 0", "v 0 0 0", "v 1 0 0", "v 0 1 0"] + ["f\t4 5 6"] * n
    p = tmp_path / "tabs.obj"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    code, res = check_json(p)
    assert code == 3 and res["result"]["files"][0]["facts"]["totals"]["triangles"] == n
    # mixed whitespace everywhere, MTL with tabs, two mtllib names on one line, a name with a space
    (tmp_path / "tex.png").write_bytes(png_bytes(16, 8))
    (tmp_path / "a.mtl").write_text("newmtl\tred\nmap_Kd\t-s 1 1 1\ttex.png\n", encoding="utf-8")
    (tmp_path / "b.mtl").write_text("newmtl  blue\n", encoding="utf-8")
    (tmp_path / "with space.mtl").write_text("newmtl x\n", encoding="utf-8")
    q = tmp_path / "mixed.obj"
    q.write_text("mtllib\ta.mtl  b.mtl\nmtllib with space.mtl\no \t first\n"
                 "v \t 0\t0  0\nv\t\t1 0\t0\nv 0 1 0\nv 1 1 0\nvt\t0 0\n"
                 "usemtl\tred\nf \t1/1\t2/1  3/1 \t4/1\ng\tA\tB\n", encoding="utf-8")
    code, res = check_json(q)
    f = res["result"]["files"][0]["facts"]
    assert code == 0
    assert f["totals"]["triangles"] == 2 and f["totals"]["vertices"] == 4 and f["totals"]["groups"] == 2
    assert [m["name"] for m in f["mtllibs"]] == ["a.mtl", "b.mtl", "with space.mtl"]
    assert all(m["found"] for m in f["mtllibs"]) and f["mtllibs"][0]["materials"] == 1
    assert f["images"][0]["width"] == 16 and f["materials_used"] == ["red"]
    assert f["meshes"][0]["name"] == "first"


# ---------------------------------------------------------------- fix 3: no raw JSON values in facts
def _deep_alpha_glb(path: Path, depth: int, mime: object = "image/png") -> None:
    pos = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    j = ('{"asset":{"version":"2.0","generator":' + json.dumps("g" * 5000) + '},'
         '"buffers":[{"byteLength":36}],"bufferViews":[{"buffer":0,"byteLength":36}],'
         '"accessors":[{"bufferView":0,"componentType":5126,"count":3,"type":"VEC3","min":[0,0,0],"max":[1,1,0]}],'
         '"meshes":[{"name":' + "[" * depth + "]" * depth + ',"primitives":[{"attributes":{"POSITION":0},"material":0}]}],'
         '"images":[{"uri":"missing.png","mimeType":' + json.dumps(mime) + '}],'
         '"materials":[{"alphaMode":' + "[" * depth + "]" * depth + '}]}').encode()
    j += b" " * (-len(j) % 4)
    body = struct.pack("<II", len(j), 0x4E4F534A) + j + struct.pack("<II", 36, 0x004E4942) + pos
    path.write_bytes(b"glTF" + struct.pack("<II", 2, 12 + len(body)) + body)


@pytest.mark.parametrize("depth", [960, 995, 1100])
def test_fix3_deep_values_not_copied(tmp_path: Path, depth: int) -> None:
    p = tmp_path / f"deep{depth}.glb"
    _deep_alpha_glb(p, depth, mime={"x": [[[[1]]]]})
    code_h, out_h, err_h = run_cli("check", str(p))
    code_j, out_j, err_j = run_cli("check", str(p), "--json")
    assert "Traceback" not in err_h + err_j
    if sys.version_info < (3, 12) and code_h != 0:
        # Python 3.10/3.11's json decoder recurses in Python and hits the recursion limit near 1,000 levels; the
        # file is then rejected cleanly (KNOWN_LIMITATIONS). 3.12+ parses it and drops the deep values.
        assert code_h == code_j == 2, (err_h, err_j)
        assert "JSON nesting too deep" in err_h and "JSON nesting too deep" in err_j
        return
    assert code_h == code_j == 0, (err_h, err_j)
    res = json.loads(out_j)
    f = res["result"]["files"][0]["facts"]
    assert f["materials"][0]["alpha_mode"] is None and f["meshes"][0]["name"] is None
    assert f["images"][0]["mime_type"] is None
    assert len(f["asset"]["generator"]) == 256
    codes = {w["code"] for w in res["warnings"]}
    assert {"GLTF_FIELD_TYPE", "GLTF_FIELD_LONG"} <= codes
    # a fresh process gives the same exit code with and without --json
    assert run_subprocess("check", str(p)).returncode == run_subprocess("check", str(p), "--json").returncode == 0


def test_fix3_alpha_mode_values(tmp_path: Path) -> None:
    g = Gltf()
    mat = g.texture_material(g.image_embedded(png_bytes(4, 4), "image/webp"))
    g.doc["materials"][mat]["alphaMode"] = "SPARKLY"
    mi, _, _ = g.grid_mesh(2, material=mat)
    g.scene([g.node(mesh=mi)])
    p = tmp_path / "a.glb"
    p.write_bytes(g.glb())
    code, res = check_json(p)
    f = res["result"]["files"][0]["facts"]
    assert code == 0 and f["materials"][0]["alpha_mode"] == "SPARKLY" and f["images"][0]["mime_type"] == "image/webp"
    assert sum(w["code"] == "GLTF_FIELD_VALUE" for w in res["warnings"]) == 2


def test_fix3_clean_is_iterative() -> None:
    from asset_readiness.cli import _clean
    deep: object = 1.0
    for _ in range(100_000):
        deep = [deep]
    out = _clean({"a": deep, "b": float("nan"), "c": [float("inf"), {"d": -float("inf"), "e": 2.5}]})
    assert out["b"] is None and out["c"] == [None, {"d": None, "e": 2.5}]
    x = out["a"]
    for _ in range(100_000):
        x = x[0]
    assert x == 1.0


# ---------------------------------------------------------------- fix 4: index accessors are raw integers
def _norm_index_glb(path: Path, normalized: object) -> None:
    pos = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    idx = bytes([0, 1, 200, 0])
    acc = {"bufferView": 1, "componentType": 5121, "count": 3, "type": "SCALAR"}
    if normalized is not None:
        acc["normalized"] = normalized
    doc = {"asset": {"version": "2.0"}, "buffers": [{"byteLength": 40}],
           "bufferViews": [{"buffer": 0, "byteLength": 36}, {"buffer": 0, "byteOffset": 36, "byteLength": 3}],
           "accessors": [{"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3",
                          "min": [0, 0, 0], "max": [1, 1, 0]}, acc],
           "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}]}],
           "nodes": [{"mesh": 0}], "scenes": [{"nodes": [0]}]}
    path.write_bytes(make_glb(doc, pos + idx))


@pytest.mark.parametrize("normalized,reason", [
    (True, "GLTF_INDICES_NORMALIZED"),     # was accepted: 200/255 < 3 vertices hid the bad index
    (None, "GLTF_INDEX_OUT_OF_RANGE"),
    (False, "GLTF_INDEX_OUT_OF_RANGE"),
    ("yes", "GLTF_INVALID_TYPE"),
])
def test_fix4_normalized_indices(tmp_path: Path, normalized: object, reason: str) -> None:
    p = tmp_path / "n.glb"
    _norm_index_glb(p, normalized)
    code, res = check_json(p)
    assert code == 2 and res["details"]["files"][0]["reason"] == reason


def test_fix4_max_index_reads_raw(tmp_path: Path) -> None:
    from asset_readiness.gltf import GltfReader
    g = Gltf()
    g.accessor(np.zeros((300, 3), np.float32), "VEC3", 5126)
    g.accessor(np.array([0, 1, 255], np.uint8), "SCALAR", 5121, minmax=False, normalized=True)
    p = tmp_path / "raw.glb"
    p.write_bytes(g.glb())
    r = GltfReader(str(p), p.stat().st_size, True)
    try:
        doc, bin_src = r._read_container()
        r.buffers, r.views, r.accessors = doc["buffers"], doc["bufferViews"], doc["accessors"]
        r._load_buffers(bin_src)
        r._check_views()
        r.acc_info = [r._check_accessor(i, a) for i, a in enumerate(r.accessors)]
        assert r._max_index(1) == 255
    finally:
        r.close()


# ---------------------------------------------------------------- fix 5: hostile rules files
def _base_rule(**kw: object) -> dict:
    r = {"id": "X", "applies_to": ["glb"], "severity": "error", "label": "INFERRED", "notes": "",
         "check": "max_triangles_per_mesh", "threshold": 1,
         "source": {"url": None, "read_on": "2026-12-16", "inferred_reason": "a reason long enough to pass"}}
    r.update(kw)
    return r


RANGE = "bounds_extent_range"


@pytest.mark.parametrize("text", [
    '{"rules": [' + json.dumps(_base_rule(check=RANGE))[:-1].replace('"threshold": 1', '"threshold": {"min": NaN, "max": 10}') + '}]}',
    '{"rules": [' + json.dumps(_base_rule(check=RANGE)).replace('"threshold": 1', '"threshold": {"min": 0, "max": Infinity}') + ']}',
    '{"rules": [' + json.dumps(_base_rule(check=RANGE)).replace('"threshold": 1', '"threshold": {"min": -Infinity, "max": 1}') + ']}',
    '{"rules": [' + json.dumps(_base_rule(check=RANGE)).replace('"threshold": 1', '"threshold": {"min": 0, "max": 1e400}') + ']}',
    '{"rules": [' + json.dumps(_base_rule()).replace('"threshold": 1', '"threshold": NaN') + ']}',
    json.dumps({"rules": [_base_rule(check="uv_within_unit_square", threshold={"min": 0, "max": 1, "tolerance": "abc"})]}),
    json.dumps({"rules": [_base_rule(check="uv_within_unit_square", threshold={"min": 0, "max": 1, "tolerance": -1})]}),
    json.dumps({"rules": [_base_rule(check=RANGE, threshold={"min": "0", "max": 1})]}),
    json.dumps({"rules": [_base_rule(check=RANGE, threshold={"min": 0, "max": 1, "extra": 2})]}),
    json.dumps({"rules": [_base_rule(threshold=1.5)]}),
    json.dumps({"rules": [_base_rule(threshold=True)]}),
    json.dumps({"rules": [_base_rule(applies_to=[["glb"]])]}),
    json.dumps({"rules": [_base_rule(applies_to=[{"a": 1}])]}),
    json.dumps({"rules": [_base_rule(applies_to="glb")]}),
    json.dumps({"rules": [_base_rule(applies_to=["glb", "glb"])]}),
    json.dumps({"rules": [_base_rule(check=["max_triangles_per_mesh"])]}),
    json.dumps({"rules": [_base_rule(severity={"x": 1})]}),
    json.dumps({"rules": [_base_rule(label=["INFERRED"])]}),
    json.dumps({"rules": [_base_rule(notes={"deep": [1]})]}),
    json.dumps({"rules": [_base_rule(extra_field=1)]}),
    json.dumps({"rules": [_base_rule(label="REPORTED", source={"url": "https://example.com", "read_on": "2026-12-16",
                                                               "quote_summary": "x"})]}),
    json.dumps({"rules": [_base_rule(source={"url": None, "read_on": "2026-02-30",
                                             "inferred_reason": "a reason long enough to pass"})]}),
    json.dumps({"rules": [_base_rule(source={"url": None, "read_on": "2026-12-16", "inferred_reason": 5})]}),
    json.dumps({"rules": [_base_rule(id=7)]}),
    json.dumps({"rules": [_base_rule(), _base_rule()]}),
    json.dumps({"rules": [_base_rule()], "unknown": 1}),
    '{"rules": [], "rules": []}',
    '{"rules": [' + "[" * 5000 + "]" * 5000 + ']}',
    "[1, 2]",
])
def test_fix5_hostile_rules_are_argument_errors(tmp_path: Path, text: str) -> None:
    g = Gltf()
    mi, _, _ = g.grid_mesh(2)
    g.scene([g.node(mesh=mi)])
    asset = tmp_path / "m.glb"
    asset.write_bytes(g.glb())
    rp = tmp_path / "r.json"
    rp.write_text(text, encoding="utf-8")
    for argv in (("check", str(asset), "--rules", str(rp), "--json"), ("rules", "--rules", str(rp), "--json")):
        code, out, err = run_cli(*argv)
        assert code == 2, (argv[0], text[:120], out[:300])
        obj = json.loads(out)
        assert obj["code"] == "ARGUMENT_INVALID" and "Traceback" not in err


def test_fix5_valid_custom_rules_still_accepted(tmp_path: Path) -> None:
    rp = tmp_path / "ok.json"
    rp.write_text(json.dumps({"name": "custom", "rules": [
        _base_rule(), _base_rule(id="Y", check=RANGE, threshold={"min": 0.5, "max": 4}),
        _base_rule(id="Z", check="uv_within_unit_square", threshold={"min": 0, "max": 1, "tolerance": 0})]}),
        encoding="utf-8")
    code, out, _ = run_cli("rules", "--rules", str(rp), "--json")
    assert code == 0 and [r["id"] for r in json.loads(out)["result"]["rules"]] == ["X", "Y", "Z"]


# ---------------------------------------------------------------- extra from the review fixtures
@pytest.mark.parametrize("uri", ["CON", "nul.bin", "CONIN$", "com1.txt", ".. /secret.bin", ".../secret.bin",
                                 "..../secret.bin", "x.bin::$DATA", "sub./x.bin"])
def test_review_windows_names_refused(tmp_path: Path, uri: str) -> None:
    d = tmp_path / "a"
    d.mkdir()
    (tmp_path / "secret.bin").write_bytes(b"SECRETSECRET")
    p = d / "a.gltf"
    p.write_text(json.dumps({"asset": {"version": "2.0"}, "buffers": [{"byteLength": 4, "uri": uri}]}),
                 encoding="utf-8")
    code, res = check_json(p)
    assert code == 2 and res["details"]["files"][0]["reason"] == "REFERENCE_UNSAFE"
