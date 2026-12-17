# RUNBOOK: motion-specs Studio check (owner-attended)

**Status:** run twice in desktop Studio 0.751 (2026-12-16): session `d784fb8e` (Motion 0.0.0)
4 PASS, 2 FAIL, a real chained-step defect; session `525bbc77` (Motion 0.1.0, the fix) 6 PASS,
0 FAIL. The builder, the case logic (against a simulated engine) and the parser are also tested
offline. Emulator and phones not run. Steps marked *(verify)* are Studio UI details to
check on screen.

**Owner time:** one key press (F5), then Shift+F5. The cases take about 5 s after Play; with
Studio's start-up, about 1 minute in all.

## What it checks

`src/Motion.luau` relies on TweenService behaviour that no offline test can show (README:
"Not run in the engine", "Studio check still to do"). Each case prints one machine line:

| Case | Question | PASS when |
|---|---|---|
| `tween_conflict` | A plain TweenService tween on `Size` starts mid-way through a Motion step (`kit.grow`, 0.6 s). | the step tween's `PlaybackState` is `Cancelled` and its `Completed` fired `Cancelled`; `handle:finished` fired `interrupted`; the final `Size` equals the plain tween's goal exactly |
| `delayed_start_value` | A tween with a 0.2 s delay; other code writes the property during the delay. Does the tween start from the value at `Play()` or at the end of the delay? | the answer is `delay_end` (what Motion's chained steps assume). The answer is printed either way on the case's INFO line (`observed=play|delay_end|mixed|unclear`) |
| `two_motion_instances` | Two `Motion.new` objects play on the same `Size`; the second starts mid-way. | the first step is `Cancelled`, the first handle ends `interrupted`, the second `completed`, the final `Size` is the second motion's goal |
| `completion` | A normal play of `kit.complete` (Size, BackgroundTransparency, BackgroundColor3; one delayed step). | `completed`, every step tween `Completed`, every end value equal to the spec value exactly (spec values are exact in float32) |
| `chain_completion` | The real `button.press` (shrink 4 px, then a delayed step restores it). | `completed`, both steps `Completed`, final `Size` back to the rest size exactly. `min_x`/`max_x` report the per-frame range |
| `tween_conflict_chain` | `button.press` interrupted by a plain tween during step 1, while step 2 is still in its delay. | step 1 `Cancelled` and the handle `interrupted`. Reported, not judged: `final_owner=plain|motion_step2|other`, meaning who held `Size` at the end (if `motion_step2`, the delayed step started later anyway and took the value back from the plain tween) |

Times in the lines (`plain_at`, `finished_at`, `write_at`, …) are **measured** with `os.clock()`
around waits that resume on a frame, so they carry about a frame of jitter. They are reported,
never asserted. A case FAILs on timing only when the measurement could not be made (for example,
the interrupting tween started after the step had already ended); its problem text then starts
with `timing:` and the fix is to run again, not to change the module.

The kit is client-only: Frames in its own ScreenGuis in PlayerGui, one LocalScript, three
ModuleScripts. No server script, remotes, DataStore, HTTP requests, Marketplace, Teleport, sounds,
publishing or `loadstring`.

## Rules

- Open **only the newly built place** `luau/motion-specs/out/motion-specs-kit.rbxl`. Never open,
  copy into or test in an existing game or place.
- Do not publish anything.

## 1. Build the place (a helper, 1 minute)

From `luau/motion-specs/` (Lune 0.10.5; set `TIG_LUNE` to the Lune binary for the builder tests):

```
lune run tests/run_all.luau                                    # Motion's own tests: "N passed, 0 failed"
lune run tests/test_kit.luau                                   # the kit's tests:    "N passed, 0 failed"
python -m unittest kit/test_parse_kit.py                       # the parser's tests
lune run kit/build_place.luau out/motion-specs-kit.rbxl --overwrite
```

The builder prints the file's SHA-256; note it. It refuses any output other than
`out/<name>.rbxl`, refuses to write through a symlink or junction (for `out/` or the file), and
refuses a `kit/MotionTokens.luau` that was not compiled from the current `kit/kit.motion.json`.
After editing `kit/kit.motion.json`, recompile from `python/motion-specs/`:
`tig-motion compile ../../luau/motion-specs/kit/kit.motion.json --out ../../luau/motion-specs/kit --overwrite`.

## 2. The owner's part

1. Open Roblox Studio, then **File > Open from File…** *(verify)* and pick
   `luau/motion-specs/out/motion-specs-kit.rbxl`. Open nothing else.
2. Press **Play (F5)**. Not **Run** (F8): Run has no player, so the LocalScript would not start.
   Leave the mouse and keyboard alone. Blue boxes appear and move in the middle of the screen for
   a few seconds.
3. Wait for the Output line
   `MotionSpecsKit: session <id> finished: N passed, M failed`. The Output window does not need
   to be open; the parser reads Studio's log.
4. Press **Stop (Shift+F5)**.

## 3. Parse the newest Studio log

Studio 0.751 writes each `print` to its log as `<time>,<num>,<hex>,<num> [FLog::CreatorOutput] <text>`
in `%LOCALAPPDATA%\Roblox\logs\*_Studio_*_last.log` (macOS: `~/Library/Logs/Roblox` *(verify)*).
From `luau/motion-specs/`:

```
python kit/parse_kit.py --latest                                         # summary
python kit/parse_kit.py --latest --json --out out/run1.result.json       # JSON evidence
```

(`--logs-dir DIR` picks the newest log from another folder; a saved Output text can be given as a
path instead of `--latest`.) The parser accepts the `[FLog::CreatorOutput]` and `[FLog::Output]`
prefixes and Output timestamps, counts a line printed twice once, and only counts kit lines that
follow the kit's session header (`MSKIT|_start|…`). It reports the LAST session in the log.

| Exit | Status | Meaning / what to do |
|---|---|---|
| 0 | `complete` | header, all six cases and a matching `_done` line. Read `all passed` (`result.all_passed`) and the rows |
| 3 | `partial` | a case or the `_done` line is missing, or counts disagree: the run was stopped early or a newer log was picked. Run again; never edit the log |
| 5 | `empty` | no kit session header in the log: the wrong log (another Studio window), or Play never started the runner |
| 2 | input error | no log found, bad path, or `--out` exists without `--overwrite` |

A FAIL row does not change the exit code. `result.findings.delayed_start_value_read_at` is the
answer to the README's INFERRED note.

Keep together as evidence: the place file's SHA-256, the log file (path and the SHA-256 the parser
prints), the JSON result, the Studio version (the `engine=` field).

## Reading a FAIL

- `tween_conflict` / `two_motion_instances` FAIL with `step tween PlaybackState is Playing` or
  `Completed`: the engine did not cancel the older tween; README's "Tween Conflict" note is wrong
  for this case and Motion's `interrupted` path never runs for tweens from other code.
- `… did not fire within 5 s` with `step_state=Cancelled step_event=none`: the engine cancels the
  step but does not fire `Completed`, so a Motion handle would stay `playing` forever.
- `delayed_start_value` with `observed=play`: chained steps (a later step on the same property
  with a delay, like `button.press` step 2) would start from the value at `play()`, not from the
  previous step's target. The README's INFERRED note must change.
- `chain_completion` FAIL with `reason=interrupted` and `step 1 tween is Cancelled`: on the frame
  where step 1 ends, the engine started step 2 first and the conflict rule cancelled step 1; an
  untouched `button.press` then reports `interrupted`. A real finding about Motion, not a kit bug.

## Files

| Path | What |
|---|---|
| `kit/build_place.luau` | builds the place from an empty DataModel |
| `kit/Runner.client.luau` | the LocalScript: real TweenService env, session header and finished line |
| `kit/RunnerCore.luau` | the cases, written against an `env` (same code in Studio and in Lune) |
| `kit/kit.motion.json`, `kit/MotionTokens.luau` | the kit's motions (`button.press` copied unchanged from `python/motion-specs/examples/studio-ui.motion.json`) and their compiled tokens |
| `kit/parse_kit.py`, `kit/test_parse_kit.py` | the log parser (stdlib only) and its tests |
| `tests/test_kit.luau` | runs `test_kit_core.luau` (cases vs a switchable simulated engine) and `test_kit_place.luau` (builder) |
| `tests/test_kit_fakes.luau`, `tests/test_kit_emit.luau` | the simulated engine and env; a Studio-style log emitter for the parser's end-to-end test |
