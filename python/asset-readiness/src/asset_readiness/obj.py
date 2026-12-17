"""Wavefront OBJ inspection (streamed line by line; memory does not grow with file size).

Counts vertices, faces and triangles after fan triangulation of polygons (an n-gon gives n-2
triangles), validates every face index (1-based, negative = relative to the vertices read so
far, 0 is invalid), tracks bounds, objects, groups, materials, and the textures named in the
referenced .mtl files (resolved inside the OBJ's folder only).
"""
from __future__ import annotations

import math
import mmap
import os
from typing import Any, BinaryIO, Iterator

from .errors import AssetError
from .images import parse_image
from .safepath import MissingReference, resolve_inside

MAX_LINE = 1 << 20


def _lines(fh: BinaryIO, where: str) -> Iterator[tuple[int, str]]:
    """Logical lines (backslash continuation joined), decoded as UTF-8 with replacement."""
    lineno = 0
    pending = ""
    while True:
        raw = fh.readline(MAX_LINE + 1)
        if not raw:
            break
        lineno += 1
        if len(raw) > MAX_LINE and not raw.endswith(b"\n"):
            raise AssetError("OBJ_LINE_TOO_LONG", f"{where}: line {lineno} is longer than {MAX_LINE} bytes")
        text = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        if text.endswith("\\"):
            pending += text[:-1] + " "
            if len(pending) > MAX_LINE:
                raise AssetError("OBJ_LINE_TOO_LONG", f"{where}: continued line {lineno} too long")
            continue
        yield lineno, pending + text
        pending = ""
    if pending:
        yield lineno, pending


def _split_statement(s: str) -> tuple[str, str]:
    """Keyword and the rest, split on any whitespace (spaces, tabs, mixed): review fix 2."""
    toks = s.split(None, 1)
    return toks[0], (toks[1].strip() if len(toks) > 1 else "")


MAX_NAME = 256


def _name(v: str) -> str:
    return v[:MAX_NAME]


def _resolve_index(tok: str, count: int, kind: str, lineno: int) -> None:
    try:
        i = int(tok)
    except ValueError as exc:
        raise AssetError("OBJ_INDEX_INVALID", f"line {lineno}: {kind} index {tok!r} is not an integer") from exc
    if i == 0:
        raise AssetError("OBJ_INDEX_INVALID", f"line {lineno}: {kind} index 0 is invalid (OBJ indices are 1-based)")
    j = i if i > 0 else count + i + 1
    if not 1 <= j <= count:
        raise AssetError("OBJ_INDEX_OUT_OF_RANGE",
                         f"line {lineno}: {kind} index {i} refers to element {j}, only {count} defined so far")


def inspect_obj(path: str, size: int) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    warnings: list[dict[str, Any]] = []
    base_dir = os.path.dirname(os.path.abspath(path))
    nv = nvt = nvn = 0
    faces = tris = degenerate = lines_el = points = 0
    poly_hist: dict[str, int] = {}
    lo = [math.inf] * 3
    hi = [-math.inf] * 3
    objects: list[dict[str, Any]] = []
    cur = {"name": None, "faces": 0, "triangles": 0}
    groups: set[str] = set()
    mtllibs: list[str] = []
    usemtl: list[str] = []
    unknown: dict[str, int] = {}
    with open(path, "rb") as fh:
        for lineno, line in _lines(fh, "obj"):
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            key, rest = _split_statement(s)
            if key == "v":
                parts = rest.split()
                if len(parts) < 3:
                    raise AssetError("OBJ_VERTEX", f"line {lineno}: vertex needs 3 coordinates")
                try:
                    xyz = [float(parts[0]), float(parts[1]), float(parts[2])]
                except ValueError as exc:
                    raise AssetError("OBJ_VERTEX", f"line {lineno}: vertex coordinate is not a number") from exc
                if not all(math.isfinite(c) for c in xyz):
                    raise AssetError("OBJ_VERTEX", f"line {lineno}: non-finite vertex coordinate")
                nv += 1
                for k in range(3):
                    if xyz[k] < lo[k]:
                        lo[k] = xyz[k]
                    if xyz[k] > hi[k]:
                        hi[k] = xyz[k]
            elif key == "vt":
                nvt += 1
            elif key == "vn":
                nvn += 1
            elif key == "f":
                refs = rest.split()
                for r in refs:
                    sub = r.split("/")
                    if len(sub) > 3 or sub[0] == "":
                        raise AssetError("OBJ_FACE", f"line {lineno}: bad face vertex {r!r}")
                    _resolve_index(sub[0], nv, "vertex", lineno)
                    if len(sub) > 1 and sub[1] != "":
                        _resolve_index(sub[1], nvt, "texture coordinate", lineno)
                    if len(sub) > 2 and sub[2] != "":
                        _resolve_index(sub[2], nvn, "normal", lineno)
                n = len(refs)
                faces += 1
                cur["faces"] += 1
                if n < 3:
                    degenerate += 1
                    continue
                t = n - 2
                tris += t
                cur["triangles"] += t
                label = {3: "triangles", 4: "quads"}.get(n, "ngons")
                poly_hist[label] = poly_hist.get(label, 0) + 1
            elif key == "o":
                if cur["faces"] or cur["name"] is not None:
                    objects.append(cur)
                cur = {"name": _name(rest) or None, "faces": 0, "triangles": 0}
            elif key == "g":
                for gname in rest.split():
                    groups.add(gname)
            elif key == "mtllib":
                if rest:
                    mtllibs.append(rest)  # one name with spaces, or several names: resolved in _mtls
            elif key == "usemtl":
                name = _name(rest)
                if name and name not in usemtl:
                    usemtl.append(name)
            elif key == "l":
                lines_el += 1
            elif key == "p":
                points += 1
            elif key in ("s", "vp", "cstype", "deg", "curv", "surf", "mg", "usemap", "maplib"):
                pass
            else:
                unknown[key[:32]] = unknown.get(key[:32], 0) + 1
    if cur["faces"] or cur["name"] is not None or not objects:
        objects.append(cur)
    if nv == 0:
        raise AssetError("OBJ_EMPTY", "OBJ file defines no vertices")
    if degenerate:
        warnings.append({"code": "OBJ_DEGENERATE_FACES", "message": f"{degenerate} faces have fewer than 3 vertices",
                         "count": degenerate})
    if unknown:
        warnings.append({"code": "OBJ_UNKNOWN_STATEMENTS", "message": "unrecognised statements ignored",
                         "statements": dict(list(unknown.items())[:50])})
    mtl_facts, images = _mtls(base_dir, mtllibs, warnings)
    ext = [hi[k] - lo[k] for k in range(3)]
    facts: dict[str, Any] = {
        "format": "obj",
        "totals": {"vertices": nv, "texcoords": nvt, "normals": nvn, "faces": faces, "triangles": tris,
                   "polygons": poly_hist, "lines": lines_el, "points": points, "objects": len(objects),
                   "groups": len(groups), "materials": len(usemtl), "images": len(images)},
        "meshes": [{"index": i, "name": o["name"], "triangles": o["triangles"], "faces": o["faces"]}
                   for i, o in enumerate(objects)],
        "uv_sets": 1 if nvt else 0,
        "materials_used": usemtl,
        "mtllibs": mtl_facts,
        "images": images,
        "scene": {"bounds": {"min": lo, "max": hi, "extent": ext, "max_extent": max(ext)},
                  "units": "OBJ has no unit; values as written"},
    }
    return facts, warnings


def _mtls(base_dir: str, names: list[str], warnings: list[dict[str, Any]]) -> tuple[list, list]:
    out = []
    images: list[dict[str, Any]] = []
    expanded: list[str] = []
    for raw in names:
        # the whole statement as one file name (names with spaces), else whitespace-separated names
        try:
            resolve_inside(base_dir, raw, percent=False)
            expanded.append(raw)
        except MissingReference:
            parts = raw.split()
            expanded.extend(parts if len(parts) > 1 else [raw])
    for name in expanded:
        fact: dict[str, Any] = {"name": _name(name), "found": False, "materials": 0, "maps": []}
        try:
            real = resolve_inside(base_dir, name, percent=False)
        except MissingReference as exc:
            warnings.append({"code": "OBJ_MTL_MISSING", "message": exc.message})
            out.append(fact)
            continue
        fact["found"] = True
        mtl_dir = os.path.dirname(real)
        with open(real, "rb") as fh:
            for lineno, line in _lines(fh, name):
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                key, rest = _split_statement(s)
                low = key.lower()
                if low == "newmtl":
                    fact["materials"] += 1
                elif low.startswith("map_") or low in ("bump", "disp", "decal", "norm"):
                    tex = _map_file_name(rest)
                    if not tex:
                        continue
                    fact["maps"].append({"slot": _name(key), "file": _name(tex)})
                    images.append(_image_fact(mtl_dir, base_dir, tex, len(images), warnings))
        out.append(fact)
    return out, images


_MAP_OPTS = {"-blendu": (1, 1), "-blendv": (1, 1), "-bm": (1, 1), "-boost": (1, 1), "-cc": (1, 1),
             "-clamp": (1, 1), "-imfchan": (1, 1), "-mm": (2, 2), "-o": (1, 3), "-s": (1, 3), "-t": (1, 3),
             "-texres": (1, 1), "-type": (1, 1)}


def _is_num(t: str) -> bool:
    try:
        float(t)
        return True
    except ValueError:
        return False


def _map_file_name(rest: str) -> str:
    """Strip MTL map options (-s 1 1 1, -o ..., -bm 0.5, ...); the rest is the file name (may hold spaces)."""
    toks = rest.split()
    i = 0
    while i < len(toks) and toks[i].lower() in _MAP_OPTS:
        lo, hi = _MAP_OPTS[toks[i].lower()]
        i += 1
        taken = 0
        while taken < hi and i < len(toks) - 1 and (taken < lo or _is_num(toks[i])):
            i += 1
            taken += 1
    return " ".join(toks[i:])


def _image_fact(mtl_dir: str, base_dir: str, ref: str, index: int, warnings: list) -> dict[str, Any]:
    fact: dict[str, Any] = {"index": index, "uri": _name(ref), "origin": "file"}
    # the reference is relative to the .mtl; it must still lie inside the OBJ's folder
    rel_dir = os.path.relpath(mtl_dir, os.path.realpath(base_dir))
    joined = ref if rel_dir == "." else rel_dir.replace(os.sep, "/") + "/" + ref
    try:
        real = resolve_inside(base_dir, joined, percent=False)
    except MissingReference as exc:
        fact["error"] = exc.reason
        warnings.append({"code": "IMAGE_MISSING", "message": exc.message})
        return fact
    n = os.path.getsize(real)
    if n == 0:
        fact["error"] = "IMAGE_EMPTY"
        return fact
    with open(real, "rb") as fh, mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        try:
            fact.update(parse_image(mm, ref))
        except AssetError as exc:
            fact["error"] = exc.reason
            warnings.append({"code": "IMAGE_UNREADABLE", "message": exc.message})
    return fact
