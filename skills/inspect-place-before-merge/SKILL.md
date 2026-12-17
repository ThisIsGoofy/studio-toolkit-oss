---
name: inspect-place-before-merge
description: Compare two Roblox place or model files (.rbxl, .rbxlx, .rbxm, .rbxmx) with the Roblox Inspector before a merge or a save, and flag new heavy content (parts, particle emitters, lights, unanchored parts, bounds growth) and asset ids nobody expected. Use when a branch changes a place file, before accepting a saved place from another agent, and when someone says "I only changed the lobby".
---

# Inspect a place before merge

A place file is a binary blob in a diff. This skill turns it into reviewable facts: what was
added, which asset ids are new, and how far the world grew, read offline without Studio.

## What counts as proof

| Proof | Not proof |
|---|---|
| Inspector `stats`, `assets` and `bounds` JSON for **both** files, and the `place_diff.py` verdict | "I only touched one model" |
| Every new asset id either on the reviewed allow list or flagged | An asset id that "looks like ours" |
| A complete comparison (`CLEAN` or `FLAGGED`, not `INCOMPLETE`) | A run with `--limit`, read failures or a missing result |

`CLEAN` means nothing crossed the limits. It does not mean the place plays well, loads fast
or that the assets are safe or owned by the studio.

## Steps

Run in bash (e.g. Git Bash on Windows) from your project's root; Windows PowerShell 5.1 is not
supported for these command sequences. `${CLAUDE_SKILL_DIR}` is this skill's folder, `$TIG_TOOLKIT`
the toolkit checkout (see the toolkit's skills/README.md). Lune is `"${TIG_LUNE:-lune}"` (`TIG_LUNE`, else `lune`
on PATH). Never pass `--limit` here: a truncated list hides additions.
Quote every path placeholder you fill in (`"out/<run>/a b.json"`): a path with a space or a
shell character must stay one argument.

1. Make the run folders, then put both files in them as `out/<run>/base.rbxl` and
   `out/<run>/head.rbxl` (e.g. the merge base via `git show <base>:<path>`, and the branch tip):
   ```bash
   mkdir -p out/<run>/base out/<run>/head
   ```
2. Inspect each file:
   ```bash
   "${TIG_LUNE:-lune}" run "$TIG_TOOLKIT/lune/roblox-inspector/inspect.luau" stats out/<run>/base.rbxl --json > out/<run>/base/stats.json
   "${TIG_LUNE:-lune}" run "$TIG_TOOLKIT/lune/roblox-inspector/inspect.luau" assets out/<run>/base.rbxl --json > out/<run>/base/assets.json
   "${TIG_LUNE:-lune}" run "$TIG_TOOLKIT/lune/roblox-inspector/inspect.luau" bounds out/<run>/base.rbxl --json > out/<run>/base/bounds.json
   "${TIG_LUNE:-lune}" run "$TIG_TOOLKIT/lune/roblox-inspector/inspect.luau" stats out/<run>/head.rbxl --json > out/<run>/head/stats.json
   "${TIG_LUNE:-lune}" run "$TIG_TOOLKIT/lune/roblox-inspector/inspect.luau" assets out/<run>/head.rbxl --json > out/<run>/head/assets.json
   "${TIG_LUNE:-lune}" run "$TIG_TOOLKIT/lune/roblox-inspector/inspect.luau" bounds out/<run>/head.rbxl --json > out/<run>/head/bounds.json
   ```
3. Diff them (`<allow.txt>`: asset ids the change is meant to add, one per line, `#` why):
   ```bash
   python "${CLAUDE_SKILL_DIR}/scripts/place_diff.py" --base-dir out/<run>/base --head-dir out/<run>/head --allow-assets <allow.txt> --json > out/<run>/place-diff.json
   ```
   Limits: `--max-growth parts_total=1000` (repeatable; an unknown count name is refused) and
   `--max-bounds-growth 64` (studs). The defaults are studio starting points (TARGET), not
   Roblox limits; say when you change them and why. Exit 0 `CLEAN`, 3 `INCOMPLETE`,
   7 `FLAGGED`, 2 bad arguments or `MISMATCHED_INPUTS` (one folder mixes results of different
   places: rebuild all three from one file).
4. For each flag, look closer, for example at the new content's paths:
   ```bash
   "${TIG_LUNE:-lune}" run "$TIG_TOOLKIT/lune/roblox-inspector/inspect.luau" tree out/<run>/head.rbxl --path Workspace.<Model> --json
   ```
5. Record it. The files were read, not played, so the label is `SIMULATED`; pick the device
   class of the machine that ran it:
   ```bash
   tig-evidence new --claim "<head> vs <base>: <verdict>; new asset ids <ids>; parts <+n>" --kind observation --status verified --label SIMULATED --device-class <ci|desktop> --root . --artifact out/<run>/place-diff.json --artifact out/<run>/head/assets.json --artifact out/<run>/head/stats.json --out out/<run>/place-record.json
   ```
   A claim about how it plays needs Studio and another skill.

## Flags

| Flag | Meaning | What to do |
|---|---|---|
| `UNEXPECTED_ASSET` | new asset id, not on the allow list | find who added it and why; check the creator and that it is kid-friendly (no music, sound effects only) |
| `NEW_UNPARSED_ASSET_URI` | a new non-Roblox or unknown URI | treat as unexpected; built-in `rbxasset://` content is only listed |
| `NEW_HEAVY_FLAG` | an inspector threshold crossed in head only | name the content; confirm it is intended |
| `COUNT_GROWTH` | a count grew past its limit | ask for the reason, or split the change |
| `BOUNDS_GROWTH` | the world grew past the limit on an axis | check for a part flung far away |
| `NEW_EXTENT` | base had no part geometry, head has some | growth cannot be measured: review the head's bounds |

## Failure modes, reported honestly

- Lune missing or a file unreadable (exit 2): no comparison; say so.
- `UNSET_PROPERTY` notices are expected (Lune's Content migration); `PROPERTY_READ_FAILED`
  and `UNKNOWN_CLASS` make the diff `INCOMPLETE`, because properties were not scanned.
- Non-finite geometry: `bounds` is partial (exit 3), so the diff is `INCOMPLETE`.
- No triangle counts: the inspector cannot see mesh complexity. Say "not measured".
- Ids only: the tool never downloads assets, so it cannot tell what an id contains.

## Out of scope

Script review (use a code review), performance in the engine, asset ownership or moderation,
terrain voxels, attributes and tags. Dry run on generated places (needs Lune):
`python "$TIG_TOOLKIT/skills/inspect-place-before-merge/examples/dry_run.py"`.
