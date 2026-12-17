"""Adversarial and edge-case tests beyond the spec's required list. Fixtures generated here."""
from __future__ import annotations

import base64
import hashlib
import json
import struct
import zlib
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from builders import Gltf, jpeg_bytes, make_glb, png_bytes, skinned
from conftest import check_json, rule_result, run_cli, run_subprocess

from asset_readiness import inspect_file
from asset_readiness.errors import AssetError


def reason_of(path: Path) -> str:
    code, obj = check_json(path)
    assert code == 2, obj
    assert obj["schema"] == "tig.error/v0"
    return obj["details"]["files"][0]["reason"]


def simple_doc(pos_acc: dict[str, Any] | None = None, view: dict[str, Any] | None = None, bin_len: int = 48,
               extra: dict[str, Any] | None = None) -> dict[str, Any]:
    doc = {"asset": {"version": "2.0"}, "buffers": [{"byteLength": bin_len}],
           "bufferViews": [view or {"buffer": 0, "byteLength": 36}],
           "accessors": [pos_acc or {"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3",
                                     "min": [0, 0, 0], "max": [1, 1, 0]}],
           "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
           "nodes": [{"mesh": 0}], "scenes": [{"nodes": [0]}]}
    doc.update(extra or {})
    return doc


def write_glb(tmp: Path, name: str, doc: dict, bin_: bytes | None = None) -> Path:
    if bin_ is None:
        bin_ = bytes(doc["buffers"][0]["byteLength"]) if doc.get("buffers") else None
    p = tmp / name
    p.write_bytes(make_glb(doc, bin_))
    return p


# ------------------------------------------------------------------ GLB container lies
def test_glb_chunk_lies(tmp_path: Path) -> None:
    good = make_glb(simple_doc(), bytes(48))
    # BIN chunk claims more than remains
    b = bytearray(good)
    jlen = struct.unpack_from("<I", b, 12)[0]
    struct.pack_into("<I", b, 20 + jlen, 10**6)
    (tmp_path / "binlie.glb").write_bytes(bytes(b))
    assert reason_of(tmp_path / "binlie.glb") == "GLB_CHUNK_LENGTH"
    # BIN chunk smaller than buffers[0].byteLength
    p = write_glb(tmp_path, "binshort.glb", simple_doc(bin_len=4096), bytes(48))
    assert reason_of(p) == "GLB_BIN_SHORT"
    # first chunk not JSON
    b = bytearray(good)
    struct.pack_into("<I", b, 16, 0x004E4942)
    (tmp_path / "nojson.glb").write_bytes(bytes(b))
    assert reason_of(tmp_path / "nojson.glb") == "GLB_NO_JSON"
    # wrong magic / version
    b = bytearray(good)
    b[0:4] = b"glTX"
    (tmp_path / "magic.glb").write_bytes(bytes(b))
    assert reason_of(tmp_path / "magic.glb") in ("FORMAT_MAGIC", "GLB_MAGIC")
    b = bytearray(good)
    struct.pack_into("<I", b, 4, 1)
    (tmp_path / "v1.glb").write_bytes(bytes(b))
    code, obj = check_json(tmp_path / "v1.glb")
    assert code == 2 and obj["code"] == "INPUT_UNSUPPORTED"
    # unknown trailing chunk: skipped with a warning
    extra = struct.pack("<II", 4, 0x12345678) + b"abcd"
    b = bytearray(good + extra)
    struct.pack_into("<I", b, 8, len(b))
    (tmp_path / "unknown.glb").write_bytes(bytes(b))
    code, obj = check_json(tmp_path / "unknown.glb")
    assert code == 0 and any(w["code"] == "GLB_UNKNOWN_CHUNK" for w in obj["warnings"])
    # buffer without uri in a .gltf
    doc = simple_doc()
    (tmp_path / "nouri.gltf").write_text(json.dumps(doc), encoding="utf-8")
    assert reason_of(tmp_path / "nouri.gltf") == "GLTF_BUFFER_NO_DATA"


# ------------------------------------------------------------------ accessor overruns
@pytest.mark.parametrize("acc,view,reason", [
    ({"bufferView": 0, "byteOffset": 4, "componentType": 5126, "count": 3, "type": "VEC3"}, None, "GLTF_ACCESSOR_OVERRUN"),
    ({"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
     {"buffer": 0, "byteLength": 36, "byteStride": 16}, "GLTF_ACCESSOR_OVERRUN"),
    ({"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
     {"buffer": 0, "byteLength": 36, "byteStride": 8}, "GLTF_STRIDE"),
    ({"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
     {"buffer": 0, "byteLength": 36, "byteStride": 2}, "GLTF_INTEGER_RANGE"),
    ({"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
     {"buffer": 0, "byteLength": 36, "byteStride": 14}, "GLTF_STRIDE"),
    ({"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3"},
     {"buffer": 0, "byteOffset": 20, "byteLength": 36}, "GLTF_VIEW_OVERRUN"),
    ({"bufferView": 0, "componentType": 5126, "count": -1, "type": "VEC3"}, None, "GLTF_INTEGER_RANGE"),
    ({"bufferView": 0, "componentType": 5126, "count": 3.5, "type": "VEC3"}, None, "GLTF_INVALID_INTEGER"),
    ({"bufferView": 0, "componentType": 5126, "count": True, "type": "VEC3"}, None, "GLTF_INVALID_INTEGER"),
    ({"bufferView": 0, "componentType": 5126, "count": 1e300, "type": "VEC3"}, None, "GLTF_INVALID_INTEGER"),
    ({"bufferView": 0, "componentType": 9999, "count": 3, "type": "VEC3"}, None, "GLTF_COMPONENT_TYPE"),
    ({"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC5"}, None, "GLTF_ACCESSOR_TYPE"),
    ({"bufferView": 7, "componentType": 5126, "count": 3, "type": "VEC3"}, None, "GLTF_INDEX_OUT_OF_RANGE"),
    ({"bufferView": 0, "componentType": 5126, "count": 3, "type": "VEC3", "min": ["a", 0, 0], "max": [1, 1, 1]},
     None, "GLTF_INVALID_NUMBER"),
])
def test_accessor_overruns(tmp_path: Path, acc: dict, view: dict | None, reason: str) -> None:
    p = write_glb(tmp_path, "acc.glb", simple_doc(acc, view))
    assert reason_of(p) == reason


def test_index_out_of_range_and_graph_errors(tmp_path: Path) -> None:
    g = Gltf()
    pos = np.zeros((3, 3), np.float32)
    pa = g.accessor(pos, "VEC3", 5126)
    ia = g.accessor(np.array([0, 1, 3], np.uint16), "SCALAR", 5123, minmax=False)
    g._list("meshes").append({"primitives": [{"attributes": {"POSITION": pa}, "indices": ia}]})
    g.scene([g.node(mesh=0)])
    p = tmp_path / "idx.glb"
    p.write_bytes(g.glb())
    assert reason_of(p) == "GLTF_INDEX_OUT_OF_RANGE"
    # node cycle / two parents / self child
    for nodes, scene, reason in (
        ([{"children": [1]}, {"children": [0]}], [0], "GLTF_SCENE_ROOT"),
        ([{"children": [2]}, {"children": [2]}, {}], [0, 1], "GLTF_NODE_PARENTS"),
        ([{"children": [0]}], [0], "GLTF_NODE_CYCLE"),
    ):
        doc = simple_doc(extra={"nodes": nodes, "scenes": [{"nodes": scene}]})
        assert reason_of(write_glb(tmp_path, "graph.glb", doc)) == reason
    # attribute count mismatch
    g = Gltf()
    pa = g.accessor(np.zeros((3, 3), np.float32), "VEC3", 5126)
    ua = g.accessor(np.zeros((4, 2), np.float32), "VEC2", 5126)
    g._list("meshes").append({"primitives": [{"attributes": {"POSITION": pa, "TEXCOORD_0": ua}}]})
    g.scene([g.node(mesh=0)])
    p = tmp_path / "count.glb"
    p.write_bytes(g.glb())
    assert reason_of(p) == "GLTF_ATTRIBUTE_COUNT"


# ------------------------------------------------------------------ sparse accessors
def _sparse_uv_glb(tmp: Path, idx: list[int], vals: list[list[float]], count_override: int | None = None,
                   base_view: bool = True, name: str = "sparse.glb") -> Path:
    g = Gltf()
    pos = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0]], np.float32)
    pa = g.accessor(pos, "VEC3", 5126)
    uv = np.array([[0, 0], [1, 0], [0, 1], [1, 1]], np.float32)
    acc: dict[str, Any] = {"componentType": 5126, "count": 4, "type": "VEC2"}
    if base_view:
        acc["bufferView"] = g.view(uv.tobytes())
    iv = g.view(np.array(idx, np.uint16).tobytes())
    vv = g.view(np.array(vals, np.float32).tobytes())
    acc["sparse"] = {"count": count_override or len(idx), "indices": {"bufferView": iv, "componentType": 5123},
                     "values": {"bufferView": vv}}
    g._list("accessors").append(acc)
    ua = len(g.doc["accessors"]) - 1
    ia = g.accessor(np.array([0, 1, 2, 1, 3, 2], np.uint16), "SCALAR", 5123, minmax=False)
    g._list("meshes").append({"primitives": [{"attributes": {"POSITION": pa, "TEXCOORD_0": ua}, "indices": ia}]})
    g.scene([g.node(mesh=0)])
    p = tmp / name
    p.write_bytes(g.glb())
    return p


def test_sparse_accessors(tmp_path: Path) -> None:
    p = _sparse_uv_glb(tmp_path, [1, 3], [[2.0, 0.5], [0.25, -0.5]])
    code, obj = check_json(p)
    assert code == 0
    r = rule_result(obj, "RBX-UV-RANGE")
    assert r["result"] == "warn"
    assert r["measured"] == {"min": -0.5, "max": 2.0}
    # zeros + sparse (no base bufferView)
    p = _sparse_uv_glb(tmp_path, [2], [[0.5, 0.75]], base_view=False, name="zeros.glb")
    code, obj = check_json(p)
    prim = obj["result"]["files"][0]["facts"]["meshes"][0]["primitives"][0]
    assert prim["uv0_range"] == {"min": [0.0, 0.0], "max": [0.5, 0.75], "from": "computed"}
    # invalid sparse data
    assert reason_of(_sparse_uv_glb(tmp_path, [3, 1], [[0, 0], [0, 0]], name="order.glb")) == "GLTF_SPARSE"
    assert reason_of(_sparse_uv_glb(tmp_path, [4], [[0, 0]], name="range.glb")) == "GLTF_SPARSE"
    assert reason_of(_sparse_uv_glb(tmp_path, [1], [[0, 0]], count_override=9, name="count.glb")) == "GLTF_SPARSE_COUNT"
    assert reason_of(_sparse_uv_glb(tmp_path, [0, 1, 2], [[0, 0]], name="overrun.glb")) == "GLTF_ACCESSOR_OVERRUN"


def test_interleaved_and_normalized_reads(tmp_path: Path) -> None:
    g = Gltf()
    n = 5
    pos = np.arange(n * 3, dtype=np.float32).reshape(n, 3)
    uv = np.linspace(0, 1, n * 2, dtype=np.float32).reshape(n, 2)
    inter = np.concatenate([pos, uv], axis=1).astype(np.float32)  # stride 20
    vi = g.view(inter.tobytes(), stride=20)
    g._list("accessors").append({"bufferView": vi, "componentType": 5126, "count": n, "type": "VEC3"})
    g._list("accessors").append({"bufferView": vi, "byteOffset": 12, "componentType": 5126, "count": n, "type": "VEC2"})
    uvn = g.view(np.array([[0, 65535]] * n, np.uint16).tobytes())
    g._list("accessors").append({"bufferView": uvn, "componentType": 5123, "normalized": True, "count": n, "type": "VEC2"})
    g._list("meshes").append({"primitives": [{"attributes": {"POSITION": 0, "TEXCOORD_0": 1}},
                                             {"attributes": {"POSITION": 0, "TEXCOORD_0": 2}}]})
    g.scene([g.node(mesh=0)])
    p = tmp_path / "inter.glb"
    p.write_bytes(g.glb())
    f = inspect_file(str(p))["facts"]
    p0, p1 = f["meshes"][0]["primitives"]
    assert np.allclose(p0["uv0_range"]["min"], uv.min(0)) and np.allclose(p0["uv0_range"]["max"], uv.max(0))
    assert p1["uv0_range"]["min"] == [0.0, 1.0] and p1["uv0_range"]["max"] == [0.0, 1.0]
    assert np.allclose(f["scene"]["bounds"]["max"], pos.max(0))
    assert f["meshes"][0]["uv_sets_max"] == 1


# ------------------------------------------------------------------ data: URIs
def test_data_uris(tmp_path: Path) -> None:
    g = Gltf()
    mat = g.texture_material(0)
    mi, tris, _ = g.grid_mesh(4, material=mat)
    g.scene([g.node(mesh=mi)])
    g.finish_buffers(uri="data:application/octet-stream;base64," + base64.b64encode(bytes(g.bin)).decode())
    g.doc["images"] = [{"uri": "data:image/png;base64," + base64.b64encode(png_bytes(12, 34, 6)).decode()}]
    p = tmp_path / "datauri.gltf"
    p.write_text(json.dumps(g.doc), encoding="utf-8")
    code, obj = check_json(p)
    assert code == 0, obj
    f = obj["result"]["files"][0]["facts"]
    assert f["buffers"][0]["origin"] == "data-uri" and f["totals"]["triangles"] == tris
    assert (f["images"][0]["origin"], f["images"][0]["width"], f["images"][0]["height"]) == ("data-uri", 12, 34)
    # invalid base64
    bad = json.loads(json.dumps(g.doc))
    bad["buffers"][0]["uri"] = "data:application/octet-stream;base64,@@@not base64@@@"
    q = tmp_path / "bad64.gltf"
    q.write_text(json.dumps(bad), encoding="utf-8")
    assert reason_of(q) == "DATA_URI_INVALID"
    # shorter than byteLength
    short = json.loads(json.dumps(g.doc))
    short["buffers"][0]["uri"] = "data:application/octet-stream;base64," + base64.b64encode(bytes(g.bin)[:8]).decode()
    q = tmp_path / "short.gltf"
    q.write_text(json.dumps(short), encoding="utf-8")
    assert reason_of(q) == "GLTF_BUFFER_SHORT"


# ------------------------------------------------------------------ unsafe uris
@pytest.mark.parametrize("uri", [
    "/etc/passwd", "C:/Windows/win.ini", "C:%5Cx.bin", "c:x.bin", "\\\\server\\share\\x.bin", "//server/share/x.bin",
    "%5C%5Cserver%5Cshare%5Cx.bin", "file:///C:/x.bin", "http://example.invalid/x.bin", "sub/%00x.bin",
    "x.bin:stream", "%2e%2e/%2e%2e/x.bin", "%252e%252e/x.bin_missing_is_fine_but_not_traversal",
])
def test_unsafe_uris(tmp_path: Path, uri: str) -> None:
    g = Gltf()
    mi, _, _ = g.grid_mesh(2)
    g.scene([g.node(mesh=mi)])
    g.finish_buffers(uri=uri)
    p = tmp_path / "u.gltf"
    p.write_text(json.dumps(g.doc), encoding="utf-8")
    reason = reason_of(p)
    if uri.startswith("%252e"):
        # double-encoded: decodes once to a literal '%2e%2e' folder name, not '..': refused only as missing
        assert reason == "REFERENCE_MISSING"
    else:
        assert reason == "REFERENCE_UNSAFE"


def test_unsafe_image_uri_and_missing_image(tmp_path: Path) -> None:
    g = Gltf()
    mat = g.texture_material(0)
    mi, _, _ = g.grid_mesh(2, material=mat)
    g.scene([g.node(mesh=mi)])
    g.doc["images"] = [{"uri": "../secret.png"}]
    (tmp_path / "secret.png").write_bytes(png_bytes(4, 4))
    d = tmp_path / "asset"
    d.mkdir()
    p = d / "img.glb"
    p.write_bytes(g.glb())
    assert reason_of(p) == "REFERENCE_UNSAFE"
    g.doc["images"] = [{"uri": "missing.png"}]
    p.write_bytes(g.glb())
    code, obj = check_json(p)
    assert code == 0
    assert rule_result(obj, "RBX-TEX-MAX-DIM")["result"] == "not_inspected"
    assert any(w["code"] == "IMAGE_MISSING" for w in obj["warnings"])
    # corrupt embedded image: format rule warns, size rule not inspected
    g.doc.pop("images")
    g.image_embedded(b"this is not an image at all", "image/png")
    p.write_bytes(g.glb())
    code, obj = check_json(p)
    assert code == 0
    assert rule_result(obj, "RBX-EMBEDDED-IMAGE-FORMAT")["result"] == "warn"
    assert rule_result(obj, "RBX-TEX-MAX-DIM")["result"] == "not_inspected"


# ------------------------------------------------------------------ PNG edge cases
def test_png_16bit_interlaced_and_invalid(tmp_path: Path) -> None:
    for name, data, exp in (
        ("rgb16.png", png_bytes(7, 3, 2, 16), {"bit_depth": 16, "color": "rgb", "interlaced": False}),
        ("rgba16.png", png_bytes(7, 3, 6, 16), {"bit_depth": 16, "has_alpha": True}),
        ("inter.png", png_bytes(33, 17, 6, interlace=1), {"interlaced": True, "width": 33, "height": 17}),
        ("pal_trns.png", png_bytes(2, 2, 3, trns=True), {"has_alpha": True, "alpha_source": "tRNS"}),
    ):
        p = tmp_path / name
        p.write_bytes(data)
        im = inspect_file(str(p))["facts"]["image"]
        for k, v in exp.items():
            assert im[k] == v, (name, k)

    def chunk(t: bytes, d: bytes, crc: int | None = None) -> bytes:
        c = zlib.crc32(t + d) & 0xFFFFFFFF if crc is None else crc
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", c)
    sig = b"\x89PNG\r\n\x1a\n"
    idat = chunk(b"IDAT", zlib.compress(b"\x00")) + chunk(b"IEND", b"")
    for name, data, reason in (
        ("depth.png", sig + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 16, 3, 0, 0, 0)) + idat, "PNG_COLOR"),
        ("zero.png", sig + chunk(b"IHDR", struct.pack(">IIBBBBB", 0, 4, 8, 2, 0, 0, 0)) + idat, "PNG_DIMENSIONS"),
        ("crc.png", sig + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0), crc=1) + idat, "PNG_CRC"),
        ("noiend.png", sig + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0)) + chunk(b"IDAT", b"x"), "PNG_TRUNCATED"),
        ("noidat.png", sig + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0)) + chunk(b"IEND", b""), "PNG_NO_IDAT"),
        ("inter2.png", sig + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 2)) + idat, "PNG_METHOD"),
        ("first.png", sig + chunk(b"tEXt", b"a\x00b") + idat, "PNG_NO_IHDR"),
    ):
        p = tmp_path / name
        p.write_bytes(data)
        assert reason_of(p) == reason, name


# ------------------------------------------------------------------ JPEG edge cases
def test_jpeg_exif_only_and_thumbnail(tmp_path: Path) -> None:
    p = tmp_path / "exif_only.jpg"
    p.write_bytes(jpeg_bytes(0, 0, exif=True, exif_thumb_size=(160, 120), sof=False))
    assert reason_of(p) == "JPEG_NO_SOF"
    p = tmp_path / "exif_thumb.jpg"
    p.write_bytes(jpeg_bytes(4000, 3000, exif=True, exif_thumb_size=(160, 120)))
    im = inspect_file(str(p))["facts"]["image"]
    assert (im["width"], im["height"], im["exif"]) == (4000, 3000, True)
    # lone SOI, garbage between segments, SOF length mismatch
    for name, data, reason in (
        ("soi.jpg", b"\xff\xd8", "JPEG_TRUNCATED"),  # .jpg -> JPEG parser (review fix 1): ends after SOI
        ("soi_only.jpg", b"\xff\xd8\xff", "JPEG_TRUNCATED"),
        ("garbage.jpg", b"\xff\xd8\xff\xe0\x00\x04ab" + b"zz", "JPEG_MARKER"),
        ("soflen.jpg", b"\xff\xd8\xff\xc0\x00\x0b\x08\x00\x10\x00\x10\x03\x01\x11\x00\xff\xd9", "JPEG_SOF"),
    ):
        q = tmp_path / name
        q.write_bytes(data)
        assert reason_of(q) == reason, name


# ------------------------------------------------------------------ OBJ edge cases
def test_obj_negative_indices_and_errors(tmp_path: Path) -> None:
    p = tmp_path / "neg.obj"
    p.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf -3 -2 -1\nv 1 1 0\nf -4 -3 -2 -1\n"
                 "f 1 2 \\\n 3\n", encoding="utf-8")
    f = inspect_file(str(p))["facts"]
    assert (f["totals"]["triangles"], f["totals"]["faces"]) == (1 + 2 + 1, 3)
    for name, text, reason in (
        ("negfar.obj", "v 0 0 0\nv 1 0 0\nf -1 -2 -3\n", "OBJ_INDEX_OUT_OF_RANGE"),
        ("zero.obj", "v 0 0 0\nv 1 0 0\nv 0 1 0\nf 0 1 2\n", "OBJ_INDEX_INVALID"),
        ("fwd.obj", "v 0 0 0\nv 1 0 0\nf 1 2 3\nv 0 1 0\n", "OBJ_INDEX_OUT_OF_RANGE"),
        ("vt.obj", "v 0 0 0\nv 1 0 0\nv 0 1 0\nvt 0 0\nf 1/-2 2/1 3/1\n", "OBJ_INDEX_OUT_OF_RANGE"),
        ("nan.obj", "v nan 0 0\n", "OBJ_VERTEX"),
        ("empty.obj", "# nothing\n", "OBJ_EMPTY"),
        ("txt.obj", "f x y z\n", "OBJ_INDEX_INVALID"),
    ):
        q = tmp_path / name
        q.write_text(text, encoding="utf-8")
        assert reason_of(q) == reason, name
    d = tmp_path / "in"
    d.mkdir()
    (tmp_path / "evil.mtl").write_text("newmtl x\n", encoding="utf-8")
    q = d / "m.obj"
    q.write_text("mtllib ../evil.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="utf-8")
    assert reason_of(q) == "REFERENCE_UNSAFE"
    q.write_text("mtllib missing.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="utf-8")
    code, obj = check_json(q)
    assert code == 0 and any(w["code"] == "OBJ_MTL_MISSING" for w in obj["warnings"])
    # a .mtl that points its texture outside the folder
    (d / "t.mtl").write_text("newmtl a\nmap_Kd ../secret.png\n", encoding="utf-8")
    (tmp_path / "secret.png").write_bytes(png_bytes(2, 2))
    q.write_text("mtllib t.mtl\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="utf-8")
    assert reason_of(q) == "REFERENCE_UNSAFE"


def test_obj_large_triangle_count_per_object(tmp_path: Path, rules: dict) -> None:
    from conftest import threshold
    lim = threshold(rules, "RBX-TRI-PER-MESH")
    n = lim // 2 + 1  # quads -> 2 triangles each: just over the limit in one object, under in the other
    lines = ["v 0 0 0", "v 1 0 0", "v 1 1 0", "v 0 1 0", "o big"] + ["f 1 2 3 4"] * n + ["o small", "f 1 2 3"]
    p = tmp_path / "big.obj"
    p.write_text("\n".join(lines), encoding="utf-8")
    code, obj = check_json(p)
    r = rule_result(obj, "RBX-TRI-PER-MESH")
    assert code == 3 and r["result"] == "fail" and r["measured"] == 2 * n
    assert r["subjects"] == [{"mesh": 0, "name": "big", "triangles": 2 * n}]


# ------------------------------------------------------------------ rule outcomes
def test_rule_warnings(tmp_path: Path) -> None:
    g = Gltf()
    m0 = g.texture_material(g.image_embedded(png_bytes(100, 64), "image/png"))
    m1 = g.texture_material(g.image_embedded(png_bytes(8, 8), "image/png"))
    mi, _, _ = g.grid_mesh(4, uv_sets=2, material=m0, scale=0.001)
    g.doc["meshes"][mi]["primitives"].append(dict(g.doc["meshes"][mi]["primitives"][0], material=m1))
    g.doc["extensionsUsed"] = ["KHR_draco_mesh_compression", "KHR_materials_unlit"]
    g.doc["extensionsRequired"] = ["KHR_draco_mesh_compression"]
    pa = g.doc["meshes"][mi]["primitives"][0]["attributes"]["POSITION"]
    g._list("animations").extend([{"channels": [], "samplers": []}, {"channels": [], "samplers": []}])
    g.scene([g.node(mesh=mi)])
    p = tmp_path / "warn.glb"
    p.write_bytes(g.glb())
    code, obj = check_json(p)
    assert code == 0, obj
    expect = {"RBX-UV-SETS": "warn", "RBX-ONE-MATERIAL-PER-MESH": "warn", "RBX-EXTENSIONS-REQUIRED": "warn",
              "RBX-ONE-ANIMATION": "warn", "RBX-SCALE-RANGE": "warn", "RBX-NPOT-TEXTURE": "warn",
              "RBX-TRI-PER-MESH": "pass", "RBX-FORMAT-MESH": "pass", "RBX-SKIN-JOINTS": "not_applicable",
              "RBX-IMAGE-UPLOAD-DIM": "not_applicable"}
    for rid, want in expect.items():
        assert rule_result(obj, rid)["result"] == want, rid
    assert rule_result(obj, "RBX-EXTENSIONS-REQUIRED")["subjects"] == [{"extension": "KHR_draco_mesh_compression"}]
    assert pa is not None


def test_custom_and_invalid_rules(tmp_path: Path, rules: dict) -> None:
    g = Gltf()
    mi, _, _ = g.grid_mesh(10)
    g.scene([g.node(mesh=mi)])
    p = tmp_path / "m.glb"
    p.write_bytes(g.glb())
    custom = json.loads(json.dumps(rules))
    next(r for r in custom["rules"] if r["id"] == "RBX-TRI-PER-MESH")["threshold"] = 9
    rp = tmp_path / "rules.json"
    rp.write_text(json.dumps(custom), encoding="utf-8")
    code, obj = check_json(p, extra=("--rules", str(rp)))
    assert code == 3 and rule_result(obj, "RBX-TRI-PER-MESH")["result"] == "fail"
    assert obj["params"]["rules"] == str(rp)
    for mutate in (lambda r: r.update(check="no_such_check"), lambda r: r.update(severity="fatal"),
                   lambda r: r.update(threshold="many"), lambda r: r.update(applies_to=["stl"]),
                   lambda r: r.pop("source")):
        bad = json.loads(json.dumps(rules))
        mutate(bad["rules"][0])
        rp.write_text(json.dumps(bad), encoding="utf-8")
        code, obj = check_json(p, extra=("--rules", str(rp)))
        assert code == 2 and obj["code"] == "ARGUMENT_INVALID" and obj["details"]["problems"]
    rp.write_text("{not json", encoding="utf-8")
    code, obj = check_json(p, extra=("--rules", str(rp)))
    assert code == 2 and obj["code"] == "ARGUMENT_INVALID"


# ------------------------------------------------------------------ CLI contract
def test_cli_contract(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    good = tmp_path / "a.png"
    good.write_bytes(png_bytes(4, 4))
    bad = tmp_path / "b.png"
    bad.write_bytes(png_bytes(4, 4)[:20])
    code, obj = check_json(good, bad)
    assert code == 2 and obj["schema"] == "tig.error/v0"
    assert [f["path"] for f in obj["details"]["files"]] == [str(bad)]
    assert obj["details"]["partial_result"]["files"][0]["input"]["path"] == str(good)
    # sha256 and --no-hash
    code, obj = check_json(good)
    assert obj["input"]["files"][0]["sha256"] == hashlib.sha256(good.read_bytes()).hexdigest()
    assert obj["schema"] == "tig.asset-result/v0" and obj["tool"] == "tig-asset" and obj["status"] == "ok"
    code, obj = check_json(good, extra=("--no-hash",))
    assert obj["input"]["files"][0]["sha256"] is None
    # missing, directory, unsupported, extension mismatch
    for target, err in ((tmp_path / "nope.glb", "INPUT_NOT_FOUND"), (tmp_path, "INPUT_NOT_A_FILE")):
        code, obj = check_json(target)
        assert code == 2 and obj["code"] == err
    txt = tmp_path / "x.txt"
    txt.write_text("hello", encoding="utf-8")
    code, obj = check_json(txt)
    assert code == 2 and obj["code"] == "INPUT_UNSUPPORTED"
    empty = tmp_path / "e.glb"
    empty.write_bytes(b"")
    assert reason_of(empty) == "EMPTY_FILE"
    mis = tmp_path / "really_png.jpg"
    mis.write_bytes(png_bytes(4, 4))
    code, obj = check_json(mis)
    # review fix 1 (Lead decision): the extension's parser is used; it fails, so exit 2, naming both
    assert code == 2 and obj["details"]["files"][0]["reason"] == "JPEG_SOI"
    assert obj["details"]["files"][0]["details"]["content_signature"] == "png"
    # argument errors: one JSON object on stdout, usage on stderr
    code, out, err = run_cli("check", "--json", "--bogus")
    assert code == 2 and json.loads(out)["code"] == "ARGUMENT_INVALID" and "usage" in err
    code, out, err = run_cli("--json")
    assert code == 2 and json.loads(out)["code"] == "ARGUMENT_INVALID"
    code, out, err = run_cli("check", "--help")
    assert code == 0 and "--rules" in out
    # internal error: exit 1, traceback and an error object
    import asset_readiness.rules as rules_mod
    monkeypatch.setattr(rules_mod, "evaluate", lambda *a: 1 / 0)
    code, out, err = run_cli("check", str(good), "--json")
    assert code == 1 and json.loads(out)["code"] == "INTERNAL" and "Traceback" in err


def test_help_in_fresh_process() -> None:
    cp = run_subprocess("--help")
    assert cp.returncode == 0 and b"check" in cp.stdout
    cp = run_subprocess("rules")
    assert cp.returncode == 0 and b"RBX-TRI-PER-MESH" in cp.stdout


def test_library_raises_asset_error(tmp_path: Path) -> None:
    p = tmp_path / "t.glb"
    p.write_bytes(b"glTF\x02\x00\x00\x00")
    with pytest.raises(AssetError) as ei:
        inspect_file(str(p))
    assert ei.value.reason == "GLB_TRUNCATED"


def test_skin_validation(tmp_path: Path) -> None:
    g = Gltf()
    g.scene([skinned(g, 3), 0])
    g.doc["skins"][0]["joints"] = [0, 0, 1]
    p = tmp_path / "dup.glb"
    p.write_bytes(g.glb())
    assert reason_of(p) == "GLTF_SKIN_JOINTS"
    g.doc["skins"][0]["joints"] = [0, 1, 2, 3]  # more joints than inverse bind matrices
    p.write_bytes(g.glb())
    assert reason_of(p) == "GLTF_SKIN_IBM"


def test_output_matches_schema_required_keys(tmp_path: Path) -> None:
    from conftest import SRC
    schema = json.loads((SRC / "asset_readiness" / "asset-result.v0.schema.json").read_text(encoding="utf-8"))
    g = Gltf()
    mi, _, _ = g.grid_mesh(3)
    g.scene([g.node(mesh=mi)])
    p = tmp_path / "s.glb"
    p.write_bytes(g.glb())
    code, obj = check_json(p)
    assert set(schema["required"]) <= set(obj)
    assert obj["schema"] == schema["properties"]["schema"]["const"]
    f = obj["result"]["files"][0]
    assert set(schema["$defs"]["file"]["required"]) <= set(f)
    for r in f["rules"]:
        assert set(schema["$defs"]["rule_result"]["required"]) <= set(r)
        assert r["result"] in schema["$defs"]["rule_result"]["properties"]["result"]["enum"]
    # the output is strict JSON (no NaN/Infinity), exactly one object
    code, out, _ = run_cli("check", str(p), "--json")
    assert out.count("\n{") == 0 and json.loads(out)
