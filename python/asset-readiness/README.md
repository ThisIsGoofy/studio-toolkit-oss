# tig-asset (`asset_readiness`), v0, private pre-release

Checks a 3D asset or texture **offline** against Roblox import requirements, before anyone imports
it. Every rule says where it comes from and how sure we are (`REPORTED` from Roblox docs with URL
and date, `VERIFIED` by our own import experiment, `INFERRED` our reasoning). v0 has no VERIFIED
rules. Python >= 3.10, standard library + numpy. Names are provisional.

Spec: `specs/asset-readiness.md`. Contracts: `docs/contracts/CONTRACTS.md`. Output schema:
`src/asset_readiness/asset-result.v0.schema.json` (`tig.asset-result/v0`). Rules:
`src/asset_readiness/rules/roblox-import.v0.json` (data, not code).

## What it reads

| Format | Read | Not read |
|---|---|---|
| GLB / glTF 2.0 | GLB container and chunks; JSON; buffers (GLB BIN, `data:` URIs, external files **inside the asset's folder only**); buffer views and accessors (incl. sparse), all bounds-checked against the real data size before reading; meshes, primitives, triangles (`count/3`, strips/fans `count-2`), vertices; index range; materials, textures, images (PNG/JPEG headers); skins and joint counts; non-zero weights per vertex; morph targets; animations; node graph with TRS and column-major matrices; world bounds; `extensionsUsed` / `extensionsRequired` | Draco/meshopt compressed data, KTX2/WebP image contents, animation data, skinned-pose bounds (bind-pose node transforms are used) |
| OBJ | vertices, texcoords, normals, faces, triangles after fan triangulation, negative (relative) indices, objects, groups, `mtllib` files and their `map_*` textures (inside the folder only), bounds | curves/surfaces, smoothing groups |
| FBX | **header only**: binary or ASCII, and the version | **everything else**: rules that need content say `not_inspected` |
| PNG | size, colour type, bit depth, interlace, alpha (channel or tRNS), IHDR CRC, chunk structure to IEND | pixel data |
| JPEG | size, precision, components (grey/YCbCr/RGB/CMYK/YCCK via Adobe APP14), progressive, arithmetic, EXIF present (its thumbnail is skipped) | pixel data |

**Format selection.** A supported extension (`.glb .gltf .obj .fbx .png .jpg .jpeg`) decides the
parser. If the content signature disagrees, a warning `EXTENSION_MISMATCH` is added when the
extension's parser succeeds, and the file is exit 2 (details name both) when it fails: it is never
re-parsed as another format. Only for an unknown extension is the content signature used.
Signatures are anchored: GLB `glTF`, PNG and JPEG magic, binary FBX magic, all at offset 0; ASCII
FBX only when the first non-blank line is `; FBX <x>.<y>.<z>`; glTF JSON when the first non-blank
byte is `{`. Text inside JSON strings or OBJ comments never selects a format. Other formats (TGA,
BMP, GIF, ...) exit 2 `INPUT_UNSUPPORTED`.

**Copied values.** Names, `alphaMode`, `mimeType`, the generator and extension names are copied into
facts only as strings of at most 256 characters (longer ones are truncated, other JSON values
dropped, each with a warning `GLTF_FIELD_TYPE` / `GLTF_FIELD_LONG` / `GLTF_FIELD_VALUE`). OBJ/MTL
statements are split on any whitespace; `mtllib` takes the whole rest of the line as one file name
when that file exists, otherwise each whitespace-separated name. A normalized index accessor is
invalid (exit 2 `GLTF_INDICES_NORMALIZED`); indices are always read as raw integers.

## Install and run

`python -m pip install -e .` from this folder (gives `tig-asset`), or without installing:
`PYTHONPATH=src python -m asset_readiness ...`, or from the repository root (no install, no
PYTHONPATH): `python tig.py asset check FILE...`.

```
tig-asset check FILE... [--rules FILE] [--json] [--no-hash]
tig-asset rules [--rules FILE] [--json]
```

| Exit | Meaning |
|---|---|
| 0 | every file inspected; no `error`-severity rule failed |
| 3 | every file inspected; at least one `error`-severity rule failed (the result is complete) |
| 2 | a file is missing, not a regular file, unsupported, corrupt or unsafe (specific `reason`), or the arguments / rules file are invalid |
| 1 | internal error: traceback on stderr and a `tig.error/v0` object |

With `--json`, exactly one JSON object goes to stdout: a `tig.asset-result/v0` envelope on exit 0/3,
a `tig.error/v0` object on 1/2. On exit 2 for `check`, `details.files` lists each unreadable file
with `{path, code, reason, message}` and `details.partial_result` holds the full result for the
files that were read. `input.files[]` carries `{path (as given), size, sha256}`.

Per rule and file: `{id, result, severity, label, check, threshold, source, measured, message,
subjects, subjects_total}` with `result` one of `pass`, `fail` (an error rule breached), `warn` (a
warn or info rule breached), `not_applicable`, `not_inspected`.

### Reasons for exit 2 (examples)

`GLB_LENGTH_MISMATCH`, `GLB_CHUNK_LENGTH`, `GLB_TRUNCATED`, `GLB_BIN_SHORT`, `GLTF_JSON_SYNTAX`,
`GLTF_JSON_DEPTH`, `GLTF_VIEW_OVERRUN`, `GLTF_ACCESSOR_OVERRUN`, `GLTF_COUNT_IMPLAUSIBLE`,
`GLTF_SPARSE`, `GLTF_INDEX_OUT_OF_RANGE`, `GLTF_NODE_CYCLE`, `REFERENCE_UNSAFE`, `REFERENCE_MISSING`,
`DATA_URI_INVALID`, `PNG_TRUNCATED`, `PNG_CRC`, `JPEG_NO_SOF`, `JPEG_TRUNCATED`,
`OBJ_INDEX_OUT_OF_RANGE`, `OBJ_INDEX_INVALID`, `FBX_HEADER`, `GLTF_INDICES_NORMALIZED`, `EMPTY_FILE`.

## Referenced files: safety

A buffer, image, `.mtl` or texture reference is read only if, after percent-decoding, it is a
relative path with no `..` segment, no segment ending in `.` or a space (Windows strips them), no
Windows device name (`CON`, `NUL`, `COM1`, `CONIN$`, ...), no drive letter, no leading `/` or `\` (absolute or UNC), no URI
scheme, no `:` and no control/NUL character, **and** its real path (symlinks and junctions followed)
lies inside the referencing asset's folder. Otherwise exit 2 `REFERENCE_UNSAFE`. A missing
**buffer** is exit 2; a missing **image** is a warning and the image's rules say `not_inspected`.

## Bounded memory

Every count and offset is checked against the real byte length behind it before anything is read
or allocated (Python integers, so no overflow). Accessors without a bufferView (implicit zeros) are
never expanded, and are refused when they declare more than 64 x the file size. Data that must be
read (index range, weights, bounds or UVs without min/max) is read from a memory map in chunks of
2^18 elements. OBJ is streamed line by line (lines capped at 1 MiB). Measured on a 2-million
triangle GLB: see `docs/measurements/asset-readiness.md`.

## Rules (v0)

`tig-asset rules` prints them with labels and sources. Summary (thresholds as read on 2026-12-16):

| Id | Check | Threshold | Severity | Label |
|---|---|---|---|---|
| RBX-TRI-PER-MESH | triangles per mesh | 20,000 | error | REPORTED |
| RBX-TEX-MAX-DIM | texture side | 4096 | error | REPORTED |
| RBX-TEX-1024-NOTE | texture side | 1024 | info | REPORTED (the same page also states 1024) |
| RBX-TEX-MARKETPLACE | texture side | 2048 | info | REPORTED (Marketplace avatar assets) |
| RBX-IMAGE-UPLOAD-DIM | image side (strictly below) | 8000 | error | REPORTED (Open Cloud uploads) |
| RBX-FILE-SIZE | file bytes | 20,000,000 | warn | REPORTED (Open Cloud uploads) |
| RBX-FORMAT-MESH / -IMAGE | format | fbx/obj/gltf/glb; png/jpeg | error | REPORTED |
| RBX-OPENCLOUD-MODEL-FORMAT | OBJ for Open Cloud | fbx/gltf/glb | info | REPORTED |
| RBX-EMBEDDED-IMAGE-FORMAT | images in glTF/OBJ | png/jpeg | warn | INFERRED |
| RBX-SKIN-INFLUENCES | non-zero weights per vertex | 4 | error | REPORTED |
| RBX-SKIN-JOINTS | joints per skin | 52 | warn | INFERRED (placeholder) |
| RBX-SCALE-RANGE | largest extent (file units) | 0.05 .. 2048 | warn | INFERRED |
| RBX-UV-SETS | UV sets | 1 | warn | REPORTED |
| RBX-UV-RANGE | TEXCOORD_0 in [0, 1] | 1e-6 tolerance | warn | REPORTED |
| RBX-NPOT-TEXTURE | power-of-two sides | - | info | INFERRED |
| RBX-EXTENSIONS-REQUIRED | required glTF extensions | none known supported | warn | INFERRED |
| RBX-ONE-MATERIAL-PER-MESH | materials per mesh | 1 | warn | REPORTED |
| RBX-ONE-ANIMATION | animations | 1 | warn | REPORTED |

A custom rules file (`--rules`) is validated strictly and any problem is exit 2
`ARGUMENT_INVALID` (never an internal error): JSON with `NaN`/`Infinity` or duplicate keys; unknown
fields at any level; non-string ids, notes, labels or sources; `applies_to` that is not a list of
distinct known format names; unknown checks; thresholds that are not finite numbers of the right
kind (integers for counts; finite `min < max` and a finite `tolerance >= 0` for ranges); impossible
dates; a REPORTED rule whose URL is not on `https://create.roblox.com/` or has no quote; an INFERRED
rule without `inferred_reason`; a VERIFIED rule without `evidence_record`.

## Experiment kit

`experiments/generate.py --out DIR` writes boundary-case assets (limit-1/limit/limit+1 triangles,
textures at and over the maximum, skins at the joint and influence limits, extreme scales) and a
`manifest.json`; `experiments/RUNBOOK.md` gives the attended Studio import steps and how to record
each outcome with `tig-evidence`. Nothing is uploaded or published; it has **not been run** in
Studio yet.

## Limits and accuracy

- Roblox limits are from documentation (REPORTED) or our reasoning (INFERRED); none is confirmed by
  an import yet. The texture page states both 4096x4096 and 1024x1024; both are reported (error at
  4096, info at 1024) until an experiment settles it.
- "Per mesh" means per glTF mesh / OBJ object; how the importer maps these to MeshParts is not
  verified. A glTF mesh instanced by several nodes is counted once.
- Bounds use accessor min/max (computed from the data when absent) through the node transforms of
  the default scene; skinned meshes use bind-pose node transforms; morph targets are ignored.
- File size for `.gltf` counts only the `.gltf` file, not its `.bin` or images.
- FBX is not parsed beyond its header.

## Tests

`python -m pytest -q` from this folder (`-m slow` for only the memory test). Every fixture is
generated by `tests/builders.py` or inline, with its ground truth. `tests/test_acceptance.py`
holds the spec's required tests by name, `tests/test_adversarial.py` the extra cases,
`tests/test_perf.py` (slow) the memory bound; `tests/perf/measure_check.py` prints the
measurement report.
