# Roblox Inspector (Stream F, v0)

Inspects Roblox place and model files (`.rbxl`, `.rbxlx`, `.rbxm`, `.rbxmx`) **without Studio**, for CI and for agents. It reads the file with Lune's `roblox` library and prints a short text report or one JSON object. It never runs scripts, never prints script source unless asked (`--show-source`), never writes to the input and makes no network requests.

Spec: `specs/roblox-inspector.md`. Contracts: `docs/contracts/CONTRACTS.md`.

## Install

You need [Lune](https://lune-org.github.io/docs) (tested with 0.10.5). Nothing else is needed. Lune is located at run time and is not bundled.

## Usage

```
lune run lune/roblox-inspector/inspect.luau <command> <file> [options]
```

| Command | What it reports |
|---|---|
| `tree` | Flat pre-order list of `{name, class, path, path_elided, depth, children_count}`, depth-limited (`--max-depth`, default 6) |
| `assets` | Every asset reference, deduplicated by id: `{id, uri, kind, kinds, property, instance_path, reference_count, references[], references_truncated}` |
| `bounds` | Rotation-aware axis-aligned boxes per BasePart, per Model / Folder (union of descendant parts), per root, and overall |
| `gui` | ScreenGui / SurfaceGui / BillboardGui trees: class, Position, Size (scale + offset), AnchorPoint, Visible, ZIndex, LayoutOrder, UI modifier children (name and class) |
| `stats` | Counts by class family, heuristic flags with their thresholds, triangle hint |
| `scripts` | Name, class, path, Enabled/Disabled, source length. Source text only with `--show-source` |

Options:

| Option | Meaning |
|---|---|
| `--path P` | Start at this instance. Dot-separated. A `.` inside a name is written `\.`, a `\` is written `\\`, and an empty name is the whole segment `\e`. Paths printed by the tool use the same form, so they can be pasted back (unless shortened, see `--max-path-length`). Same-named siblings are all searched; if more than one instance matches the whole path, the first in file order is used and `AMBIGUOUS_PATH` gives the count |
| `--json` | Exactly one JSON object on stdout |
| `--max-depth N` | `tree` depth (0 = the start instance only) |
| `--limit N` | List at most N items in every list of the output (tree nodes, assets and each asset's references, part boxes, containers, roots, guis and gui objects, scripts). The result says `truncated: true` and a `LIMIT_REACHED` warning is added; the status stays `ok` and the exit 0 (an output cap, not a resource limit); counts still cover everything |
| `--max-path-length N` | Printed paths longer than N bytes (default 1024) are shortened: the longest prefix that fits, a whole segment `\~K` (K segments omitted), then the last 2 segments; `path_elided` says so in `tree`. This keeps output linear on very deep files. `--path` refuses shortened paths. `0` = never shorten |
| `--show-source` | `scripts` only: include source text |
| `--threshold K=V` | `stats` only: override a flag threshold (repeatable) |
| `--no-hash` | Skip the input sha256 (`input.sha256` is `null`) |
| `--fail-empty` | Exit 5 when the result is `empty` |
| `-h`, `--help` | Usage on stdout, exit 0. With `--json`: one `{"schema": "tig.help/v0", "tool", "tool_version", "commands", "usage"}` object |
| `--` | End of options: later arguments are positional (for a file name starting with `-`) |

Boolean flags take no value: `--json=1` is `ARGUMENT_INVALID`.

Paths start at the file root. In a place, the first segment is a service (`Workspace.Map.Tower`). In a model, it is a top-level instance's name.

## JSON output

Envelope (`schema: "tig.inspect-result/v0"`, following CONTRACTS section 2):

```
{"schema", "tool": "roblox-inspector", "tool_version", "command",
 "status": "ok" | "empty" | "partial", "input": {"path", "size", "sha256", "kind", "encoding"},
 "params", "warnings": [...], "result": {...}}
```

- `input.kind` is `place` or `model`. `input.encoding` is `binary` or `xml`.
- Warnings are grouped: `{code, severity, message, count, paths (first 20), paths_truncated, ...}`. `severity` is `info` for `UNSET_PROPERTY` (a property with no stored value: "missing default value"; adds `class` and `property`) and `warning` for the rest: `PROPERTY_READ_FAILED` (any other read failure; adds `class` and `property`), `AMBIGUOUS_PATH` (adds `matches`), `NON_FINITE_GEOMETRY`, `UNKNOWN_CLASS` (adds `class`), `UNEXPECTED_VALUE_TYPE`, `UNKNOWN_THRESHOLD` and `LIMIT_REACHED`. Text mode prints warnings to stderr and sums info notices in one line.
- Every documented field is always present; a field with no value is an explicit `null` (for example `input.sha256` with `--no-hash`, `params.path`, `triangle_hint.value`, an empty box's `min`/`max`/`size`, a ModuleScript's `enabled`/`disabled`, an unparsed asset's `id`).
- Object keys are sorted. Numbers keep full precision. NaN and infinity are written as `null`.
- `status: "partial"` (exit 3): `bounds` skipped parts with non-finite geometry.
- `status: "empty"`: `bounds` found no parts, or `assets`, `gui` or `scripts` found nothing. The result still says what was examined.

Errors use `tig.error/v0` with exit 2: `INPUT_NOT_FOUND` and `INPUT_UNREADABLE` (message starts "cannot read"), `INPUT_NOT_A_FILE`, `INPUT_UNSUPPORTED` (wrong extension, bad header, corrupt or truncated file), and `ARGUMENT_INVALID`. A missing `--path` segment gives "no child named 'X' under 'A.B'" and `details.missing_segment`. An unexpected failure is exit 1 (`INTERNAL`): a traceback goes to stderr and the error object to stdout. There is no JSON Schema file for `tig.inspect-result/v0` yet.

### Per command

- **assets**: the scanned properties are every property whose reflection datatype is `ContentId`, `Content` or `Font`, on the class and its superclasses, plus an allowlist of properties that hold asset ids as numbers or id lists (`src/commands/assets.luau`):
  - `HumanoidDescription`: the 8 `*Animation` ids (kind animation); `Face`, `Head`, `Torso`, `LeftArm`, `RightArm`, `LeftLeg`, `RightLeg`, `GraphicTShirt`, `Shirt`, `Pants` (kind other); the 8 `*Accessory` comma-separated id strings (kind other, `form: "id_list"`);
  - `AccessoryDescription`, `BodyPartDescription`, `MakeupDescription`: `AssetId` (other);
  - `CharacterMesh`: `MeshId` (mesh), `BaseTextureId`, `OverlayTextureId` (texture);
  - `StarterPlayer.GameSettingsAssetID*` (other); `AvatarAnimationRules.Custom*AnimationId` (animation); `AvatarBodyRules`, `AvatarClothingRules`, `AvatarAccessoryRules` `.Custom*Id` (other);
  - `AudioPlayer.AssetId` (sound).

  A numeric id of 0 or less means "none" and is skipped (`form: "number_property"` otherwise). `Instance.SourceAssetId` is deliberately not scanned (it is on every instance and names where it was inserted from, not a dependency). The tool recognises these id forms:
  - `rbxassetid://N` (`form: "rbxassetid"`);
  - `http(s)://<host>.roblox.com/...?id=N` (`http`), and the same without a scheme, such as `www.roblox.com/asset/?id=N` (`schemeless`);
  - `rbxthumb://type=Asset&id=N&...` (`rbxthumb`); other thumbnail types (Avatar, GameIcon, ...) name user or place ids and stay unparsed;
  - a bare number (`numeric`);
  - `Content` objects with a URI.

  Other URIs (for example `rbxasset://...` or a non-Roblox host) are kept with `id: null` and the `uri`, and their references have `form: "unparsed"`. `Content` objects that point at an object are listed as `<object>`. Kinds come from the property name (mesh, texture, image, sound, animation, font, other), with overrides: `UnionOperation`/`PartOperation.AssetId` is `mesh` (the CSG mesh data asset), `AudioPlayer.Asset` is `sound`; names containing `Emissive` or `Mask` are `texture`. Decals count as `texture`.
- **bounds**: for each part, the 8 corners `p + R·(±Size/2)` use the rotation matrix from `CFrame:GetComponents()`. The tool returns:
  - `bounds` (the start instance, or every root);
  - `roots`;
  - `containers` (every Model or Folder that holds parts; Workspace counts as a Model);
  - `part_boxes` (each part's own box).

  Terrain is excluded (`terrain_excluded`). A part with any non-finite CFrame or Size component is skipped (`parts_skipped`), gets a `NON_FINITE_GEOMETRY` warning and makes the run `partial` (exit 3). `part_boxes_total`, `containers_total` and `roots_total` count every entry when `--limit` shortens the lists.
- **stats**: the default thresholds are `parts` 10000, `particle_emitters` 200, `lights` 100 and `unanchored_top_level_parts` 0. A flag triggers when the value is greater than the threshold. Thresholds are in `src/config.luau` and are echoed in `result.thresholds`, `params.thresholds` and each flag. Top level means the direct children of Workspace, or a model file's root instances. `triangle_hint.value` is filled only if the reflection database has a triangle-count property on MeshPart. Otherwise it is `null` with the reason. In Lune 0.10.5 it is always `null`.
- **scripts**: `enabled` and `disabled` come from `Enabled`, or else from `Disabled`. They are `null` for ModuleScripts. `source_length` is in bytes.

## Robust reads

Every property read goes through `pcall` (`src/read.luau`). A failed read never causes a crash. A "missing default value" failure (the property is simply not stored) becomes an info-level `UNSET_PROPERTY` notice; any other failure becomes a `PROPERTY_READ_FAILED` warning. Both are grouped, with the instance paths.

In Lune 0.10.5, loading a file migrates old `ContentId` properties to their new `Content` counterparts. After that:

- reading `Sound.SoundId`, `MeshPart.MeshId`, `MeshPart.TextureID`, `Decal.Texture` or `Animation.AnimationId` fails with "missing default value";
- the asset id is still found through `AudioContent`, `MeshContent`, `TextureContent` or `AnimationContent`.

These `UNSET_PROPERTY` notices are expected on real files. They are not data loss.

XML files may start with a UTF-8 BOM, whitespace, an `<?xml ...?>` declaration or comments: these are stripped before parsing (Lune only accepts a document that starts with `<roblox`); hash and size use the original bytes.

## Tests

```
TIG_LUNE=<path to lune> lune run lune/roblox-inspector/tests/run_all.luau [name-filter]
```

Run it from the repository root or from this folder. Each test builds its fixtures with the Lune `roblox` library into `tests/_generated/`, which is git-ignored. The ground truth comes from the fixture definitions in each test. The tests call the CLI as a subprocess. `tests/perf/gen_perf.luau` builds the 50,000-part place, and `tests/perf/measure_win.py` measures time and peak memory on Windows.

## Limits and accuracy

- **Bounds accuracy:** within 1e-3 studs of an independent half-extent computation from angle-built rotation matrices (test `bounds_rotated`, VERIFIED). Lune stores CFrame components as 32-bit floats.
- **Speed and memory:** see `docs/measurements/roblox-inspector.md`. On the 50,000-part binary place, every command finishes in under 2.1 s, and peak working set is 282–356 MB (VERIFIED, Windows, after the review fixes). Memory scales with the file's size and instance count, because Lune loads the whole file into memory. There is no streaming mode. (CONTRACTS §6's 300 MB target applies to video only.)
- **Duplicate names:** duplicate sibling names give identical paths. `--path` searches all of them and picks the first full match in file order; `AMBIGUOUS_PATH` when several match.
- **Unknown classes:** classes missing from the installed reflection database load as instances of that class name; `assets` reports `UNKNOWN_CLASS` and cannot scan their properties (Lune gives no property list for them). Tested with a hand-written `.rbxlx`.
- **Lune serialization quirks** (affect fixtures, not inspection): the binary writer drops `HumanoidDescription.*Accessory` strings (the XML writer keeps them), and `AudioPlayer.AssetId` did not survive a binary round trip.
- **Not reported:** the tool does not report mesh triangle counts, union geometry, terrain voxels, attributes or tags.

## What it does not do

- It does not execute scripts.
- It does not download or resolve assets.
- It does not open Studio.
- It does not write files: there is no `--out` in v0.
- It does not edit the input.
