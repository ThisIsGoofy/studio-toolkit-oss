# Asset Readiness (`tig-asset`): check a model or texture before importing it into Roblox

**Status:** Experimental. Implemented; offline-tested on Windows 11. Every rule is REPORTED (from Roblox
documentation, with URL and date) or INFERRED; **none is VERIFIED by a real import yet**. The import
experiments (16 boundary assets plus a manifest, and RUNBOOK steps) are prepared and **not run**
(postponed by the owner). Codex cross-provider review
PENDING. Package README: [`python/asset-readiness/README.md`](../../python/asset-readiness/README.md);
experiment steps: [`python/asset-readiness/experiments/RUNBOOK.md`](../../python/asset-readiness/experiments/RUNBOOK.md).

## Problem solved

A generated or downloaded mesh or texture is often rejected by Roblox's importer, or imported in a
surprising way, after time was spent on it. `tig-asset` reads GLB/glTF, OBJ, FBX headers, PNG and
JPEG offline and checks them against documented import limits, saying for every rule where it comes
from and how sure we are.

## Features (what exists)

- `tig-asset check FILE...`: triangles per mesh, texture sizes, image formats, skin influences and
  joints, scale range, UV sets and range, power-of-two textures, required glTF extensions,
  materials per mesh, animations, file size. Per rule: `pass`, `fail`, `warn`, `not_applicable`,
  `not_inspected`, with label and source.
- `tig-asset rules`: the rule table (`src/asset_readiness/rules/roblox-import.v0.json`, data, not
  code); custom rule files are validated strictly.
- Bounded memory (every count and offset checked before reading; memory-mapped chunked reads).
- `experiments/generate.py`: boundary-case assets for the import experiments.

## Quick start (run 2026-12-16 on commit `eb4cd94`, Python 3.12.16, numpy 2.5.5)

```text
$ python python/asset-readiness/experiments/generate.py --out assets
...
wrote scale-1.glb (880 bytes)
wrote scale-huge.glb (888 bytes)
$ ls assets | wc -l          # 16 assets + manifest.json
17
$ python tig.py asset check assets/tri-20000.glb
assets/tri-20000.glb: GLB, 20000 triangles, 10201 vertices, 1 mesh(es)
  rules: 0 fail, 0 warn, 8 pass, 0 not inspected, 11 n/a
$ python tig.py asset check assets/tri-20001.glb assets/tex-4097.png         # exit 3
assets/tri-20001.glb: GLB, 20001 triangles, 10302 vertices, 1 mesh(es)
  [FAIL] RBX-TRI-PER-MESH (error, REPORTED): 1 mesh(es) over 20000 triangles (largest 20001)
assets/tex-4097.png: PNG, 4097x4097, alpha=no
  [FAIL] RBX-TEX-MAX-DIM (error, REPORTED): 1 image(s) larger than 4096x4096
  [INFO] RBX-TEX-1024-NOTE (info, REPORTED): 1 image(s) larger than 1024x1024
  ...
$ python tig.py asset rules
RBX-TRI-PER-MESH  [REPORTED, error]  max_triangles_per_mesh 20000  applies to glb,gltf,obj,fbx
    source: https://create.roblox.com/docs/art/modeling/specifications (read 2026-12-16)
...
```

Exit 3 means "inspected completely, an error-severity rule failed"; exit 2 means a file could not
be read safely.

## Import experiments (prepared, not run)

`experiments/generate.py` writes 16 boundary assets plus `manifest.json` (17 files): triangles
19,999 / 20,000 / 20,001; textures 1024 / 1025 / 4096 / 4097 as PNG and 4096 / 4097 embedded in
GLB; skins at 4 / 5 influences and 52 / 53 joints; tiny, unit and huge scale. The RUNBOOK gives the
attended Studio import steps and how to record each outcome with `tig-evidence`. Nothing is
uploaded or published by the kit. Until these run, every limit stays REPORTED or INFERRED; the
texture page states both 4096 and 1024, and only an import will settle which applies.

## Architecture

`inspect.py` dispatches by extension (content signature only for unknown extensions) to `gltf.py`,
`obj.py`, `fbx.py` (header only), `images.py`; `safepath.py` checks every referenced file;
`rules.py` evaluates the rules file; `cli.py` prints text or one `tig.asset-result/v0` object
(schema: `src/asset_readiness/asset-result.v0.schema.json`).

## Compatibility

Python >= 3.12 with numpy; tested 3.12.16 / numpy 2.5.5 on Windows 11. See
[`docs/release/COMPATIBILITY.md`](../release/COMPATIBILITY.md).

## Security boundaries

- No network access. Referenced buffers, images, `.mtl` files and textures are read only if they
  are relative, contain no `..`, drive letter, UNC prefix, URI scheme, device name or control
  character, **and** their real path stays inside the asset's folder (`REFERENCE_UNSAFE`, exit 2).
- Every size and offset is checked against the real data before allocation; implicit accessors are
  never expanded.
- A link inside the asset folder that points to a network location is refused before `realpath`
  (network audit N4, tested with fake symlink and junction shapes; no real UNC symlink could be
  created on the test machine). A network path on the command line is refused before any
  filesystem call (N3, Windows).

## Known limitations

- No VERIFIED rule; "per mesh" mapping to MeshParts not verified; FBX is not parsed beyond its
  header; Draco/meshopt/KTX2/WebP contents not read; skinned bounds use the bind pose.
- `.gltf` file size counts only the `.gltf` file.
- All limits: [`docs/release/KNOWN_LIMITATIONS.md`](../release/KNOWN_LIMITATIONS.md).

## Test evidence

- `python/asset-readiness`: 121 passed (pytest, 2026-12-16, commit `054bd1b`).
- Measurements (VERIFIED): a 2,000,000-triangle GLB checked in 0.45-0.53 s for the whole process,
  62-83 MB peak ([`docs/measurements/asset-readiness.md`](../measurements/asset-readiness.md)).
- Real install test (2026-12-16): `tig-asset check` gave tri-20000 pass, tri-20001 FAIL, exit 3.
- Reviews: Claude-only interim review (5 defects), fixed. Codex cross-provider review PENDING
  (backlog item 11).

## Contributing

See [`CONTRIBUTING.md`](../../CONTRIBUTING.md). Licence: MIT (see `LICENSE` at the repository root) and `THIRD_PARTY_NOTICES.md`.
