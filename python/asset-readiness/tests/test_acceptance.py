"""Required tests of specs/asset-readiness.md section 5, by name. Fixtures are generated here."""
from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import tracemalloc
from pathlib import Path

import numpy as np
import pytest

from builders import Gltf, jpeg_bytes, make_glb, png_bytes, skinned
from conftest import ROOT, check_json, rule_result, run_cli, run_subprocess, threshold

from asset_readiness import inspect_file
from asset_readiness.errors import AssetError
from asset_readiness.rules import evaluate, validate_rules


# ---------------------------------------------------------------------------------------------
def test_glb_counts_exact(tmp_path: Path) -> None:
    g = Gltf()
    png = png_bytes(64, 32, color_type=6)
    jpg = jpeg_bytes(48, 16)
    m_png = g.texture_material(g.image_embedded(png, "image/png"))
    m_jpg = g.texture_material(g.image_embedded(jpg, "image/jpeg"))
    mesh_a, tris_a, verts_a = g.grid_mesh(1234, material=m_png, name="A")
    mesh_b, tris_b, verts_b = g.grid_mesh(7, material=m_jpg, name="B")
    # mesh C: one non-indexed triangle list (9 vertices = 3 triangles) + one triangle strip (6 indices = 4 triangles)
    pos = np.random.default_rng(1).random((9, 3)).astype(np.float32)
    pa = g.accessor(pos, "VEC3", 5126)
    strip_idx = np.array([0, 1, 2, 3, 4, 5], np.uint16)
    ia = g.accessor(strip_idx, "SCALAR", 5123, minmax=False)
    target = g.accessor(np.zeros((9, 3), np.float32), "VEC3", 5126)
    g._list("meshes").append({"name": "C", "primitives": [
        {"attributes": {"POSITION": pa}, "mode": 4, "targets": [{"POSITION": target}, {"POSITION": target}]},
        {"attributes": {"POSITION": pa}, "indices": ia, "mode": 5}]})
    mesh_c = len(g.doc["meshes"]) - 1
    nodes = [g.node(mesh=mesh_a), g.node(mesh=mesh_b, translation=[5, 0, 0]), g.node(mesh=mesh_c)]
    skin_node = skinned(g, joints=3, influences=2)
    g._list("animations").append({"channels": [{"sampler": 0, "target": {"node": 0, "path": "translation"}}],
                                  "samplers": [{"input": pa, "output": pa}]})
    g.scene(nodes + [skin_node, 3])  # node 3 = skin root joint
    p = tmp_path / "counts.glb"
    p.write_bytes(g.glb())

    rec = inspect_file(str(p))
    f, t = rec["facts"], rec["facts"]["totals"]
    expected_tris = [tris_a, tris_b, 3 + 4, 1]
    assert [m["triangles"] for m in f["meshes"]] == expected_tris
    assert t["triangles"] == sum(expected_tris)
    assert [m["vertices"] for m in f["meshes"]] == [verts_a, verts_b, 9 + 9, 4]
    assert t["meshes"] == 4 and t["primitives"] == 5
    assert t["materials"] == 2 and t["textures"] == 2 and t["images"] == 2
    assert [(i["format"], i["width"], i["height"], i["has_alpha"]) for i in f["images"]] == \
        [("png", 64, 32, True), ("jpeg", 48, 16, False)]
    assert t["skins"] == 1 and t["joints_max"] == 3
    assert t["morph_targets_max"] == 2
    assert t["animations"] == 1
    assert f["meshes"][3]["primitives"][0]["max_influences"] == 2
    assert f["meshes"][0]["materials"] == [m_png]
    assert f["meshes"][2]["primitives"][1]["mode"] == "TRIANGLE_STRIP"
    assert f["format"] == "glb" and f["container"]["glb_version"] == 2


# ---------------------------------------------------------------------------------------------
def _gltf_with_external(folder: Path, uri: str, binname: str | None = None) -> Path:
    g = Gltf()
    mi, _, _ = g.grid_mesh(2)
    g.scene([g.node(mesh=mi)])
    g.finish_buffers(uri=uri)
    if binname:
        (folder / binname).parent.mkdir(parents=True, exist_ok=True)
        (folder / binname).write_bytes(bytes(g.bin))
    p = folder / "model.gltf"
    p.write_text(json.dumps(g.doc), encoding="utf-8")
    return p, bytes(g.bin)


@pytest.mark.parametrize("uri", [
    "../outside.bin", "..%2Foutside.bin", "%2e%2e/outside.bin", "%2E%2E%5Coutside.bin", "..\\outside.bin",
    "sub/../../outside.bin", "sub/%2e%2e/%2e%2e/outside.bin",
])
def test_glb_external_bin_inside_folder_only(tmp_path: Path, uri: str) -> None:
    asset_dir = tmp_path / "asset"
    asset_dir.mkdir()
    (asset_dir / "sub").mkdir()
    p, data = _gltf_with_external(asset_dir, uri)
    (tmp_path / "outside.bin").write_bytes(data)  # a real file is there: it must still be refused
    code, obj = check_json(p)
    assert code == 2
    assert obj["schema"] == "tig.error/v0" and obj["exit_code"] == 2
    assert obj["details"]["files"][0]["reason"] == "REFERENCE_UNSAFE"


def test_glb_external_bin_inside_folder_allowed(tmp_path: Path) -> None:
    p, _ = _gltf_with_external(tmp_path, "sub/data.bin", "sub/data.bin")
    code, obj = check_json(p)
    assert code == 0, obj
    assert obj["result"]["files"][0]["facts"]["buffers"][0]["origin"] == "file"
    assert obj["result"]["files"][0]["facts"]["totals"]["triangles"] == 2


def test_glb_external_bin_link_escape_refused(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    asset_dir = tmp_path / "asset"
    asset_dir.mkdir()
    p, data = _gltf_with_external(asset_dir, "link/data.bin")
    (outside / "data.bin").write_bytes(data)
    link = asset_dir / "link"
    try:
        os.symlink(outside, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        if sys.platform != "win32":
            pytest.skip("cannot create a symlink here")
        import _winapi
        try:
            _winapi.CreateJunction(str(outside), str(link))
        except OSError:
            pytest.skip("cannot create a symlink or junction here")
    code, obj = check_json(p)
    assert code == 2
    assert obj["details"]["files"][0]["reason"] == "REFERENCE_UNSAFE"


# ---------------------------------------------------------------------------------------------
def _cube(g: Gltf) -> int:
    corners = np.array([[x, y, z] for x in (-0.5, 0.5) for y in (-0.5, 0.5) for z in (-0.5, 0.5)], np.float32)
    pa = g.accessor(corners, "VEC3", 5126)
    idx = np.array([0, 1, 2, 1, 3, 2, 4, 5, 6, 5, 7, 6], np.uint16)
    ia = g.accessor(idx, "SCALAR", 5123, minmax=False)
    g._list("meshes").append({"primitives": [{"attributes": {"POSITION": pa}, "indices": ia}]})
    return len(g.doc["meshes"]) - 1


def test_gltf_node_transforms_bounds(tmp_path: Path) -> None:
    g = Gltf()
    cube = _cube(g)
    s = np.sqrt(0.5)
    # TRS: scale x2 on X, then 90 degrees about +Z, then translate (10, 0, 0)
    a = g.node(mesh=cube, translation=[10, 0, 0], rotation=[0, 0, s, s], scale=[2, 1, 1])
    # matrix (column-major): uniform scale 3, translation (0, 5, 0); child translated (0, 0, 3)
    c = g.node(mesh=cube, translation=[0, 0, 3])
    b = g.node(matrix=[3, 0, 0, 0, 0, 3, 0, 0, 0, 0, 3, 0, 0, 5, 0, 1], children=[c])
    g.node(mesh=cube, translation=[1000, 1000, 1000])  # not in the scene: ignored
    g.scene([a, b])
    p = tmp_path / "bounds.glb"
    p.write_bytes(g.glb())
    # ground truth by hand: node a -> x [9.5, 10.5], y [-1, 1], z [-0.5, 0.5];
    # node c in b -> centre (0, 5, 9), half-size 1.5 -> x [-1.5, 1.5], y [3.5, 6.5], z [7.5, 10.5]
    bounds = inspect_file(str(p))["facts"]["scene"]["bounds"]
    assert np.allclose(bounds["min"], [-1.5, -1.0, -0.5], atol=1e-5)
    assert np.allclose(bounds["max"], [10.5, 6.5, 10.5], atol=1e-5)
    assert bounds["max_extent"] == pytest.approx(12.0, abs=1e-5)


def test_gltf_bounds_computed_without_minmax(tmp_path: Path) -> None:
    g = Gltf()
    mi, _, _ = g.grid_mesh(8, scale=4.0, minmax=False)
    g.scene([g.node(mesh=mi, translation=[1, 0, 0])])
    p = tmp_path / "nominmax.glb"
    p.write_bytes(g.glb())
    b = inspect_file(str(p))["facts"]["scene"]["bounds"]
    assert np.allclose(b["min"], [1, 0, 0]) and np.allclose(b["max"], [5, 4, 0])


# ---------------------------------------------------------------------------------------------
def test_png_jpeg_headers(tmp_path: Path) -> None:
    cases = [
        ("rgb.png", png_bytes(37, 21, 2), dict(format="png", width=37, height=21, has_alpha=False, bit_depth=8, color="rgb")),
        ("rgba.png", png_bytes(5, 6, 6), dict(format="png", width=5, height=6, has_alpha=True, alpha_source="channel")),
        ("gray_trns.png", png_bytes(4, 4, 0, trns=True), dict(has_alpha=True, alpha_source="tRNS", color="grayscale")),
        ("palette.png", png_bytes(3, 3, 3), dict(color="palette", has_alpha=False)),
        ("ga16.png", png_bytes(9, 2, 4, 16), dict(bit_depth=16, has_alpha=True, color="grayscale_alpha")),
        ("base.jpg", jpeg_bytes(640, 480), dict(format="jpeg", width=640, height=480, progressive=False, cmyk=False, color="ycbcr")),
        ("prog.jpg", jpeg_bytes(300, 200, progressive=True), dict(progressive=True, width=300, height=200)),
        ("cmyk.jpg", jpeg_bytes(120, 80, components=4, adobe=0), dict(cmyk=True, color="cmyk", channels=4, width=120)),
        ("ycck.jpg", jpeg_bytes(120, 80, components=4, adobe=2), dict(cmyk=True, color="ycck")),
        ("gray.jpg", jpeg_bytes(10, 10, components=1), dict(color="grayscale", channels=1, has_alpha=False)),
        ("p12.jpg", jpeg_bytes(10, 11, precision=12), dict(bit_depth=12, height=11)),
    ]
    for name, data, expect in cases:
        p = tmp_path / name
        p.write_bytes(data)
        rec = inspect_file(str(p))
        im = rec["facts"]["image"]
        for k, v in expect.items():
            assert im[k] == v, (name, k, im[k], v)
        assert im["bytes"] == len(data) == rec["input"]["size"]


# ---------------------------------------------------------------------------------------------
def test_obj_triangulation(tmp_path: Path) -> None:
    (tmp_path / "tex.png").write_bytes(png_bytes(256, 128, 6))
    (tmp_path / "m.mtl").write_text("newmtl red\nKd 1 0 0\nmap_Kd -s 1 1 1 tex.png\n", encoding="utf-8")
    lines = ["mtllib m.mtl", "o first"]
    lines += [f"v {i} {i % 3} {i * 0.5}" for i in range(6)]
    lines += ["vt 0 0", "vt 1 0", "vt 1 1", "vn 0 0 1"]
    lines += ["usemtl red", "f 1 2 3",                          # triangle: 1
              "f 1/1 2/2 3/3 4/1",                              # quad: 2
              "f 1//1 2//1 3//1 4//1 5//1",                     # pentagon: 3
              "o second",
              "f -6/-3/-1 -5/-2/-1 -4/-1/-1 -3/-3/-1 -2/-2/-1 -1/-1/-1",  # hexagon, negative: 4
              "f 1 2"]                                           # degenerate: 0
    p = tmp_path / "poly.obj"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    rec = inspect_file(str(p))
    f = rec["facts"]
    assert f["totals"]["triangles"] == 1 + 2 + 3 + 4
    assert f["totals"]["vertices"] == 6 and f["totals"]["faces"] == 5
    assert f["totals"]["polygons"] == {"triangles": 1, "quads": 1, "ngons": 2}
    assert [(m["name"], m["triangles"]) for m in f["meshes"]] == [("first", 6), ("second", 4)]
    assert f["mtllibs"][0]["found"] and f["mtllibs"][0]["materials"] == 1
    assert f["images"][0]["width"] == 256 and f["images"][0]["has_alpha"] is True
    assert any(w["code"] == "OBJ_DEGENERATE_FACES" for w in rec["warnings"])
    assert f["scene"]["bounds"]["max"] == [5.0, 2.0, 2.5]


# ---------------------------------------------------------------------------------------------
def test_fbx_header_only_reported_as_not_inspected(tmp_path: Path) -> None:
    binary = b"Kaydara FBX Binary  \x00\x1a\x00" + struct.pack("<I", 7400) + os.urandom(200)
    ascii_ = b"; FBX 7.3.0 project file\n; ----\nFBXHeaderExtension:  {\n FBXHeaderVersion: 1003\n FBXVersion: 7300\n}\n"
    for name, data, enc, ver in (("b.fbx", binary, "binary", 7400), ("a.fbx", ascii_, "ascii", 7300)):
        p = tmp_path / name
        p.write_bytes(data)
        code, obj = check_json(p)
        assert code == 0, obj
        f = obj["result"]["files"][0]
        assert f["facts"]["fbx"] == {"encoding": enc, "version": ver, "version_text": f"{ver // 1000}.{(ver % 1000) // 100}"}
        assert f["facts"]["inspected"] is False and "not parsed" in f["facts"]["not_inspected"]
        assert any(w["code"] == "FBX_NOT_INSPECTED" for w in f["warnings"])
        for rid in ("RBX-TRI-PER-MESH", "RBX-SKIN-INFLUENCES", "RBX-SKIN-JOINTS", "RBX-UV-SETS"):
            assert rule_result(obj, rid)["result"] == "not_inspected"
        assert rule_result(obj, "RBX-FORMAT-MESH")["result"] == "pass"
        assert f["summary"]["not_inspected"] >= 4
        code, out, _ = run_cli("check", str(p))
        assert "content NOT inspected" in out and "[NOT_INSPECTED]" in out


# ---------------------------------------------------------------------------------------------
def test_rules_have_sources_and_labels(rules: dict) -> None:
    assert validate_rules(rules) == []
    assert rules["rules"]
    for r in rules["rules"]:
        src = r["source"]
        assert r["label"] in ("REPORTED", "INFERRED", "VERIFIED")
        assert len(src["read_on"]) == 10
        if r["label"] == "REPORTED":
            assert src["url"].startswith("https://create.roblox.com/docs/"), r["id"]
            assert src["quote_summary"].strip()
        elif r["label"] == "INFERRED":
            assert len(src["inferred_reason"]) >= 20, r["id"]
        else:
            assert src["evidence_record"]
    # the validator rejects a rule with neither
    bad = json.loads(json.dumps(rules))
    bad["rules"][0]["label"] = "INFERRED"
    bad["rules"][0]["source"].pop("inferred_reason", None)
    assert validate_rules(bad)
    bad2 = json.loads(json.dumps(rules))
    bad2["rules"][0]["source"]["url"] = None
    assert validate_rules(bad2)
    # the CLI lists every rule with label and source
    code, out, _ = run_cli("rules", "--json")
    obj = json.loads(out)
    assert code == 0 and [r["id"] for r in obj["result"]["rules"]] == [r["id"] for r in rules["rules"]]
    code, out, _ = run_cli("rules")
    for r in rules["rules"]:
        assert r["id"] in out and r["label"] in out


# ---------------------------------------------------------------------------------------------
def _mesh_glb(path: Path, tris: int) -> None:
    g = Gltf()
    mi, t, _ = g.grid_mesh(tris)
    assert t == tris
    g.scene([g.node(mesh=mi)])
    path.write_bytes(g.glb())


def _gray_png(n: int) -> bytes:
    return png_bytes(n, n, 0)


def test_boundary_assets_hit_rules(tmp_path: Path, rules: dict) -> None:
    lim = threshold(rules, "RBX-TRI-PER-MESH")
    for n, want, code_want in ((lim - 1, "pass", 0), (lim, "pass", 0), (lim + 1, "fail", 3)):
        p = tmp_path / f"tri{n}.glb"
        _mesh_glb(p, n)
        code, obj = check_json(p)
        r = rule_result(obj, "RBX-TRI-PER-MESH")
        assert (r["result"], r["measured"], code) == (want, n, code_want)

    tex = threshold(rules, "RBX-TEX-MAX-DIM")
    for n, want in ((tex - 1, "pass"), (tex, "pass"), (tex + 1, "fail")):
        p = tmp_path / f"tex{n}.png"
        p.write_bytes(_gray_png(n))
        code, obj = check_json(p)
        assert rule_result(obj, "RBX-TEX-MAX-DIM")["result"] == want
        assert code == (3 if want == "fail" else 0)
        # the same image embedded in a GLB
        g = Gltf()
        mat = g.texture_material(g.image_embedded(p.read_bytes(), "image/png"))
        mi, _, _ = g.grid_mesh(2, material=mat)
        g.scene([g.node(mesh=mi)])
        q = tmp_path / f"tex{n}.glb"
        q.write_bytes(g.glb())
        code, obj = check_json(q)
        assert rule_result(obj, "RBX-TEX-MAX-DIM")["result"] == want

    up = threshold(rules, "RBX-IMAGE-UPLOAD-DIM")
    for n, want in ((up - 1, "pass"), (up, "fail")):  # "smaller than": the limit itself fails
        p = tmp_path / f"up{n}.png"
        p.write_bytes(png_bytes(n, 1, 0))
        code, obj = check_json(p)
        assert rule_result(obj, "RBX-IMAGE-UPLOAD-DIM")["result"] == want

    jl = threshold(rules, "RBX-SKIN-JOINTS")
    for n, want in ((jl - 1, "pass"), (jl, "pass"), (jl + 1, "warn")):  # warn severity: breach = warn
        g = Gltf()
        g.scene([skinned(g, n, 4), 0])
        p = tmp_path / f"joints{n}.glb"
        p.write_bytes(g.glb())
        code, obj = check_json(p)
        assert rule_result(obj, "RBX-SKIN-JOINTS")["result"] == want
        assert rule_result(obj, "RBX-SKIN-JOINTS")["measured"] == n

    il = threshold(rules, "RBX-SKIN-INFLUENCES")
    for n, want in ((il - 1, "pass"), (il, "pass"), (il + 1, "fail")):
        g = Gltf()
        g.scene([skinned(g, 8, n), 0])
        p = tmp_path / f"infl{n}.glb"
        p.write_bytes(g.glb())
        code, obj = check_json(p)
        assert rule_result(obj, "RBX-SKIN-INFLUENCES")["result"] == want


# ---------------------------------------------------------------------------------------------
def _glb_doc_with_view(count: int, view_len: int, with_view: bool = True, buf_len: int | None = None) -> bytes:
    bin_ = bytes(view_len)
    acc = {"componentType": 5126, "count": count, "type": "VEC3", "min": [0, 0, 0], "max": [1, 1, 1]}
    if with_view:
        acc["bufferView"] = 0
    doc = {"asset": {"version": "2.0"}, "buffers": [{"byteLength": buf_len or view_len}],
           "bufferViews": [{"buffer": 0, "byteLength": view_len}], "accessors": [acc],
           "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}], "nodes": [{"mesh": 0}],
           "scenes": [{"nodes": [0]}]}
    return make_glb(doc, bin_)


def _corrupt_cases() -> list[tuple[str, str, bytes]]:
    good_png = png_bytes(16, 16, 2)
    good_glb = _glb_doc_with_view(3, 36)
    lie_total = bytearray(good_glb)
    struct.pack_into("<I", lie_total, 8, 2**31)
    lie_chunk = bytearray(good_glb)
    struct.pack_into("<I", lie_chunk, 12, 2**32 - 8)
    huge_png = bytearray(good_png)
    struct.pack_into(">I", huge_png, 33, 2**32 - 1)  # first chunk after IHDR
    deep = b"[" * 200000 + b"]" * 200000
    deep_json = b'{"x": ' + b"[" * 100000 + b"]" * 100000 + b', "asset": {"version": "2.0"}}'
    deep_json += b" " * (-len(deep_json) % 4)
    body = struct.pack("<II", len(deep_json), 0x4E4F534A) + deep_json
    deep_glb = struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body
    return [
        ("glb_header_length_lie.glb", "GLB_LENGTH_MISMATCH", bytes(lie_total)),
        ("glb_chunk_length_lie.glb", "GLB_CHUNK_LENGTH", bytes(lie_chunk)),
        ("glb_truncated.glb", "GLB_LENGTH_MISMATCH", good_glb[:-10]),
        ("glb_header_only.glb", "GLB_TRUNCATED", good_glb[:7]),
        ("huge_count_view.glb", "GLTF_ACCESSOR_OVERRUN", _glb_doc_with_view(10**12, 36)),
        ("huge_count_noview.glb", "GLTF_COUNT_IMPLAUSIBLE", _glb_doc_with_view(10**15, 36, with_view=False)),
        ("huge_buffer.glb", "GLB_BIN_SHORT", _glb_doc_with_view(3, 36, buf_len=10**15)),
        ("deep_json.glb", "GLTF_JSON_DEPTH", deep_glb),
        ("garbage.gltf", "GLTF_JSON_SYNTAX", b'{"asset": {"version": "2.0"}, "meshes": [ }'),
        ("deep.gltf", "GLTF_JSON_DEPTH", deep),
        ("png_truncated.png", "PNG_TRUNCATED", good_png[:-20]),
        ("png_huge_chunk.png", "PNG_CHUNK_LENGTH", bytes(huge_png)),
        ("jpeg_truncated.jpg", "JPEG_TRUNCATED", jpeg_bytes(10, 10)[:30]),
        ("obj_bad_index.obj", "OBJ_INDEX_OUT_OF_RANGE", b"v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 4000000000\n"),
    ]


def test_corrupt_and_huge_declared_counts(tmp_path: Path) -> None:
    for name, reason, data in _corrupt_cases():
        p = tmp_path / name
        p.write_bytes(data)
        tracemalloc.start()
        try:
            code, obj = check_json(p)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        assert code == 2, (name, obj)
        assert obj["schema"] == "tig.error/v0" and obj["code"] in ("INPUT_UNREADABLE", "INPUT_UNSUPPORTED")
        assert obj["details"]["files"][0]["reason"] == reason, (name, obj["details"]["files"][0])
        # bounded memory: at most a few times the file itself plus a fixed allowance
        assert peak < 16 * 2**20 + 8 * len(data), (name, peak)
    # and through a real process: no traceback, one JSON object, exit 2
    p = tmp_path / "huge_count_view.glb"
    cp = run_subprocess("check", str(p), "--json")
    assert cp.returncode == 2 and b"Traceback" not in cp.stderr
    assert json.loads(cp.stdout.decode("utf-8"))["exit_code"] == 2


# ---------------------------------------------------------------------------------------------
def test_non_ascii_paths(tmp_path: Path) -> None:
    folder = tmp_path / "ملفات Ünïcödé 模型"
    (folder / "قوام").mkdir(parents=True)
    g = Gltf()
    mi, tris, _ = g.grid_mesh(12)
    g.scene([g.node(mesh=mi)])
    from urllib.parse import quote
    g.finish_buffers(uri=quote("قوام/بيانات ü.bin"))
    (folder / "قوام" / "بيانات ü.bin").write_bytes(bytes(g.bin))
    gl = folder / "نموذج é.gltf"
    gl.write_text(json.dumps(g.doc), encoding="utf-8")
    raw = json.loads(gl.read_text(encoding="utf-8"))
    raw["buffers"][0]["uri"] = "قوام/بيانات ü.bin"  # unescaped non-ASCII uri also resolves
    gl2 = folder / "raw-uri.gltf"
    gl2.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    png = folder / "صورة ñ.png"
    png.write_bytes(png_bytes(8, 8, 6))
    obj = folder / "شكل.obj"
    (folder / "مادة.mtl").write_text("newmtl a\nmap_Kd صورة ñ.png\n", encoding="utf-8")
    obj.write_text("mtllib مادة.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="utf-8")

    code, res = check_json(gl, gl2, png, obj)
    assert code == 0, res
    files = res["result"]["files"]
    assert [f["input"]["path"] for f in files] == [str(gl), str(gl2), str(png), str(obj)]
    assert files[0]["facts"]["totals"]["triangles"] == tris == files[1]["facts"]["totals"]["triangles"]
    assert files[3]["facts"]["images"][0]["width"] == 8
    # through a real process, human and JSON output, with the folder as working directory
    cp = run_subprocess("check", gl.name, png.name, cwd=str(folder))
    assert cp.returncode == 0, cp.stderr.decode("utf-8", "replace")
    assert gl.name in cp.stdout.decode("utf-8")
    cp = run_subprocess("check", str(obj), "--json")
    assert json.loads(cp.stdout.decode("utf-8"))["result"]["files"][0]["input"]["path"] == str(obj)


# ---------------------------------------------------------------------------------------------
def test_experiment_generator_outputs_valid_files(tmp_path: Path, rules: dict) -> None:
    out = tmp_path / "exp"
    cp = subprocess.run([sys.executable, str(ROOT / "experiments" / "generate.py"), "--out", str(out)],
                        capture_output=True, timeout=600)
    assert cp.returncode == 0, cp.stderr
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert len(manifest["cases"]) >= 10
    seen_rules = set()
    for c in manifest["cases"]:
        p = out / c["file"]
        assert p.stat().st_size == c["bytes"]
        rec = inspect_file(str(p))  # re-parsed by our own parser; raises if invalid
        res = {r["id"]: r for r in evaluate(rec["facts"], rec["format"], rules)}
        assert res[c["rule"]]["result"] == c["expected_tool_result"], (c["file"], res[c["rule"]])
        seen_rules.add(c["rule"])
    assert {"RBX-TRI-PER-MESH", "RBX-TEX-MAX-DIM", "RBX-SKIN-JOINTS", "RBX-SCALE-RANGE"} <= seen_rules
    # never overwrites without --overwrite
    cp = subprocess.run([sys.executable, str(ROOT / "experiments" / "generate.py"), "--out", str(out)],
                        capture_output=True, timeout=600)
    assert cp.returncode == 2
