# motion-specs (Python): `tig-motion`

UI motion described as **named tokens** (`button.press`, `panel.open`, `toast.in`...) in a
`*.motion.json` file (schema `tig.motion-spec/v0`), compiled to plain Luau data that
`luau/motion-specs/src/Motion.luau` plays, and **checked for conformance** against a TweenTrace
recording. Spec: `specs/motion-specs.md`. Status: an internal stream report (not published).

> `tig-motion conform` has been tested on synthetic dumps and an offline Lune run with a simulated
> tween engine only (see Limits); no conform run on a real Studio recording is recorded yet. The Luau player
> `Motion.luau` was checked in desktop Roblox Studio 0.751 with the blank-place kit on 2026-12-16:
> the first run found a chained-step defect, and the fixed module passed 6 of 6 cases
> (`docs/products/motion-specs.md`). The Limits below predate those runs where they say "unmeasured".

## Install

- Python >= 3.12, standard library only for `validate`, `compile` and `diff`.
- `conform` uses the TweenTrace analyzer's public API (`luau/tweentrace/analyzer`, which needs
  numpy). It is found in this order: an installed `tweentrace_analyzer` package
  (`pip install -e luau/tweentrace/analyzer`); the folder named by `TIG_TWEENTRACE_ANALYZER`;
  this repository's copy, found by walking up from the package to `luau/tweentrace/analyzer`
  (loaded by file location, `sys.path` is not changed). Not found: exit 4 `DEPENDENCY_MISSING`.
- `pip install -e python/motion-specs[dev]`, or run from `python/motion-specs` with
  `PYTHONPATH=src python -m motion_specs ...`, or from the repository root with nothing set:
  `python tig.py motion ...` (the TweenTrace analyzer is put on the path too).
- Tests: `cd python/motion-specs && python -m pytest -q`. `TIG_LUNE=<path to lune>` enables the
  Lune tests (`tests/test_lune.py`); without it they are skipped.

## The token file

```json
{
 "schema": "tig.motion-spec/v0",
 "name": "studio-ui",
 "tokens": {"duration.base": 0.24, "duration.press": "duration.base",
            "ease.out": {"style": "Quad", "direction": "Out"},
            "size.shrink": {"by": {"udim2": [0, -4, 0, -4]}}},
 "motions": {
  "panel.open": {
   "steps": [{"property": "Size", "from": {"udim2": [0,0,0,0]}, "to": {"udim2": [0.5,0,0.4,0]},
              "duration": "duration.base", "ease": "ease.out", "delay": 0},
             {"property": "BackgroundTransparency", "from": 1, "to": 0, "duration": 0.12,
              "ease": "ease.out", "delay": 0.1, "target": "children"}],
   "stagger": {"children": 0.03},
   "tolerance": {"start_ms": 20, "end_ms": 20, "value_px": 1, "value_unit": 0.01}
  }
 }
}
```

- **Values:** a number, `{"udim2": [xs, xo, ys, yo]}`, `{"udim": [s, o]}`, `{"color3": [r, g, b]}`
  (0-1), `{"vector2": [x, y]}`, or (in `to` only) `{"by": <value>}`, added at play time to the value
  the property has when the step starts.
- **References:** wherever a value, duration, delay, easing or stagger is expected, a string is the
  name of a token. A token may be a string too (an alias); chains of any length are followed.
- **Step fields:** `property`, `to`, `duration` (> 0 s), `ease` (`{"style", "direction"}`, Roblox
  `Enum.EasingStyle` / `Enum.EasingDirection` names) are required; `from` (default: the current
  value), `delay` (>= 0, default 0) and `target` (`"self"` default, or `"children"`) are optional.
- **Children:** steps with `target: "children"` play on each GuiObject child, in LayoutOrder, then
  Name order; child *k* (0-based) gets `stagger.children * k` more delay.
- **Same property twice:** steps on one property and target must not overlap in time; only the
  first may set `from`; a later one starts where the previous one ended.
- **Tolerance** (needed by `conform`): `start_ms`, `end_ms`, and `value_px` / `value_unit` /
  `value_deg` for every unit the motion's properties use; optional `stall_frames`.
- **Properties:** the supported tweenable properties and their value types are listed in
  `src/motion_specs/properties.py` (GuiObject, text, image, ScrollingFrame, CanvasGroup, UIScale,
  UICorner, UIPadding, UIListLayout properties).
- Unknown fields are errors; duplicate keys in any object are errors (JSON would keep the last).

Example with six motions: `examples/studio-ui.motion.json`.

## CLI

```
tig-motion validate FILE [--json]
tig-motion compile FILE --out DIR [--overwrite] [--json]
tig-motion conform FILE --motion NAME --dump DUMP [--object NAME] [--child-index K]
                   [--run ID] [--occurrence N] [--offset-rounding MODE]
                   [--fail-empty] [--fail-on-fail] [--json]
tig-motion diff A B [--json]
```

- **validate** lists every error in one pass (JSON Pointer path, code, message): unknown token
  references (`UNKNOWN_TOKEN`, the "unknown ref" code), cycles (`TOKEN_CYCLE`, each once, also
  through `{"by": ...}`). Every token is resolved, used or not, including the token named inside
  a `{"by": "name"}`; invalid enum names, durations <= 0, `from`/`to` type mismatches,
  property / value-type mismatches, out-of-range colours, unknown fields, duplicate keys, missing
  tolerances, overlapping steps. Exit 0, or exit 2 `ARGUMENT_INVALID` with
  `details.errors` (and `details.warnings`).
- **compile** writes `DIR/MotionTokens.luau` (schema `tig.motion-tokens/v0`): every reference
  resolved, motions sorted by name, numbers in shortest round-trip form, `\n` line ends, the
  source's SHA-256 and nothing machine-specific. Byte-identical across runs. Never overwrites
  without `--overwrite` (`OUTPUT_EXISTS`).
- **conform** reads `DUMP`: a `tig.tweentrace-dump/v0` JSON file, or a saved Output / log with
  `TTRACE|` lines (decoded with the analyzer's `split_lines` / `decode_lines`, which refuse missing,
  duplicate or corrupted chunks). The run is the one holding the marker `motion:<NAME>` (or
  `--run`); several candidate runs, for example of different device classes, are refused, never
  merged. Device labels are checked with the analyzer's `analyze_dumps` (a missing or contradicted
  `device_class` is exit 2), and `device_class` is echoed exactly as recorded. See "How conform
  measures" below.
- **diff** compares tokens by definition and resolved value (added / removed / changed, each
  changed token with the motions it `affects`) and motions by their resolved steps (field paths).

**Exit codes** (docs/contracts/CONTRACTS.md §3): 0 ok (including a `FAIL` or `INCOMPLETE` verdict
and `empty`), 1 internal, 2 input/argument errors, 3 partial (the recorder overflowed before the
motion ended), 4 analyzer missing, 5 `NO_DATA` with `--fail-empty`, 6 input over the size cap
(64 MiB spec, 512 MiB dump), 7 a `FAIL` verdict with `--fail-on-fail` (`status: "failed"`; the
Lead extends CONTRACTS §8 for this). Without `--fail-on-fail` a `FAIL` exits 0.

## JSON output

One object per run, the contract §2 envelope with `schema: "tig.motion-result/v0"`,
`tool: "tig-motion"`; errors are `tig.error/v0` objects. No JSON Schema file is published for
`tig.motion-result/v0` yet (the `schemas/` folder is outside this stream's file set); the fields:

- `validate`: `result = {valid, name, motions[], tokens, errors: []}`; `status` `ok` (`empty`
  when the file has no motions).
- `compile`: `result = {output, path, bytes, sha256, motions[]}`.
- `conform`: `status` `ok` (PASS/FAIL/INCOMPLETE), `failed` (FAIL with `--fail-on-fail`),
  `empty` (NO_DATA), `partial` (overflow). `params` echo `offset_rounding` and its source. `result`:
  `motion, device_class, run, object, target, child_index, marks_found, t0, median_dt, overflow,
  overflow_t, tolerance, easing_source, dump_input, verdict, reason, not_judged[], steps[]`. Each step:
  `index, property, target, style, direction, start_expected, end_expected, from, to,
  start_error, end_error, start_error_raw, end_error_raw, value_errors, value_errors_aligned,
  align_shift, offset_rounding, offset_rounding_source, final_value, start_expected_frame_t,
  end_expected_frame_t, end_fitting_duration_errors, stall_frames, stall_start_t, frames_scored, t_resolution,
  covered, checks[] ({name, measured, limit, verdict, reason?}), verdict, reason?` (times in
  seconds, full precision). A step this run did not judge (a `children` step without
  `--child-index`, or a `self` step with it) is listed as `{index, property, target, verdict:
  "NOT_JUDGED", reason}`.
- `diff`: `result = {name, tokens{added, removed, changed}, motions{added, removed, changed},
  change_count, b_input}`; `status` `empty` when nothing changed.

## How conform measures

- **Alignment:** `Motion:play` writes the TweenTrace marker `motion:<name>` before it changes
  anything; its time is `t0`. Step *k* is expected from `t0 + delay (+ stagger * child)` for
  `duration`, from `from` (or the recorded value at the marker, or the previous step's target) to
  `to` (`by` added to that start value).
- **Frames:** every number comes from the dump's own `F` rows; the recorded value carries forward
  between `C` rows (change-only). Rows from the overflow frame on, and frames after the object was
  gone or the next play of the motion, are not used.
- **start_error / end_error:** measured on the frames, exactly: the start is the first frame
  whose value differs from `from`, the end the last frame where the value changed (searched up to
  `max(duration/2, 0.25 s, 3 x end_ms)` past the nominal end, so a slow motion is seen) and the
  final value must equal `to` (else `NEVER_ARRIVED`, FAIL). Each is compared with the same event
  of the expected curve on the same frames, so an exact trace scores 0 and a motion played at
  the wrong duration fails whatever its easing. `*_raw` (vs the nominal start/end) are reported,
  not judged. A step followed by another on the same property hands over at its end: its end is
  judged by the next step's start and by the value errors.
- **UDim offset rounding:** never inferred from the data. The rule (`round`, `round_half_away`,
  `round_half_even`, `floor`, `ceil`, `trunc`) comes from `--offset-rounding`, else the analyzer
  criteria's `offset_rounding` when it names a rule, else the runner's probe in the dump
  (`meta.offset_probe.mode`); `offset_rounding_source` says which. With a rule, the expected curve
  is rounded the same way and compared exactly; whole-pixel data then shows an end only as its
  last pixel step, so the end check also asks which durations (0.5x to 2x) would draw the same
  pixels on these frames: none within `end_ms` -> FAIL; some inside and some outside ->
  `END_NOT_RESOLVED` (NO_DATA, never a PASS; example: a 4 px Back Out restore in 0.12 s). With
  no rule and whole-pixel data, timing is compared under every rule: FAIL only when it is wrong
  under all of them, otherwise `OFFSET_ROUNDING_UNDECLARED` (NO_DATA).
- **Values:** a number, `{"udim2": [xs, xo, ys, yo]}`, `{"udim": [s, o]}`, `{"color3": [r, g, b]}`
  (0-1), `{"vector2": [x, y]}`, or (in `to` only) `{"by": <value>}`, added at play time to the value
  the property has when the step starts.
- **References:** wherever a value, duration, delay, easing or stagger is expected, a string is the
  name of a token. A token may be a string too (an alias); chains of any length are followed.
- **Step fields:** `property`, `to`, `duration` (> 0 s), `ease` (`{"style", "direction"}`, Roblox
  `Enum.EasingStyle` / `Enum.EasingDirection` names) are required; `from` (default: the current
  value), `delay` (>= 0, default 0) and `target` (`"self"` default, or `"children"`) are optional.
- **Children:** steps with `target: "children"` play on each GuiObject child, in LayoutOrder, then
  Name order; child *k* (0-based) gets `stagger.children * k` more delay.
- **Same property twice:** steps on one property and target must not overlap in time; only the
  first may set `from`; a later one starts where the previous one ended.
- **Tolerance** (needed by `conform`): `start_ms`, `end_ms`, and `value_px` / `value_unit` /
  `value_deg` for every unit the motion's properties use; optional `stall_frames`.
- **Properties:** the supported tweenable properties and their value types are listed in
  `src/motion_specs/properties.py` (GuiObject, text, image, ScrollingFrame, CanvasGroup, UIScale,
  UICorner, UIPadding, UIListLayout properties).
- Unknown fields are errors; duplicate keys in any object are errors (JSON would keep the last).

Example with six motions: `examples/studio-ui.motion.json`.

## CLI

```
tig-motion validate FILE [--json]
tig-motion compile FILE --out DIR [--overwrite] [--json]
tig-motion conform FILE --motion NAME --dump DUMP [--object NAME] [--child-index K]
                   [--run ID] [--occurrence N] [--offset-rounding MODE]
                   [--fail-empty] [--fail-on-fail] [--json]
tig-motion diff A B [--json]
```

- **validate** lists every error in one pass (JSON Pointer path, code, message): unknown token
  references (`UNKNOWN_TOKEN`, the "unknown ref" code), cycles (`TOKEN_CYCLE`, each once, also
  through `{"by": ...}`). Every token is resolved, used or not, including the token named inside
  a `{"by": "name"}`; invalid enum names, durations <= 0, `from`/`to` type mismatches,
  property / value-type mismatches, out-of-range colours, unknown fields, duplicate keys, missing
  tolerances, overlapping steps. Exit 0, or exit 2 `ARGUMENT_INVALID` with
  `details.errors` (and `details.warnings`).
- **compile** writes `DIR/MotionTokens.luau` (schema `tig.motion-tokens/v0`): every reference
  resolved, motions sorted by name, numbers in shortest round-trip form, `\n` line ends, the
  source's SHA-256 and nothing machine-specific. Byte-identical across runs. Never overwrites
  without `--overwrite` (`OUTPUT_EXISTS`).
- **conform** reads `DUMP`: a `tig.tweentrace-dump/v0` JSON file, or a saved Output / log with
  `TTRACE|` lines (decoded with the analyzer's `split_lines` / `decode_lines`, which refuse missing,
  duplicate or corrupted chunks). The run is the one holding the marker `motion:<NAME>` (or
  `--run`); several candidate runs, for example of different device classes, are refused, never
  merged. Device labels are checked with the analyzer's `analyze_dumps` (a missing or contradicted
  `device_class` is exit 2), and `device_class` is echoed exactly as recorded. See "How conform
  measures" below.
- **diff** compares tokens by definition and resolved value (added / removed / changed, each
  changed token with the motions it `affects`) and motions by their resolved steps (field paths).

**Exit codes** (docs/contracts/CONTRACTS.md §3): 0 ok (including a `FAIL` or `INCOMPLETE` verdict
and `empty`), 1 internal, 2 input/argument errors, 3 partial (the recorder overflowed before the
motion ended), 4 analyzer missing, 5 `NO_DATA` with `--fail-empty`, 6 input over the size cap
(64 MiB spec, 512 MiB dump), 7 a `FAIL` verdict with `--fail-on-fail` (`status: "failed"`; the
Lead extends CONTRACTS §8 for this). Without `--fail-on-fail` a `FAIL` exits 0.

## JSON output

One object per run, the contract §2 envelope with `schema: "tig.motion-result/v0"`,
`tool: "tig-motion"`; errors are `tig.error/v0` objects. No JSON Schema file is published for
`tig.motion-result/v0` yet (the `schemas/` folder is outside this stream's file set); the fields:

- `validate`: `result = {valid, name, motions[], tokens, errors: []}`; `status` `ok` (`empty`
  when the file has no motions).
- `compile`: `result = {output, path, bytes, sha256, motions[]}`.
- `conform`: `status` `ok` (PASS/FAIL/INCOMPLETE), `failed` (FAIL with `--fail-on-fail`),
  `empty` (NO_DATA), `partial` (overflow). `params` echo `offset_rounding` and its source. `result`:
  `motion, device_class, run, object, target, child_index, marks_found, t0, median_dt, overflow,
  overflow_t, tolerance, easing_source, dump_input, verdict, reason, not_judged[], steps[]`. Each step:
  `index, property, target, style, direction, start_expected, end_expected, from, to,
  start_error, end_error, start_error_raw, end_error_raw, value_errors, value_errors_aligned,
  align_shift, offset_rounding, offset_rounding_source, final_value, start_expected_frame_t,
  end_expected_frame_t, end_fitting_duration_errors, stall_frames, stall_start_t, frames_scored, t_resolution,
  covered, checks[] ({name, measured, limit, verdict, reason?}), verdict, reason?` (times in
  seconds, full precision). A step this run did not judge (a `children` step without
  `--child-index`, or a `self` step with it) is listed as `{index, property, target, verdict:
  "NOT_JUDGED", reason}`.
- `diff`: `result = {name, tokens{added, removed, changed}, motions{added, removed, changed},
  change_count, b_input}`; `status` `empty` when nothing changed.

## How conform measures

- **Alignment:** `Motion:play` writes the TweenTrace marker `motion:<name>` before it changes
  anything; its time is `t0`. Step *k* is expected from `t0 + delay (+ stagger * child)` for
  `duration`, from `from` (or the recorded value at the marker, or the previous step's target) to
  `to` (`by` added to that start value).
- **Frames:** every number comes from the dump's own `F` rows; the recorded value carries forward
  between `C` rows (change-only). Rows from the overflow frame on, and frames after the object was
  gone or the next play of the motion, are not used.
- **start_error / end_error:** the first frame where the recording leaves `from` by more than the
  value tolerance (and the first frame after which it stays within tolerance of `to`), minus the
  same frame for the expected curve, on the same frames with the same threshold, so an exact trace
  scores 0. When UDim offsets were recorded as whole pixels, the expected time is a window (curve
  crossing at tolerance -1 px to +1 px): pixel rounding of any rule cannot be an error, a timing
  error larger than that window still is. `*_raw` versions (first/last exact change minus nominal
  start/end) are reported, not judged. A step followed by another on the same property hands over
  at its end: its end is judged by the next step's start and by the value errors.
- **Values:** max/mean |recorded - expected| per unit at every frame; `value_errors_aligned` uses
  the time offset within +-`start_ms` that fits best (`align_shift`), so a start offset the timing
  tolerance allows is not counted again. Verdicts use the aligned numbers.
- **Stall:** the longest run of frames with no recorded change while the expected value moved by
  more than the tolerance (judged only if `stall_frames` is in the tolerance).
- **Verdicts:** `PASS` only when every check of every step passed on data; a value that never
  moved, never arrived or was NaN while the frames cover the step is `FAIL`; anything not covered
  is `NO_DATA`. Never PASS without data. The motion's verdict: `FAIL` if any judged step failed,
  else `NO_DATA` if any lacked data, else `INCOMPLETE` if any step was `NOT_JUDGED` (judge it in
  another run: `--child-index K` for `children` steps), else `PASS`. The human output says so.

## Limits and what this does NOT do

- **Not run in Roblox.** The end-to-end test uses Lune, a simulated tween engine and the real
  TweenTrace recorder (VERIFIED offline, 2026-12-16, see the STATUS file); engine timing, the
  ordering of tween updates against the render step, and whether a delayed tween reads its start
  value at `Play()` or after the delay (the TweenInfo page does not say; INFERRED: after) are
  unmeasured.
- **Easing curves:** Linear, Quad, Cubic, Sine, Back, Bounce and Elastic come from the analyzer's
  `ease`; Quart, Quint, Exponential and Circular from this package. Roblox does not publish its
  formulas (Enum.EasingStyle page, checked 2026-12-16); Back, Elastic and Exponential constants
  are INFERRED and conform warns `EASING_INFERRED`. Elastic InOut differs between published
  variants and is not tested.
- Repeating or reversing tweens are not part of v0 (`RepeatCount 0`, `Reverses false`).
- A `FAIL` verdict exits 0 unless `--fail-on-fail` (exit 7, `status: "failed"`); scripts can
  also read `result.verdict`.
- **Studio check still to do (unverified):** the "Tween Conflict" rule (a newer tween on the same
  instance property cancels the older one) is taken from the TweenService docs and is not measured.
  `Motion.luau` supersedes its own live handles first, so its own plays never rely on it; a tween
  started by other code on the same property ends this motion's step tween `Cancelled`, and the
  handle then ends `interrupted`. Check in Studio: play a motion, start a plain TweenService tween
  on the same property mid-way, and confirm the handle's `finished` fires with `interrupted`.
- It does not replace animation libraries: tokens compile to TweenInfo fields and goals, and
  other libraries plug in through the Luau adapter interface.
