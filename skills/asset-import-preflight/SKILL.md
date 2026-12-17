---
name: asset-import-preflight
description: Check a 3D model or texture (GLB, glTF, OBJ, FBX, PNG, JPEG) offline against Roblox import limits with tig-asset check before anyone imports or uploads it, and say for each finding whether the limit is REPORTED by Roblox docs, INFERRED by us or VERIFIED by our own import. Use when a new or regenerated asset arrives, before a Studio import or Open Cloud upload, and when someone says "the model is import-ready".
---

# Asset import preflight

Catch the triangle, texture-size, skinning and format problems before an import, and be exact
about how sure we are of each limit.

## What counts as proof

| Proof | Not proof |
|---|---|
| `tig-asset check --json` for the exact file, every rule with `result`, `label`, `measured` and `threshold` | "It opened in Blender", "the generator said Roblox-ready" |
| A clean preflight, reported as "passes the offline rules", nothing more | A clean preflight reported as "imports fine": only a Studio import shows that |
| A Studio import, recorded with what happened | A rule marked `not_inspected` counted as a pass |

Labels on the rules: **REPORTED** = from create.roblox.com docs (URL and date in the rules
file); **INFERRED** = our reasoning; **VERIFIED** = our own import experiment (v0 has none).

## Steps

Run in bash (e.g. Git Bash on Windows) from your project's root; Windows PowerShell 5.1 is not
supported for these command sequences. `${CLAUDE_SKILL_DIR}` is this skill's folder and
`$TIG_TOOLKIT` the toolkit checkout (both: the toolkit's skills/README.md). `<run>` names this
run's folder. Nothing to install: the toolkit runs from source through `tig.py` (a Python with
numpy). Installed (`pip install -e "$TIG_TOOLKIT/python/asset-readiness" -e "$TIG_TOOLKIT/python/evidence"`),
`tig-asset` and `tig-evidence` are the same commands (`tig-evidence new` = `tig.py evidence new`).
Quote every path placeholder you fill in (`"out/<run>/a b.json"`): a path with a space or a
shell character must stay one argument.

1. Make the run folder; see the rules, their labels and sources:
   ```bash
   mkdir -p out/<run>
   python "$TIG_TOOLKIT/tig.py" asset rules --json > out/<run>/rules.json
   ```
2. Check the files (several at once is fine):
   ```bash
   python "$TIG_TOOLKIT/tig.py" asset check <model.glb> <texture.png> --json > out/<run>/preflight.json
   ```
   Exit 0 nothing failed; 3 an `error` rule failed (the result is complete); 2 a file is
   unreadable, corrupt or unsafe (the error names it; the others are in
   `details.partial_result`).
3. Turn it into an action list:
   ```bash
   python "${CLAUDE_SKILL_DIR}/scripts/preflight_summary.py" out/<run>/preflight.json
   ```
   Exit 0 `READY_FOR_IMPORT_TEST`, 3 `NOT_FULLY_INSPECTED` (also when the result is not whole:
   no files, no rules, an unknown result) or `CUSTOM_RULES` (a custom `--rules` file: never READY
   unless you pass `--accept-custom-rules` and say so), 7 `FIX_FIRST`, 2 unreadable.
4. Act by label:
   - `fail` + REPORTED: fix the asset (decimate, resize to 4096 or less, cut influences to 4).
   - `fail`/`warn` + INFERRED: fix it, or settle it with an attended import
     (toolkit `python/asset-readiness/experiments/RUNBOOK.md`) and record the outcome.
   - `warn` + REPORTED: fix, or write down why it is acceptable for this asset.
   - `not_inspected` (FBX content, a missing image): only a Studio import can check it.
5. Record the preflight (files read, nothing imported: `SIMULATED`, with the device class of
   the machine that ran it), and keep the import claim open until someone imports it:
   ```bash
   python "$TIG_TOOLKIT/tig.py" evidence new --claim "<file> <passes|fails> offline preflight (rules v0): <rule ids>" --kind test-run --status verified --label SIMULATED --device-class <desktop|ci> --root . --artifact out/<run>/preflight.json --artifact out/<run>/rules.json --artifact <model.glb> --out out/<run>/preflight-record.json
   python "$TIG_TOOLKIT/tig.py" evidence new --claim "<file> imports in Studio as expected" --kind observation --status experimental --label NOT_TESTED --device-class none --root . --out out/<run>/import-record.json
   ```
   After an attended import, record it with `--status verified --label PLAYED
   --device-class desktop --kind observation` and the import screenshot or Output as artifacts
   (CONTRACTS section 9: the v0 way to record an import observation).

## Failure modes, reported honestly

- Exit 2 on one file: that file was not checked at all; say which and why (`reason`).
- `EXTENSION_MISMATCH` warning: the content is another format; rename or re-export.
- FBX: header only. Every content rule is `not_inspected`; prefer GLB, or import to check.
- Draco or meshopt compressed glTF, KTX2 or WebP images: not decoded; rules that need them
  are not inspected.
- The 1024 vs 4096 texture statement on the Roblox page conflicts: both are reported (error at
  4096, info at 1024) until an import settles it. Quote both.
- Bounds use bind pose for skinned meshes; scale is in file units.

## Out of scope

Art quality and style, kid-friendliness of the content (a person checks it), uploading or
importing (needs the owner's yes for anything public), and performance in game. Dry run on
generated assets, run as a copy in a throwaway project with nothing installed:
`python "$TIG_TOOLKIT/skills/asset-import-preflight/examples/dry_run.py"`.
