"""glTF 2.0 / GLB inspection (Khronos glTF 2.0 specification).

The JSON chunk, buffers, buffer views and accessors are parsed and bounds-checked here, by this
code, before any data is read. Every length is checked against the real size of the data that
backs it, so a huge declared count is refused without allocating anything. Data is read only
where a fact needs it (index range, weights beyond the first four, bounds or UV range when an
accessor has no min/max), in fixed-size chunks from a memory map.
"""
from __future__ import annotations

import json
import math
import mmap
import os
import struct
from typing import Any, Iterator

import numpy as np

from .errors import AssetError
from .images import parse_image
from .safepath import MissingReference, parse_data_uri, resolve_inside

GLB_MAGIC = b"glTF"
CHUNK_JSON = 0x4E4F534A
CHUNK_BIN = 0x004E4942

COMPONENT = {5120: ("i1", 1), 5121: ("u1", 1), 5122: ("<i2", 2), 5123: ("<u2", 2),
             5125: ("<u4", 4), 5126: ("<f4", 4)}
NCOMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}
MODES = {0: "POINTS", 1: "LINES", 2: "LINE_LOOP", 3: "LINE_STRIP", 4: "TRIANGLES",
         5: "TRIANGLE_STRIP", 6: "TRIANGLE_FAN"}
READ_CHUNK = 1 << 18  # elements per read: bounded memory regardless of accessor size
MAX_REPORT = 200
MAX_STR = 256
MAX_LIST = 256


def _bad(reason: str, msg: str, code: str = "INPUT_UNREADABLE", **details: Any) -> AssetError:
    return AssetError(reason, msg, code=code, details=details or None)


def _int(v: Any, what: str, lo: int = 0, hi: int | None = None) -> int:
    if isinstance(v, bool) or not isinstance(v, int):
        raise _bad("GLTF_INVALID_INTEGER", f"{what} must be an integer, got {v!r:.60}")
    if v < lo or (hi is not None and v > hi):
        raise _bad("GLTF_INTEGER_RANGE", f"{what} = {v} out of range")
    return v


def _nums(v: Any, n: int, what: str) -> list[float]:
    if not isinstance(v, list) or len(v) != n:
        raise _bad("GLTF_INVALID_ARRAY", f"{what} must be an array of {n} numbers")
    out = []
    for x in v:
        if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
            raise _bad("GLTF_INVALID_NUMBER", f"{what} holds a non-finite or non-number value")
        out.append(float(x))
    return out


def _list(doc: dict, key: str) -> list:
    v = doc.get(key, [])
    if not isinstance(v, list):
        raise _bad("GLTF_INVALID_TYPE", f"'{key}' must be an array")
    for i, item in enumerate(v):
        if not isinstance(item, dict):
            raise _bad("GLTF_INVALID_TYPE", f"{key}[{i}] must be an object")
    return v


def _index(v: Any, size: int, what: str) -> int:
    i = _int(v, what)
    if i >= size:
        raise _bad("GLTF_INDEX_OUT_OF_RANGE", f"{what} = {i} but only {size} exist")
    return i


def _elem_size(ctype: int, typ: str) -> int:
    csize = COMPONENT[ctype][1]
    n = NCOMP[typ]
    if typ.startswith("MAT"):
        cols = {"MAT2": 2, "MAT3": 3, "MAT4": 4}[typ]
        col = csize * cols
        col = (col + 3) // 4 * 4  # matrix columns start on 4-byte boundaries
        return col * cols
    return csize * n


class _Source:
    """A buffer's bytes: an mmap or bytes object, a base offset and a length."""

    def __init__(self, obj: Any, offset: int, length: int, origin: str) -> None:
        self.obj, self.offset, self.length, self.origin = obj, offset, length, origin


class _Window:
    """Slice view over a _Source, used to parse embedded images without copying."""

    def __init__(self, src: _Source, off: int, length: int) -> None:
        self.src, self.off, self.n = src, src.offset + off, length

    def __len__(self) -> int:
        return self.n

    def __getitem__(self, k: Any) -> Any:
        if isinstance(k, slice):
            start, stop, _ = k.indices(self.n)
            return self.src.obj[self.off + start:self.off + max(start, stop)]
        if k < 0:
            k += self.n
        if not 0 <= k < self.n:
            raise IndexError(k)
        return self.src.obj[self.off + k]


class GltfReader:
    def __init__(self, path: str, size: int, is_glb: bool) -> None:
        self.path = path
        self.size = size
        self.is_glb = is_glb
        self.base_dir = os.path.dirname(os.path.abspath(path))
        self._maps: list[tuple[Any, Any]] = []
        self.warnings: list[dict[str, Any]] = []
        self.sources: list[_Source] = []
        self.container: dict[str, Any] = {}

    # ---------------------------------------------------------------- resources
    def _map_file(self, p: str) -> tuple[Any, int]:
        fh = open(p, "rb")
        n = os.fstat(fh.fileno()).st_size
        if n == 0:
            fh.close()
            return b"", 0
        mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
        self._maps.append((mm, fh))
        return mm, n

    def close(self) -> None:
        self.sources = []
        for mm, fh in self._maps:
            try:
                mm.close()
            except BufferError:  # pragma: no cover - a numpy view still alive; freed with it
                pass
            fh.close()
        self._maps = []

    def warn(self, code: str, message: str, **extra: Any) -> None:
        self.warnings.append({"code": code, "message": message, **extra})

    def _s(self, v: Any, what: str, allowed: tuple[str, ...] | None = None, default: str | None = None) -> str | None:
        """A JSON value copied into facts: only a bounded string (review fix 3), else None + warning."""
        if v is None:
            return default
        if not isinstance(v, str):
            self.warn("GLTF_FIELD_TYPE", f"{what} is a {type(v).__name__}, not a string: not reported")
            return None
        if allowed is not None and v not in allowed:
            self.warn("GLTF_FIELD_VALUE", f"{what} = {v[:40]!r} is not one of {', '.join(allowed)}")
        if len(v) > MAX_STR:
            self.warn("GLTF_FIELD_LONG", f"{what} is {len(v)} characters; truncated to {MAX_STR}")
            return v[:MAX_STR]
        return v

    # ---------------------------------------------------------------- container
    def _read_container(self) -> tuple[dict, _Source | None]:
        main, n = self._map_file(self.path)
        if self.is_glb:
            if n < 12:
                raise _bad("GLB_TRUNCATED", f"GLB header needs 12 bytes, file has {n}")
            magic, version, length = struct.unpack("<4sII", main[:12])
            if magic != GLB_MAGIC:
                raise _bad("GLB_MAGIC", "not a GLB file (magic is not 'glTF')")
            if version != 2:
                raise _bad("GLB_VERSION", f"GLB container version {version}; only 2 is supported",
                           code="INPUT_UNSUPPORTED")
            if length != n:
                raise _bad("GLB_LENGTH_MISMATCH", f"GLB header declares {length} bytes, file has {n}")
            pos = 12
            json_bytes = None
            bin_src: _Source | None = None
            chunk_i = 0
            while pos < n:
                if pos + 8 > n:
                    raise _bad("GLB_TRUNCATED", f"chunk header truncated at byte {pos}")
                clen, ctype = struct.unpack("<II", main[pos:pos + 8])
                if pos + 8 + clen > n:
                    raise _bad("GLB_CHUNK_LENGTH", f"chunk {chunk_i} at byte {pos} declares {clen} bytes, "
                               f"past the end of the file ({n} bytes)")
                if clen % 4:
                    self.warn("GLB_CHUNK_ALIGNMENT", f"chunk {chunk_i} length {clen} is not a multiple of 4")
                if chunk_i == 0:
                    if ctype != CHUNK_JSON:
                        raise _bad("GLB_NO_JSON", "first GLB chunk is not JSON")
                    json_bytes = bytes(main[pos + 8:pos + 8 + clen])
                elif chunk_i == 1 and ctype == CHUNK_BIN:
                    bin_src = _Source(main, pos + 8, clen, "GLB BIN chunk")
                elif ctype == CHUNK_JSON:
                    raise _bad("GLB_EXTRA_JSON", "more than one JSON chunk")
                elif ctype == CHUNK_BIN:
                    raise _bad("GLB_BIN_POSITION", "BIN chunk is not the second chunk")
                else:
                    self.warn("GLB_UNKNOWN_CHUNK", f"chunk {chunk_i} of unknown type 0x{ctype:08X} skipped")
                pos += 8 + clen
                chunk_i += 1
            if json_bytes is None:
                raise _bad("GLB_NO_JSON", "GLB has no JSON chunk")
            self.container = {"type": "glb", "glb_version": version, "json_bytes": len(json_bytes),
                              "bin_bytes": bin_src.length if bin_src else 0, "chunks": chunk_i}
        else:
            json_bytes = bytes(main[:n]) if n else b""
            bin_src = None
            self.container = {"type": "gltf", "json_bytes": n}
        if json_bytes.startswith(b"\xef\xbb\xbf"):
            self.warn("GLTF_BOM", "JSON starts with a UTF-8 byte order mark (not allowed by glTF)")
            json_bytes = json_bytes[3:]
        try:
            text = json_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise _bad("GLTF_JSON_UTF8", f"JSON is not valid UTF-8: {exc}") from exc
        text = text.rstrip(" \t\r\n\x00")
        try:
            doc = json.loads(text, parse_constant=self._no_constant)
        except RecursionError as exc:
            raise _bad("GLTF_JSON_DEPTH", "JSON nesting too deep") from exc
        except ValueError as exc:
            raise _bad("GLTF_JSON_SYNTAX", f"JSON syntax error: {exc}") from exc
        if not isinstance(doc, dict):
            raise _bad("GLTF_JSON_ROOT", "JSON root is not an object")
        return doc, bin_src

    @staticmethod
    def _no_constant(name: str) -> Any:
        raise ValueError(f"non-standard JSON constant {name}")

    # ---------------------------------------------------------------- main entry
    def read(self) -> dict[str, Any]:
        doc, bin_src = self._read_container()
        asset = doc.get("asset")
        if not isinstance(asset, dict) or not isinstance(asset.get("version"), str):
            raise _bad("GLTF_NO_ASSET", "missing asset.version")
        ver = asset["version"]
        if not ver.startswith("2."):
            raise _bad("GLTF_VERSION", f"glTF asset version {ver!r}; only 2.x is supported", code="INPUT_UNSUPPORTED")
        ext_used = doc.get("extensionsUsed", [])
        ext_req = doc.get("extensionsRequired", [])
        for name, v in (("extensionsUsed", ext_used), ("extensionsRequired", ext_req)):
            if not isinstance(v, list) or not all(isinstance(s, str) for s in v):
                raise _bad("GLTF_INVALID_TYPE", f"{name} must be an array of strings")
        for e in ext_req:
            if e not in ext_used:
                self.warn("GLTF_EXTENSION_NOT_USED", f"extensionsRequired names {e} but extensionsUsed does not")

        self.buffers = _list(doc, "buffers")
        self.views = _list(doc, "bufferViews")
        self.accessors = _list(doc, "accessors")
        self._load_buffers(bin_src)
        self._check_views()
        self.acc_info = [self._check_accessor(i, a) for i, a in enumerate(self.accessors)]

        images = self._images(doc)
        textures = self._textures(doc, len(images))
        materials = self._materials(doc, len(textures))
        nodes = _list(doc, "nodes")
        meshes = self._meshes(doc, len(materials))
        skins = self._skins(doc, len(nodes))
        animations = self._animations(doc, len(nodes))
        scene = self._scene(doc, nodes, meshes, len(skins))

        # texture -> image facts used by materials
        for m in materials:
            for slot in m["textures"]:
                t = slot["texture"]
                slot["image"] = textures[t]["source"] if t is not None else None

        tri_total = sum(m["triangles"] for m in meshes)
        facts: dict[str, Any] = {
            "format": "glb" if self.is_glb else "gltf",
            "container": self.container,
            "asset": {"version": self._s(ver, "asset.version"), "generator": self._s(asset.get("generator"), "asset.generator")},
            "extensions_used": [self._s(e, "extensionsUsed[]") for e in ext_used[:MAX_LIST]],
            "extensions_required": [self._s(e, "extensionsRequired[]") for e in ext_req[:MAX_LIST]],
            "totals": {
                "meshes": len(meshes),
                "primitives": sum(len(m["primitives"]) for m in meshes),
                "triangles": tri_total,
                "vertices": sum(m["vertices"] for m in meshes),
                "materials": len(materials),
                "textures": len(textures),
                "images": len(images),
                "skins": len(skins),
                "joints_max": max((s["joints"] for s in skins), default=0),
                "morph_targets_max": max((p["morph_targets"] for m in meshes for p in m["primitives"]), default=0),
                "animations": len(animations),
                "nodes": len(nodes),
                "accessors": len(self.accessors),
                "buffers": len(self.buffers),
            },
            "meshes": meshes,
            "materials": materials,
            "textures": textures,
            "images": images,
            "skins": skins,
            "animations": animations,
            "scene": scene,
            "buffers": [{"index": i, "byte_length": b["byteLength"], "origin": self.sources[i].origin}
                        for i, b in enumerate(self.buffers)],
        }
        return facts

    # ---------------------------------------------------------------- buffers
    def _load_buffers(self, bin_src: _Source | None) -> None:
        for i, b in enumerate(self.buffers):
            blen = _int(b.get("byteLength"), f"buffers[{i}].byteLength", 1)
            uri = b.get("uri")
            if uri is None:
                if not self.is_glb or i != 0 or bin_src is None:
                    raise _bad("GLTF_BUFFER_NO_DATA", f"buffers[{i}] has no uri and no GLB BIN chunk")
                if bin_src.length < blen:
                    raise _bad("GLB_BIN_SHORT", f"buffers[0].byteLength {blen} exceeds the BIN chunk ({bin_src.length} bytes)")
                if bin_src.length > blen + 3:
                    self.warn("GLB_BIN_PADDING", f"BIN chunk is {bin_src.length - blen} bytes longer than buffers[0]")
                self.sources.append(_Source(bin_src.obj, bin_src.offset, blen, "glb-bin"))
                continue
            if not isinstance(uri, str):
                raise _bad("GLTF_INVALID_TYPE", f"buffers[{i}].uri must be a string")
            if uri[:5].lower() == "data:":
                _, data = parse_data_uri(uri, blen)
                if len(data) < blen:
                    raise _bad("GLTF_BUFFER_SHORT", f"buffers[{i}] data: URI holds {len(data)} bytes, byteLength is {blen}")
                self.sources.append(_Source(data, 0, blen, "data-uri"))
                continue
            real = resolve_inside(self.base_dir, uri)
            obj, n = self._map_file(real)
            if n < blen:
                raise _bad("GLTF_BUFFER_SHORT", f"buffers[{i}] file {uri!r} has {n} bytes, byteLength is {blen}")
            self.sources.append(_Source(obj, 0, blen, "file"))

    def _check_views(self) -> None:
        for i, v in enumerate(self.views):
            bi = _index(v.get("buffer"), len(self.buffers), f"bufferViews[{i}].buffer")
            off = _int(v.get("byteOffset", 0), f"bufferViews[{i}].byteOffset")
            ln = _int(v.get("byteLength"), f"bufferViews[{i}].byteLength", 1)
            if off + ln > self.sources[bi].length:
                raise _bad("GLTF_VIEW_OVERRUN", f"bufferViews[{i}] spans bytes {off}..{off + ln} of buffer {bi}, "
                           f"which has {self.sources[bi].length}")
            if "byteStride" in v:
                st = _int(v["byteStride"], f"bufferViews[{i}].byteStride", 4, 252)
                if st % 4:
                    raise _bad("GLTF_STRIDE", f"bufferViews[{i}].byteStride {st} is not a multiple of 4")

    def _check_accessor(self, i: int, a: dict) -> dict[str, Any]:
        ct = _int(a.get("componentType"), f"accessors[{i}].componentType")
        if ct not in COMPONENT:
            raise _bad("GLTF_COMPONENT_TYPE", f"accessors[{i}].componentType {ct} is invalid")
        typ = a.get("type")
        if typ not in NCOMP:
            raise _bad("GLTF_ACCESSOR_TYPE", f"accessors[{i}].type {typ!r} is invalid")
        count = _int(a.get("count"), f"accessors[{i}].count", 1)
        esize = _elem_size(ct, typ)
        ncomp = NCOMP[typ]
        info: dict[str, Any] = {"ct": ct, "type": typ, "count": count, "esize": esize, "ncomp": ncomp,
                                "normalized": self._normalized(i, a), "view": None,
                                "offset": 0, "stride": esize, "sparse": None,
                                "min": None, "max": None}
        if "bufferView" in a:
            vi = _index(a["bufferView"], len(self.views), f"accessors[{i}].bufferView")
            view = self.views[vi]
            aoff = _int(a.get("byteOffset", 0), f"accessors[{i}].byteOffset")
            stride = view.get("byteStride", esize)
            if stride < esize:
                raise _bad("GLTF_STRIDE", f"accessors[{i}] element size {esize} exceeds the view stride {stride}")
            need = aoff + stride * (count - 1) + esize
            if need > view["byteLength"]:
                raise _bad("GLTF_ACCESSOR_OVERRUN",
                           f"accessors[{i}] needs {need} bytes ({count} x {typ}) but bufferViews[{vi}] has {view['byteLength']}",
                           accessor=i, declared_count=count)
            if aoff % COMPONENT[ct][1]:
                self.warn("GLTF_ACCESSOR_ALIGNMENT", f"accessors[{i}] byteOffset is not aligned to its component size")
            info.update(view=vi, offset=view.get("byteOffset", 0) + aoff, stride=stride,
                        buffer=view["buffer"])
        sp = a.get("sparse")
        if sp is not None:
            if not isinstance(sp, dict):
                raise _bad("GLTF_INVALID_TYPE", f"accessors[{i}].sparse must be an object")
            scount = _int(sp.get("count"), f"accessors[{i}].sparse.count", 1)
            if scount > count:
                raise _bad("GLTF_SPARSE_COUNT", f"accessors[{i}].sparse.count {scount} exceeds count {count}")
            ind, val = sp.get("indices"), sp.get("values")
            if not isinstance(ind, dict) or not isinstance(val, dict):
                raise _bad("GLTF_SPARSE", f"accessors[{i}].sparse needs indices and values")
            ivi = _index(ind.get("bufferView"), len(self.views), f"accessors[{i}].sparse.indices.bufferView")
            ict = _int(ind.get("componentType"), f"accessors[{i}].sparse.indices.componentType")
            if ict not in (5121, 5123, 5125):
                raise _bad("GLTF_SPARSE", f"accessors[{i}].sparse.indices.componentType {ict} is not unsigned")
            ioff = _int(ind.get("byteOffset", 0), f"accessors[{i}].sparse.indices.byteOffset")
            vvi = _index(val.get("bufferView"), len(self.views), f"accessors[{i}].sparse.values.bufferView")
            voff = _int(val.get("byteOffset", 0), f"accessors[{i}].sparse.values.byteOffset")
            if ioff + scount * COMPONENT[ict][1] > self.views[ivi]["byteLength"]:
                raise _bad("GLTF_ACCESSOR_OVERRUN", f"accessors[{i}].sparse.indices overrun bufferViews[{ivi}]")
            if voff + scount * esize > self.views[vvi]["byteLength"]:
                raise _bad("GLTF_ACCESSOR_OVERRUN", f"accessors[{i}].sparse.values overrun bufferViews[{vvi}]")
            info["sparse"] = {"count": scount, "ict": ict, "ibuf": self.views[ivi]["buffer"],
                              "ioff": self.views[ivi].get("byteOffset", 0) + ioff,
                              "vbuf": self.views[vvi]["buffer"],
                              "voff": self.views[vvi].get("byteOffset", 0) + voff}
            idx = self._sparse_indices(info)
            if scount > 1 and not np.all(idx[1:] > idx[:-1]):
                raise _bad("GLTF_SPARSE", f"accessors[{i}].sparse.indices are not strictly increasing")
            if scount and int(idx[-1]) >= count:
                raise _bad("GLTF_SPARSE", f"accessors[{i}].sparse index {int(idx[-1])} >= count {count}")
        if info["view"] is None and count > max(64 * self.size, 1 << 20):
            raise _bad("GLTF_COUNT_IMPLAUSIBLE", f"accessors[{i}] declares {count} elements with no bufferView; "
                       f"refused (over 64 x file size)", accessor=i, declared_count=count)
        if info["view"] is None and sp is None:
            self.warn("GLTF_ACCESSOR_NO_DATA", f"accessors[{i}] has no bufferView: all {count} elements are zero")
        for key in ("min", "max"):
            if key in a:
                info[key] = _nums(a[key], ncomp, f"accessors[{i}].{key}")
        return info

    @staticmethod
    def _normalized(i: int, a: dict) -> bool:
        v = a.get("normalized", False)
        if not isinstance(v, bool):
            raise _bad("GLTF_INVALID_TYPE", f"accessors[{i}].normalized must be a boolean")
        return v

    # ---------------------------------------------------------------- data reading
    def _sparse_indices(self, info: dict) -> np.ndarray:
        sp = info["sparse"]
        src = self.sources[sp["ibuf"]]
        dt = np.dtype(COMPONENT[sp["ict"]][0])
        arr = np.ndarray((sp["count"],), dtype=dt, buffer=src.obj, offset=src.offset + sp["ioff"])
        out = arr.astype(np.int64)
        del arr
        return out

    def iter_accessor(self, ai: int, chunk: int = READ_CHUNK, raw: bool = False) -> Iterator[np.ndarray]:
        """Yield the accessor's elements as float64 arrays of shape (k, ncomp), chunk by chunk.

        For an accessor without a bufferView (implicit zeros) only representative rows are
        yielded (one zero row, then the sparse values): enough for min/max reductions, and
        independent of the declared count.
        """
        info = self.acc_info[ai]
        if info["type"].startswith("MAT"):
            raise _bad("GLTF_UNSUPPORTED_READ", "matrix accessors are not read")
        dt = np.dtype(COMPONENT[info["ct"]][0])
        ncomp, count = info["ncomp"], info["count"]
        sp = info["sparse"]
        sidx = svals = None
        if sp is not None:
            sidx = self._sparse_indices(info)
            vsrc = self.sources[sp["vbuf"]]
            va = np.ndarray((sp["count"], ncomp), dtype=dt, buffer=vsrc.obj, offset=vsrc.offset + sp["voff"])
            svals = va.astype(np.float64)
            del va
        if info["view"] is None:
            rows = []
            if sp is None or sp["count"] < count:
                rows.append(np.zeros((1, ncomp)))
            if svals is not None:
                rows.append(svals)
            block = np.concatenate(rows, axis=0)
            if info["normalized"] and info["ct"] != 5126 and not raw:
                block = self._normalize(block, info["ct"])
            yield block
            return
        for start in range(0, count, chunk):
            k = min(chunk, count - start)
            src = self.sources[info["buffer"]]
            view = np.ndarray((k, ncomp), dtype=dt, buffer=src.obj,
                              offset=src.offset + info["offset"] + start * info["stride"],
                              strides=(info["stride"], dt.itemsize))
            block = view.astype(np.float64)
            del view
            if sidx is not None:
                lo, hi = np.searchsorted(sidx, [start, start + k])
                if hi > lo:
                    block[sidx[lo:hi] - start] = svals[lo:hi]
            if info["normalized"] and info["ct"] != 5126 and not raw:
                block = self._normalize(block, info["ct"])
            yield block

    @staticmethod
    def _normalize(block: np.ndarray, ct: int) -> np.ndarray:
        if ct == 5121:
            return block / 255.0
        if ct == 5123:
            return block / 65535.0
        if ct == 5120:
            return np.maximum(block / 127.0, -1.0)
        if ct == 5122:
            return np.maximum(block / 32767.0, -1.0)
        return block / 4294967295.0

    def accessor_minmax(self, ai: int) -> tuple[list[float], list[float], str]:
        info = self.acc_info[ai]
        if info["min"] is not None and info["max"] is not None:
            return info["min"], info["max"], "accessor"
        lo = np.full(info["ncomp"], np.inf)
        hi = np.full(info["ncomp"], -np.inf)
        for block in self.iter_accessor(ai):
            if not np.all(np.isfinite(block)):
                raise _bad("GLTF_NON_FINITE", f"accessors[{ai}] holds non-finite values")
            lo = np.minimum(lo, block.min(axis=0))
            hi = np.maximum(hi, block.max(axis=0))
        return lo.tolist(), hi.tolist(), "computed"

    # ---------------------------------------------------------------- images / materials
    def _images(self, doc: dict) -> list[dict[str, Any]]:
        out = []
        for i, im in enumerate(_list(doc, "images")):
            fact: dict[str, Any] = {"index": i, "name": self._s(im.get("name"), f"images[{i}].name"),
                                    "mime_type": self._s(im.get("mimeType"), f"images[{i}].mimeType",
                                                         ("image/png", "image/jpeg")),
                                    "origin": None}
            buf = None
            if "bufferView" in im:
                vi = _index(im["bufferView"], len(self.views), f"images[{i}].bufferView")
                v = self.views[vi]
                buf = _Window(self.sources[v["buffer"]], v.get("byteOffset", 0), v["byteLength"])
                fact["origin"] = "bufferView"
            elif isinstance(im.get("uri"), str):
                uri = im["uri"]
                if uri[:5].lower() == "data:":
                    fact["origin"] = "data-uri"
                    _, buf = parse_data_uri(uri, self.size)
                else:
                    fact["origin"] = "file"
                    fact["uri"] = self._s(uri, f"images[{i}].uri")
                    try:
                        real = resolve_inside(self.base_dir, uri)
                    except MissingReference as exc:
                        fact["error"] = exc.reason
                        self.warn("IMAGE_MISSING", f"images[{i}]: {exc.message}")
                        out.append(fact)
                        continue
                    buf, _n = self._map_file(real)
            else:
                raise _bad("GLTF_IMAGE_NO_DATA", f"images[{i}] has neither bufferView nor uri")
            try:
                fact.update(parse_image(buf, f"images[{i}]"))
            except AssetError as exc:
                fact["error"] = exc.reason
                self.warn("IMAGE_UNREADABLE", exc.message)
            out.append(fact)
        return out

    def _textures(self, doc: dict, n_images: int) -> list[dict[str, Any]]:
        out = []
        for i, t in enumerate(_list(doc, "textures")):
            src = t.get("source")
            if src is not None:
                src = _index(src, n_images, f"textures[{i}].source")
            ext = t.get("extensions") if isinstance(t.get("extensions"), dict) else {}
            ext_src = {}
            for name, e in ext.items():
                if isinstance(e, dict) and "source" in e:
                    ext_src[name[:MAX_STR]] = _index(e["source"], n_images, f"textures[{i}].extensions.{name}.source")
            out.append({"index": i, "source": src, "extension_sources": ext_src})
        return out

    def _materials(self, doc: dict, n_tex: int) -> list[dict[str, Any]]:
        out = []
        for i, m in enumerate(_list(doc, "materials")):
            slots = []
            pbr = m.get("pbrMetallicRoughness") if isinstance(m.get("pbrMetallicRoughness"), dict) else {}
            cands = [("baseColorTexture", pbr.get("baseColorTexture")),
                     ("metallicRoughnessTexture", pbr.get("metallicRoughnessTexture")),
                     ("normalTexture", m.get("normalTexture")), ("occlusionTexture", m.get("occlusionTexture")),
                     ("emissiveTexture", m.get("emissiveTexture"))]
            for slot, info in cands:
                if isinstance(info, dict):
                    ti = _index(info.get("index"), n_tex, f"materials[{i}].{slot}.index")
                    tc = _int(info.get("texCoord", 0), f"materials[{i}].{slot}.texCoord")
                    slots.append({"slot": slot, "texture": ti, "tex_coord": tc})
            out.append({"index": i, "name": self._s(m.get("name"), f"materials[{i}].name"),
                        "alpha_mode": self._s(m.get("alphaMode"), f"materials[{i}].alphaMode",
                                              ("OPAQUE", "MASK", "BLEND"), default="OPAQUE"),
                        "textures": slots})
        return out

    # ---------------------------------------------------------------- meshes
    def _meshes(self, doc: dict, n_mat: int) -> list[dict[str, Any]]:
        out = []
        n_acc = len(self.accessors)
        for mi, mesh in enumerate(_list(doc, "meshes")):
            prims = mesh.get("primitives")
            if not isinstance(prims, list) or not prims:
                raise _bad("GLTF_MESH_NO_PRIMITIVES", f"meshes[{mi}] has no primitives")
            pfacts = []
            for pi, p in enumerate(prims):
                where = f"meshes[{mi}].primitives[{pi}]"
                if not isinstance(p, dict) or not isinstance(p.get("attributes"), dict):
                    raise _bad("GLTF_INVALID_TYPE", f"{where}.attributes must be an object")
                attrs = {k: _index(v, n_acc, f"{where}.attributes.{k}") for k, v in p["attributes"].items()}
                mode = _int(p.get("mode", 4), f"{where}.mode", 0, 6)
                vcount = self.acc_info[attrs["POSITION"]]["count"] if "POSITION" in attrs else 0
                if "POSITION" in attrs:
                    pos = self.acc_info[attrs["POSITION"]]
                    if pos["type"] != "VEC3" or pos["ct"] != 5126:
                        self.warn("GLTF_POSITION_TYPE", f"{where} POSITION is {pos['type']}/{pos['ct']}, not float VEC3")
                for k, ai in attrs.items():
                    if self.acc_info[ai]["count"] != vcount and "POSITION" in attrs:
                        raise _bad("GLTF_ATTRIBUTE_COUNT", f"{where}.attributes.{k} has {self.acc_info[ai]['count']} "
                                   f"elements, POSITION has {vcount}")
                indexed = "indices" in p
                if indexed:
                    ii = _index(p["indices"], n_acc, f"{where}.indices")
                    inf = self.acc_info[ii]
                    if inf["type"] != "SCALAR" or inf["ct"] not in (5121, 5123, 5125):
                        raise _bad("GLTF_INDICES_TYPE", f"{where}.indices must be an unsigned SCALAR accessor")
                    if inf["normalized"]:
                        # glTF 2.0: indices are unsigned integers; a normalized index accessor is invalid
                        raise _bad("GLTF_INDICES_NORMALIZED", f"{where}.indices accessor {ii} is normalized "
                                   "(index accessors must not be normalized)")
                    n = inf["count"]
                    if vcount:
                        mx = self._max_index(ii)
                        if mx >= vcount:
                            raise _bad("GLTF_INDEX_OUT_OF_RANGE", f"{where} index {mx} >= vertex count {vcount}")
                else:
                    n = vcount
                if mode == 4:
                    tris = n // 3
                    if n % 3:
                        self.warn("GLTF_TRIANGLE_COUNT", f"{where}: {n} indices is not a multiple of 3")
                elif mode in (5, 6):
                    tris = max(n - 2, 0)
                else:
                    tris = 0
                mat = p.get("material")
                if mat is not None:
                    mat = _index(mat, n_mat, f"{where}.material")
                targets = p.get("targets", [])
                if not isinstance(targets, list):
                    raise _bad("GLTF_INVALID_TYPE", f"{where}.targets must be an array")
                for ti, t in enumerate(targets):
                    if not isinstance(t, dict):
                        raise _bad("GLTF_INVALID_TYPE", f"{where}.targets[{ti}] must be an object")
                    for k, v in t.items():
                        _index(v, n_acc, f"{where}.targets[{ti}].{k}")
                uv_sets = sorted(k for k in attrs if k.startswith("TEXCOORD_"))
                pf: dict[str, Any] = {"index": pi, "mode": MODES[mode], "indexed": indexed, "triangles": tris,
                                      "vertices": vcount, "material": mat, "attributes": sorted(attrs),
                                      "uv_sets": len(uv_sets), "morph_targets": len(targets)}
                if "TEXCOORD_0" in attrs:
                    lo, hi, how = self.accessor_minmax(attrs["TEXCOORD_0"])
                    pf["uv0_range"] = {"min": lo, "max": hi, "from": how}
                pf["max_influences"] = self._influences(attrs, where)
                pf["_position"] = attrs.get("POSITION")
                pfacts.append(pf)
            mats = sorted({p["material"] for p in pfacts if p["material"] is not None})
            out.append({"index": mi, "name": self._s(mesh.get("name"), f"meshes[{mi}].name"),
                        "triangles": sum(p["triangles"] for p in pfacts),
                        "vertices": sum(p["vertices"] for p in pfacts),
                        "materials": mats, "uv_sets_max": max(p["uv_sets"] for p in pfacts),
                        "primitives": pfacts})
        return out

    def _max_index(self, ai: int) -> int:
        mx = -1
        for block in self.iter_accessor(ai, raw=True):  # indices are raw integers, never normalized
            if block.size:
                mx = max(mx, int(block.max()))
        return mx

    def _influences(self, attrs: dict[str, int], where: str) -> int | None:
        wsets = sorted((int(k[8:]), v) for k, v in attrs.items() if k.startswith("WEIGHTS_") and k[8:].isdigit())
        if not wsets:
            return None
        if any(self.acc_info[ai]["view"] is None for _, ai in wsets):
            # implicit-zero accessors: upper bound = sum of per-set maxima
            total = 0
            for _, ai in wsets:
                m = 0
                for b in self.iter_accessor(ai):
                    m = max(m, int((b > 0).sum(axis=1).max()))
                total += m
            return total
        # Count non-zero weights per vertex over every WEIGHTS_n set, chunk by chunk in lockstep.
        iters = [self.iter_accessor(ai) for _, ai in wsets]
        best = 0
        for blocks in zip(*iters):
            nz = sum((b > 0).sum(axis=1) for b in blocks)
            if nz.size:
                best = max(best, int(nz.max()))
        return best

    # ---------------------------------------------------------------- skins / animations
    def _skins(self, doc: dict, n_nodes: int) -> list[dict[str, Any]]:
        out = []
        for si, s in enumerate(_list(doc, "skins")):
            joints = s.get("joints")
            if not isinstance(joints, list) or not joints:
                raise _bad("GLTF_SKIN_JOINTS", f"skins[{si}].joints must be a non-empty array")
            for k, j in enumerate(joints):
                _index(j, n_nodes, f"skins[{si}].joints[{k}]")
            if len(set(joints)) != len(joints):
                raise _bad("GLTF_SKIN_JOINTS", f"skins[{si}].joints has duplicates")
            if "inverseBindMatrices" in s:
                ai = _index(s["inverseBindMatrices"], len(self.accessors), f"skins[{si}].inverseBindMatrices")
                inf = self.acc_info[ai]
                if inf["type"] != "MAT4" or inf["count"] < len(joints):
                    raise _bad("GLTF_SKIN_IBM", f"skins[{si}].inverseBindMatrices must be MAT4 with >= {len(joints)} elements")
            out.append({"index": si, "name": self._s(s.get("name"), f"skins[{si}].name"),
                        "joints": len(joints)})
        return out

    def _animations(self, doc: dict, n_nodes: int) -> list[dict[str, Any]]:
        out = []
        for ai, a in enumerate(_list(doc, "animations")):
            ch = a.get("channels", [])
            sm = a.get("samplers", [])
            if not isinstance(ch, list) or not isinstance(sm, list):
                raise _bad("GLTF_INVALID_TYPE", f"animations[{ai}] channels/samplers must be arrays")
            for ci, c in enumerate(ch):
                if not isinstance(c, dict):
                    raise _bad("GLTF_INVALID_TYPE", f"animations[{ai}].channels[{ci}] must be an object")
                _index(c.get("sampler"), len(sm), f"animations[{ai}].channels[{ci}].sampler")
            out.append({"index": ai, "name": self._s(a.get("name"), f"animations[{ai}].name"),
                        "channels": len(ch), "samplers": len(sm)})
        return out

    # ---------------------------------------------------------------- scene graph
    @staticmethod
    def _local(node: dict, i: int) -> np.ndarray:
        if "matrix" in node:
            m = _nums(node["matrix"], 16, f"nodes[{i}].matrix")
            return np.array(m, dtype=np.float64).reshape(4, 4).T  # glTF matrices are column-major
        t = _nums(node.get("translation", [0, 0, 0]), 3, f"nodes[{i}].translation")
        q = _nums(node.get("rotation", [0, 0, 0, 1]), 4, f"nodes[{i}].rotation")
        s = _nums(node.get("scale", [1, 1, 1]), 3, f"nodes[{i}].scale")
        x, y, z, w = q
        nrm = math.sqrt(x * x + y * y + z * z + w * w)
        if nrm == 0:
            raise _bad("GLTF_ROTATION", f"nodes[{i}].rotation is a zero quaternion")
        x, y, z, w = x / nrm, y / nrm, z / nrm, w / nrm
        r = np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                      [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                      [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])
        m = np.eye(4)
        m[:3, :3] = r * np.array(s)[None, :]
        m[:3, 3] = t
        return m

    def _scene(self, doc: dict, nodes: list, meshes: list, n_skins: int) -> dict[str, Any]:
        n = len(nodes)
        parent = [-1] * n
        for i, node in enumerate(nodes):
            ch = node.get("children", [])
            if not isinstance(ch, list):
                raise _bad("GLTF_INVALID_TYPE", f"nodes[{i}].children must be an array")
            for c in ch:
                c = _index(c, n, f"nodes[{i}].children")
                if c == i:
                    raise _bad("GLTF_NODE_CYCLE", f"nodes[{i}] is its own child")
                if parent[c] != -1:
                    raise _bad("GLTF_NODE_PARENTS", f"nodes[{c}] has more than one parent")
                parent[c] = i
            if "mesh" in node:
                _index(node["mesh"], len(meshes), f"nodes[{i}].mesh")
            if "skin" in node:
                _index(node["skin"], n_skins, f"nodes[{i}].skin")
        scenes = _list(doc, "scenes")
        if scenes:
            si = _index(doc.get("scene", 0), len(scenes), "scene")
            roots = scenes[si].get("nodes", [])
            if not isinstance(roots, list):
                raise _bad("GLTF_INVALID_TYPE", f"scenes[{si}].nodes must be an array")
            roots = [_index(r, n, f"scenes[{si}].nodes") for r in roots]
            for r in roots:
                if parent[r] != -1:
                    raise _bad("GLTF_SCENE_ROOT", f"scene root nodes[{r}] has a parent")
        else:
            si = None
            roots = [i for i in range(n) if parent[i] == -1]
        lo = np.full(3, np.inf)
        hi = np.full(3, -np.inf)
        visited = [False] * n
        mesh_nodes = 0
        skinned_nodes = 0
        stack = [(r, np.eye(4)) for r in roots]
        while stack:
            i, pm = stack.pop()
            if visited[i]:
                raise _bad("GLTF_NODE_CYCLE", f"nodes[{i}] reached twice (cycle or shared subtree)")
            visited[i] = True
            node = nodes[i]
            world = pm @ self._local(node, i)
            if "mesh" in node:
                mesh_nodes += 1
                if "skin" in node:
                    skinned_nodes += 1
                for p in meshes[node["mesh"]]["primitives"]:
                    pa = p.get("_position")
                    if pa is None:
                        continue
                    pmin, pmax, _ = self.accessor_minmax(pa)
                    if len(pmin) != 3:
                        continue
                    corners = np.array([[x, y, z, 1.0] for x in (pmin[0], pmax[0])
                                        for y in (pmin[1], pmax[1]) for z in (pmin[2], pmax[2])])
                    wc = (world @ corners.T).T[:, :3]
                    lo = np.minimum(lo, wc.min(axis=0))
                    hi = np.maximum(hi, wc.max(axis=0))
            for c in node.get("children", []):
                stack.append((c, world))
        for m in meshes:
            for p in m["primitives"]:
                p.pop("_position", None)
        if mesh_nodes and np.all(np.isfinite(lo)):
            ext = (hi - lo).tolist()
            bounds = {"min": lo.tolist(), "max": hi.tolist(), "extent": ext, "max_extent": max(ext)}
        else:
            bounds = None
        if skinned_nodes:
            self.warn("GLTF_SKINNED_BOUNDS", "bounds of skinned meshes use node transforms (bind pose), "
                      "not the joint hierarchy")
        return {"index": si, "roots": len(roots), "nodes_in_scene": sum(visited),
                "mesh_nodes": mesh_nodes, "skinned_mesh_nodes": skinned_nodes, "bounds": bounds,
                "units": "glTF metres (1 unit = 1 m)"}


def inspect_gltf(path: str, size: int, is_glb: bool) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    r = GltfReader(path, size, is_glb)
    try:
        facts = r.read()
        return facts, r.warnings
    finally:
        r.close()
