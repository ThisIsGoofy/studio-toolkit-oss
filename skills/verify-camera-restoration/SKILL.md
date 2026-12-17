---
name: verify-camera-restoration
description: Prove the player's camera is restored after every end path of a cutscene, intro or boss reveal that takes the camera (complete, skip, preempt, busy, timeout, respawn, camera replaced, GUI closed or removed, double acquire, destroyed), using the CameraLease offline tests and the runtime kit's end-path matrix. Use when camera code changes, when someone says "the camera comes back fine", or before calling a camera sequence done.
---

# Verify camera restoration

A camera that comes back after the happy path but not after a skip or a respawn is the usual
bug. This skill demands a result for **every** end path, from the CameraLease kit.

## What counts as proof

| Proof | Not proof |
|---|---|
| The runtime kit's matrix from a Studio Play session: every case of its kit version PASS (11 for kit 0.2.0, 18 for kit 0.3.0), `_done` seen, checked by `matrix_check.py` | "I pressed Play and the camera looked fine" |
| The offline suite (`run_all.luau`): proves the module's logic on a fake engine, labelled `SIMULATED` | The offline suite presented as engine behaviour |
| A FAIL row with its `problems=` text (report it as a result) | A matrix with missing cases, or a log cut before `_done` |

## Steps

Run in bash (e.g. Git Bash on Windows) from your project's root; Windows PowerShell 5.1 is not
supported for these command sequences. `${CLAUDE_SKILL_DIR}` is this skill's folder, `$TIG_TOOLKIT`
the toolkit checkout (see the toolkit's skills/README.md). Steps that work inside the kit use a subshell
`( cd "$TIG_TOOLKIT/luau/camera-lease" && ... )`, so the next step starts from your root again. Lune is
`"${TIG_LUNE:-lune}"` (`TIG_LUNE`, else `lune` on PATH). `<run>` names this run's folder.
Quote every path placeholder you fill in (`"out/<run>/a b.json"`): a path with a space or a
shell character must stay one argument.

1. Offline suite (fast, every change; with `TIG_LUNE` set the place-builder tests run too):
   ```bash
   mkdir -p out/<run>
   ( cd "$TIG_TOOLKIT/luau/camera-lease" && "${TIG_LUNE:-lune}" run tests/run_all.luau ) > out/<run>/offline-suite.txt
   ```
   Expect exit 0 and `N passed, 0 failed` in that file.
2. Build the runtime kit place (a **new** place holding only the kit). It lands in
   `$TIG_TOOLKIT/luau/camera-lease/out/<place-name>.rbxl` (git-ignored there):
   ```bash
   ( cd "$TIG_TOOLKIT/luau/camera-lease" && "${TIG_LUNE:-lune}" run kit/build_place.luau out/<place-name>.rbxl )
   ```
3. Attended Studio session (toolkit `luau/camera-lease/RUNBOOK.md`): open the place, press Play, wait
   for `CLEASE|_done`, save the Output text to `out/<run>/camera-output.txt`. For phone layouts
   repeat in the Studio device emulator in another `<run>`; never mix sessions in one file.
4. Parse and check the matrix. Pick the source and label for THIS run (exit 7 when the log
   does not back them, e.g. an offline `lune-offline` session offered as `studio`):
   ```bash
   python "$TIG_TOOLKIT/luau/camera-lease/parser/clease_parse.py" out/<run>/camera-output.txt --json --out out/<run>/camera-matrix.json
   python "${CLAUDE_SKILL_DIR}/scripts/matrix_check.py" out/<run>/camera-matrix.json --log out/<run>/camera-output.txt --source <studio|emulator|device|offline> --label <PLAYED|EMULATOR|SIMULATED>
   ```
   Exit 0 only when every case of the kit version PASSES (18 for kit 0.3.0), 3 when incomplete, 7 when a case FAILED or the origin
   contradicts the label. Logs can be edited: this catches mislabelling, not forgery.
5. Record the evidence:
   ```bash
   tig-evidence new --claim "Camera restored on every CameraLease kit end path, <where>, <place/build>" --kind test-run --status verified --label <PLAYED|EMULATOR|SIMULATED> --device-class <desktop|emulator|physical|ci> --root . --artifact out/<run>/camera-matrix.json --artifact out/<run>/camera-output.txt --out out/<run>/camera-record.json
   tig-evidence verify out/<run>/camera-record.json --root . --check-build
   ```
   `verify` exits 3 (`claim_verified: null`): it proves the files are unchanged, not that the
   camera came back. The matrix is the evidence; the record pins it to a build.

## Evidence labels (the operator picks per run)

| Run | `--source` | `--label` | `--device-class` |
|---|---|---|---|
| Studio Play on the PC | `studio` | `PLAYED` | `desktop` |
| Studio device emulator | `emulator` | `EMULATOR` | `emulator` |
| Real phone (a test place the owner agreed to publish) | `device` | `PLAYED` | `physical` |
| Offline suite or `emit_kit_sample.luau` (fake engine) | `offline` | `SIMULATED` | `ci` or `desktop` |
| Kit prepared, not played | none | `NOT_TESTED` (`--status experimental`) | `none` |

## Failure modes, reported honestly

- Lune missing: nothing ran. Say "not run", never "passed".
- `respawn` FAIL with "respawn never happened": the kit's server script is missing or the
  character never reloaded. It is a FAIL until a rerun passes.
- Missing `_done` or missing cases: Output was throttled, cut or the session stopped early;
  `INCOMPLETE`, rerun.
- A game camera script writing after the one re-assert frame wins (the kit's `f10` check
  fails): report it; the module restores once, by design.
- Two copies of the module (a cloned ModuleScript) do not coordinate (`module_rerequire`).
- Parser line prefixes for Studio logs are INFERRED; an unanchored line makes the parse
  `partial` (exit 3 from `matrix_check.py`).

## Out of scope

Camera feel or framing (a human judges it), server-side camera logic, game code that bypasses
CameraLease, and performance. A dry run on the fake engine (needs Lune):
`python "$TIG_TOOLKIT/skills/verify-camera-restoration/examples/dry_run.py"`.
