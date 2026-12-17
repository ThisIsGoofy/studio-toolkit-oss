# Motion Specs (`tig-motion` + `Motion.luau`): named UI motions, played and checked

**Status:** Verified in Studio desktop (one run of the fix). Implemented and offline-tested. **Desktop Roblox Studio check kit run twice:** the
first run (4 PASS, 2 FAIL) found a real defect in chained same-property steps; the fixed module
(Motion 0.1.0) then passed **6 of 6** cases in Studio. One run of the fix only; emulator, phones
and 30 fps not measured. Codex cross-provider review PENDING. Package READMEs:
[`python/motion-specs/README.md`](../../python/motion-specs/README.md) (token files, CLI, conform)
and [`luau/motion-specs/README.md`](../../luau/motion-specs/README.md) (the Luau player, the kit);
session steps: [`luau/motion-specs/RUNBOOK.md`](../../luau/motion-specs/RUNBOOK.md).

## Problem solved

UI motion is usually tuned by hand in scattered tween calls, so "make the panel open like the
spec" has nothing to check against. Motion Specs describes motions as named tokens
(`button.press`, `panel.open`) in a `*.motion.json` file, compiles them to plain Luau data that
`Motion.luau` plays with TweenService, and checks a TweenTrace recording against the spec
(`tig-motion conform`).

## Features (what exists)

- `tig-motion validate` (every error in one pass: unknown or cyclic token references, bad enums,
  type mismatches, overlapping steps, missing tolerances), `compile` (byte-identical
  `MotionTokens.luau`), `diff` (token and motion changes, with the motions each token affects),
  `conform` (verdict per step against a TweenTrace dump: start/end error, value error, stalls;
  never PASS without data).
- `Motion.luau`: `Motion.new(tokens)`, `motion:play(name, guiObject, {trace = recorder})`,
  handles with `finished(state)` and `cancel()`; validates everything before changing anything;
  supersedes its own overlapping handles; chained same-property steps are played only after the
  earlier step ends.
- A blank-place Studio check kit with six engine cases.

## Quick start (run 2026-12-16 on commit `eb4cd94`, Python 3.12.16)

From the repository root, with a copy of `python/motion-specs/examples/studio-ui.motion.json`:

```text
$ python tig.py motion validate studio-ui.motion.json
OK studio-ui.motion.json: 6 motion(s), 19 token(s)
$ python tig.py motion compile studio-ui.motion.json --out motion-out
wrote motion-out\MotionTokens.luau (4392 bytes, 6 motion(s))
# v2.motion.json: the same file with "duration.base" changed from 0.24 to 0.3
$ python tig.py motion diff studio-ui.motion.json v2.motion.json
~ token duration.base: 0.24 -> 0.3 (affects list.items_in, panel.open, toast.in, toast.out)
~ motion list.items_in: /steps/0/duration 0.24 -> 0.3; /steps/1/duration 0.24 -> 0.3
~ motion panel.open: /steps/0/duration 0.24 -> 0.3
...
```

`conform` needs a TweenTrace recording; `python demos/roblox/motion-conformance/run.py` builds
three synthetic dumps (correct, 60 ms late, wrong easing) and shows the verdicts.

## Runtime evidence (desktop Studio 0.751, 2026-12-16)

- **First run** (new blank place, Motion 0.0.0): 4 PASS, 2 FAIL. Confirmed in the engine: a plain
  tween started mid-step cancels Motion's step (handle ends `interrupted`); a delayed tween reads
  its start value when its delay ends; two Motion instances on one property: first `interrupted`,
  second `completed`.
- **Defect found:** the untouched two-step `button.press` ended `interrupted` and its Size never
  changed: the press animation never showed. Motion played every step at once with `DelayTime`,
  and in the engine a delayed tween on the same property cancels the earlier one when it is
  **played**, not when its delay ends. Every same-property multi-step motion was affected; the
  offline fake engine had modelled the conflict at delay end, so offline tests missed it.
- **Fix confirmed** (Motion 0.1.0, new place): **6 PASS, 0 FAIL**. `chain_completion` completed at
  0.207 s against 0.200 s specified (+7 ms, tolerance 20 ms), press visible (Size x from 200 down to
  196 and back); `tween_conflict_chain`: step 1 cancelled, step 2 completed, handle `interrupted`.

## Architecture

Python package `motion_specs` (`spec.py`, `properties.py`, `compile.py`, `diff.py`, `conform.py`,
`easing.py`, `analyzer_bridge.py` which loads the TweenTrace analyzer from an installed package,
`TIG_TWEENTRACE_ANALYZER`, or this repository); Luau runtime `luau/motion-specs/src/Motion.luau`
with a TweenService adapter (other libraries plug in through the adapter interface).

## Compatibility

Python >= 3.12 (validate/compile/diff: standard library; conform: numpy via the TweenTrace
analyzer); tested 3.12.16. Luau tests on Lune 0.10.5. Studio 0.751 desktop on Windows 11. See
[`docs/release/COMPATIBILITY.md`](../release/COMPATIBILITY.md).

## Security boundaries

- No network access. Inputs are size-capped (64 MiB spec, 512 MiB dump, exit 6); compile never
  overwrites without `--overwrite`.
- `conform` inherits TweenTrace's trust limits: the dump is unauthenticated and the device class is
  self-reported.
- The Studio kit makes no HTTP requests (`HttpService` only for `GenerateGUID`).

## Known limitations

- One Studio run of the fix; the chained-step scheduler's latency is frame-quantised and was not
  measured at 30 fps or on phones.
- Roblox does not publish its easing formulas: Back, Elastic and Exponential constants are
  INFERRED (`EASING_INFERRED` warning); Elastic InOut is not tested.
- No repeating or reversing tweens in v0; no JSON Schema file for `tig.motion-result/v0`.
- All limits: [`docs/release/KNOWN_LIMITATIONS.md`](../release/KNOWN_LIMITATIONS.md).

## Test evidence

- `python/motion-specs`: 141 passed, 1 skipped (Elastic InOut: published variants differ, not a conformance claim) (pytest, 2026-12-16, commit `eb4cd94`,
  `TIG_LUNE` set).
- Lune `luau/motion-specs` `tests/run_all.luau`: 19 passed, 0 failed; kit tests
  `tests/test_kit.luau`: 22 passed, 0 failed, 0 skipped.
- Reviews: Claude-only interim review (9 defects), fixed. Codex cross-provider review PENDING
  (backlog item 10).

## Contributing

See [`CONTRIBUTING.md`](../../CONTRIBUTING.md). Licence: MIT (see `LICENSE` at the repository root) and `THIRD_PARTY_NOTICES.md`.
