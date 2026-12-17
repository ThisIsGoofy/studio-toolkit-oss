# Roblox Inspector: read place and model files without Studio

**Status:** Verified offline. Implemented; offline-tested with Lune 0.10.5 on Windows 11. Runs without Roblox Studio
by design (it never needs the engine). Codex cross-provider review PENDING. Package README:
[`lune/roblox-inspector/README.md`](../../lune/roblox-inspector/README.md).

## Problem solved

A branch changes a `.rbxl` place or `.rbxm` model: which scripts, assets, parts and GUI changed is
invisible in a diff of a binary file, and opening Studio in CI or in an agent session is not
possible. The inspector reads the file with Lune's `roblox` library and prints a short report or
one JSON object.

## Features (what exists)

Commands `tree`, `assets` (every asset reference, deduplicated, with kind and form), `bounds`
(rotation-aware boxes per part, container, root and overall), `gui`, `stats` (counts and
threshold flags), `scripts` (names, classes, enabled state, source length; source only with
`--show-source`). Options include `--path`, `--json`, `--limit`, `--max-depth`,
`--max-path-length`, `--threshold`, `--no-hash`, `--fail-empty`. Files: `.rbxl`, `.rbxlx`,
`.rbxm`, `.rbxmx`.

## Quick start (run 2026-12-16 on commit `eb4cd94`, Lune 0.10.5)

Build a small place (the CameraLease kit place, from `luau/camera-lease/`:
`lune run kit/build_place.luau out/camera-lease-kit.rbxl`), then:

```text
$ lune run lune/roblox-inspector/inspect.luau stats camera-lease-kit.rbxl
instances 14, parts 2 (meshparts 0, unions 0), models 0
scripts 5, lights 0, particle emitters 0, beams 0, trails 0, sounds 0
gui roots 0, gui objects 0, unanchored top-level parts 0
triangles: unknown (no MeshPart property in the installed reflection database (0.728.0.7280895) exposes a triangle count; ...)
ok   parts = 2 (flag when > 10000)
...
$ lune run lune/roblox-inspector/inspect.luau scripts camera-lease-kit.rbxl
ModuleScript   -          19297 bytes  ReplicatedStorage.CameraLeaseKit.CameraLease
...
LocalScript    enabled     6004 bytes  StarterPlayer.StarterPlayerScripts.CameraLeaseKitRunner
$ lune run lune/roblox-inspector/inspect.luau tree camera-lease-kit.rbxl --max-depth 1
Workspace [Workspace] (2)
  KitFloor [Part]
  KitSpawn [SpawnLocation]
...
$ lune run lune/roblox-inspector/inspect.luau assets camera-lease-kit.rbxl
(empty: nothing found)
```

Every command exited 0. `skills/inspect-place-before-merge` uses `stats`, `assets` and `bounds` on
a base and head version of a place (`place_diff.py`).

## Architecture

`inspect.luau` (CLI) loads the file (`src/load.luau`, XML prolog stripped), walks it
(`src/walk.luau`), reads every property through `pcall` (`src/read.luau`), runs one command
module (`src/commands/*.luau`) and writes JSON with sorted keys (`src/json.luau`).

## Compatibility

Lune 0.10.5 (reflection database 0.728.0.7280895); any OS Lune supports, tested only on
Windows 11. See [`docs/release/COMPATIBILITY.md`](../release/COMPATIBILITY.md).

## Security boundaries

- Never runs scripts, never prints source unless `--show-source`, never writes to the input, no
  `--out` in v0, no network requests (it does not download or resolve assets).
- Memory grows with the file (Lune loads the whole file): 282-356 MB peak on a 50,000-part place.

## Known limitations

- Triangle counts are not available (`triangle_hint` is `null` in Lune 0.10.5); union geometry,
  terrain voxels, attributes and tags are not reported.
- Lune migrates old `ContentId` properties to `Content`, giving expected `UNSET_PROPERTY` notices.
- Classes missing from Lune's reflection database cannot have their properties scanned.
- No JSON Schema file for `tig.inspect-result/v0`.
- All limits: [`docs/release/KNOWN_LIMITATIONS.md`](../release/KNOWN_LIMITATIONS.md).

## Test evidence

- Lune `lune/roblox-inspector` `tests/run_all.luau`: 28 passed, 0 failed, 1 skipped (Lune cannot write a name with invalid UTF-8, so that fixture cannot be generated)
  (2026-12-16, commit `eb4cd94`).
- Measurements (VERIFIED): every command under 2.1 s on a 50,000-part binary place; bounds within
  1e-3 studs of an independent computation
  ([`docs/measurements/roblox-inspector.md`](../measurements/roblox-inspector.md)).
- Reviews: Claude-only interim review (10 defects), fixed. Codex cross-provider review PENDING
  (backlog item 6).

## Contributing

See [`CONTRIBUTING.md`](../../CONTRIBUTING.md). Licence: MIT (see `LICENSE` at the repository root) and `THIRD_PARTY_NOTICES.md`.
