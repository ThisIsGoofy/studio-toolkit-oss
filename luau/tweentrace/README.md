# TweenTrace feasibility kit (Phase 0)

TweenTrace is an in-engine recorder for GUI property timelines in Roblox. This
kit exists to find out, **in a new blank place** during an owner-attended
Studio session, whether such a recorder captures tweens accurately and
cheaply.

> **Desktop Studio results (2026-12-16, Studio 0.751, Windows 11):** three runs with
> `criteria.json` unchanged; the final run (session 6b2306929799) gave PASS 32, FAIL 10,
> INCOMPLETE 1, NO_DATA 1 of 44. Value/time alignment is within about 0.01 ms; the 10 FAILs
> miss the 0.5 px rule by one pixel near rounding boundaries (owner decision pending on that
> criterion). **Not frame-accurate overall**; emulator and physical phone not run. Details:
> `docs/measurements/tweentrace-timing.md`. The numbers in
> `docs/measurements/tweentrace-offline.md` come from Lune (an offline Luau runtime) with fake
> instances and are labelled as such.

Spec: `specs/tweentrace-feasibility.md`. Status: an internal stream report (not published),
`docs/products/tweentrace.md`.

## Layout

| Path | What |
|---|---|
| `src/TweenTrace.luau` | the recorder: engine-agnostic core + Roblox adapter, JSON, CRC32, chunk encode/decode |
| `kit/Scenarios.luau` | the 11 scenario groups, as plain data |
| `kit/Runner.client.luau` | LocalScript: on Play runs every selected scenario with no input, prints dumps as `TTRACE|` lines plus `TTRACE-START` / `TTRACE-PROGRESS` / `TTRACE-DONE` control lines |
| `kit/RunnerCore.luau` | engine-free runner parts (tested in Lune): per-frame engine expectations, the minimal frame timer, the recorder-off dump, the offset-rounding probe, the control lines, per-scenario cleanup |
| `kit/build_place.luau` | Lune script: writes a **new** place file with only the kit; `--pass desktop/emulator/physical` sets the runner's labels |
| `launch.ps1`, `launch.sh` | one-command launchers (Windows, macOS): build, print the path, open it in Studio (Windows: `RobloxStudioBeta.exe -task EditFile -localPlaceFile`, found through `TIG_STUDIO` or `%LOCALAPPDATA%\Roblox\Versions`; macOS: file association), wait and collect. `-DryRun` / `--dry-run` never opens Studio |
| `tests/*.luau` | Lune tests (fake clock, fake instances), the offline benchmark, the interop sample writer |
| `analyzer/` | Python (stdlib + numpy): reassembles dumps, reports timing/value/overhead numbers (`analyze`), picks a session out of the Studio log and writes the reports (`collect`); pytest suite |
| `analyzer/criteria.json` | every pass limit with a `_why_` line, and the `owner_may_change` list; strict schema |
| `RUNBOOK.md` | the owner-attended session around the launcher (desktop pass run three times; emulator and phone passes not run) |

## Install

- **Lune 0.10.5** (external binary, dev only, MPL-2.0; install with rokit or aftman). Not bundled.
- **Python ≥ 3.12 with numpy**; pytest for tests. `pip install -e analyzer[dev]` or run from `analyzer/` with `python -m tweentrace_analyzer`.

## Usage

From `luau/tweentrace/`:

```
lune run tests/run_all.luau                                   # offline Luau tests (set TIG_LUNE for the place tests)
lune run kit/build_place.luau out/tweentrace-feasibility.rbxl # new place with only the kit (--pass emulator, --overwrite)
powershell -NoProfile -ExecutionPolicy Bypass -File launch.ps1 -DryRun   # build + path, no Studio (sh launch.sh --dry-run on macOS)
lune run tests/bench_recorder.luau 3000                       # Lune-only cost indication
cd analyzer && python -m pytest -q                            # analyzer tests (TIG_LUNE enables the interop test)
python -m tweentrace_analyzer analyze <saved-output.txt> [--json] [--device-class emulator] [--criteria criteria.json] [--eval-mode strict|rounding-aware]
python -m tweentrace_analyzer collect --out ../out/results [--log FILE | --log-dir DIR] [--session ID] [--since EPOCH] [--timeout 1800] [--overwrite] [--json]
```

`collect` reads the newest log in the Roblox log folder named by the debugging guide
(`%LOCALAPPDATA%\Roblox\logs`, `~/Library/Logs/Roblox`; elsewhere pass `--log`/`--log-dir`),
waits for `TTRACE-DONE`, decodes each run of that session on its own, and writes
`tweentrace-<session>-{chunks.txt,report.json,summary.md,evidence-draft.json}`. Exit 0 complete,
3 partial (a failed or damaged scenario, or no DONE before the timeout), 2 no session / bad
arguments / output exists / a `--log` file that does not exist (refused at once, `INPUT_NOT_FOUND`),
4 numpy missing in the Python that runs it (`DEPENDENCY_MISSING`). From the repository root,
without installing: `python tig.py tweentrace collect ...` (same arguments).

## Recorder API (`src/TweenTrace.luau`)

```lua
local rec = TweenTrace.new({maxRows = 200000, clock = os.clock})   -- also: adapter, run, meta
rec:track(instance, {"Position", "Size", "AbsoluteSize", "EffectiveVisible"})  -- before start
rec:start()
rec:mark("play:t1")        -- returns false (and counts marks_rejected) when not recording
rec:stop()
rec:stats()                -- rows, bytes_estimated, frames, callback_seconds {n, mean, p95, max}
rec:dump()                 -- table (schema tig.tweentrace-dump/v0)
TweenTrace.encode(dump)    -- chunk lines, each ≤ 900 bytes
TweenTrace.decode(lines)   -- {[run] = json}; raises on missing/duplicate/corrupted chunks
```

- **Sampling point:** `RunService:BindToRenderStep(name, Enum.RenderPriority.Last.Value, fn)`.
  Render-step callbacks run once per rendered frame before the frame is drawn; at the `Last`
  priority the sampler runs after the camera and other render-step bindings, so it reads the
  values about to be drawn. When the engine advances tweens inside a frame relative to this point
  is not documented on the RunService page (checked 2026-12-16): **INFERRED**, to be measured.
- **Rows** (arrays): `{"F", frame, t, dt, cb}` every frame; `{"C", frame, t, track, prop, value}`
  only when a value changed; `{"M", frame, t, label}`; `{"G", frame, t, track, reason}` when an
  instance is destroyed, reparented or its read fails (tracking of it stops).
- **Two clocks:** `t` is `os.clock()` read at the start of the callback (same timer the runner uses
  for `Play()`/`Cancel()`); `dt` is the engine's render delta argument. They are independent
  sources: `dt` may be smoothed or clamped by the engine and need not equal the difference of
  successive `t`. The analyzer reports both and their difference.
- **Values:** UDim2 → `[xScale, xOffset, yScale, yOffset]`; numbers as is; Color3 → `[r, g, b]`;
  Vector2 (`AbsolutePosition`, `AbsoluteSize`, so nested `UIScale` is captured) → `[x, y]`;
  booleans as is; derived `EffectiveVisible` = the object and all GuiObject ancestors `Visible`
  and the nearest ScreenGui `Enabled`. Non-finite numbers are written as the strings
  `"NaN"`, `"Infinity"`, `"-Infinity"`. For change detection NaN equals NaN (per component), so
  a property that stays NaN writes one row, not one per frame.
- **Memory cap:** when a row would exceed `maxRows`, the recorder stops (unbinds), sets
  `overflow = true`, records `overflow_t` and `overflow_frame`. Rows never exceed `maxRows`; no row
  is silently dropped (refused marks are counted in `marks_rejected`). The frame at
  `overflow_frame` may be partially recorded.
- **Errors:** an unknown, duplicated or unsupported property raises at `track()` time. Reads in
  the sampler run under one `pcall` per instance; a failure becomes a `G` row, never a crash.
- **Cost:** an unchanged property costs one read and one raw `==` comparison (Roblox datatypes
  compare by value); encoding and row allocation happen only on change.

## Transport

The runner prints chunk lines to Output; nothing else (no HTTP, no plugin bridge):

```
TTRACE|<run>|<seq>/<total>|<payload>|                                    seq = 1 .. total-1
TTRACE|<run>|<total>/<total>|END:crc32=<8 hex>:bytes=<n>:chunks=<total-1>|
```

- Payloads concatenate to the dump's JSON. The JSON escapes every ASCII whitespace character,
  `|`, and the non-ASCII whitespace and line separators (U+0085, U+00A0, U+1680, U+2000–200A,
  U+2028, U+2029, U+202F, U+205F, U+3000) inside strings, so lines contain none of them; text
  around a chunk (timestamps, "- Client - Script:line") is ignored. The Python reader splits lines
  only on `\n` / `\r\n` and uses ASCII-only character classes, matching Luau's patterns.
- Each line is ≤ 900 bytes, and a chunk never ends inside a UTF-8 sequence.
- The trailer carries the CRC32 (zlib polynomial) and byte length of the JSON. The decoders
  (Luau and Python) refuse missing, duplicate, out-of-range, inconsistent, truncated or corrupted
  chunks: never a partial silent parse.

## Choosing the evaluation mode

- **`strict` (default; use it for any verdict you report).** Every check against
  `analyzer/criteria.json` exactly as written. An integer UDim offset one pixel away from the
  expected value rounded by the engine's verified rule FAILS the 0.5 px limit, even when the
  expected value sits a few thousandths of a pixel from a rounding boundary. `collect` always uses
  strict. The published desktop results are strict.
- **`rounding-aware` (opt-in diagnostic).** `analyze --eval-mode rounding-aware` runs the same
  checks, then excuses an integer offset that is off by **exactly one** step only when a rounding
  boundary lies within an uncertainty band u of the expected value, with u < 0.5 px. u is derived
  per frame from measured quantities (the session's alignment CI, the run's os.clock-vs-engine
  frame-time jitter, the clock resolution, propagated through the curve's slope, plus a float32
  bound); it is never fitted to the failures. Without a tween rounding rule the analyzer verified,
  or off the frame_step time base, the mode returns the strict checks unchanged. Two-pixel errors,
  raw (non-integer) errors and every other check are never touched.
- The rounding-aware result records `eval_mode`, `summary_by_mode` (both modes), per scenario
  `verdict_by_mode`, `checks_strict` and `rounding_aware` (`excused` frames with the expected value,
  the distance to the boundary and u; `unexplained` mismatches with the reason; the derivation of
  T). The human summary starts with `eval mode: rounding-aware` and a line saying these are not the
  strict verdicts of record.
- Derivation, validation fixtures and the re-analysis of the three desktop sessions:
  `docs/measurements/tweentrace-timing.md`, section "Rounding-aware evaluation mode".

## Analyzer outputs

`python -m tweentrace_analyzer analyze FILE --json` prints one object
(`schema: tig.tweentrace-result/v0`, the envelope of `docs/contracts/CONTRACTS.md` §2 with
`tool: tig-tweentrace`). `result.scenarios[]` holds, per run:

- `frames`: frame count, clock-dt median/mean/p95/p99/max, engine-dt median/max/gaps, clock minus
  engine dt, gaps (> 1.5× median clock dt) with an estimate of missing frames, callback cost;
- `segments[]` per tween: `start_error` (first change after `Play()` vs play time + delay),
  `end_error` (last change vs play + delay + duration, completed tweens only), `t_resolution`
  (largest frame gap in the window, at least the median dt), cancel/superseded times;
  - values are scored at **every rendered frame** of the tween's window (play time to the next
    tween on the same property or the end of recording); between change rows the last recorded
    value carries forward. `value_errors` per unit (`px`, `unit`, `deg`, plus `px_int_aware`),
    `frames_scored`, `value_error_source` (`engine` = the runner's per-frame
    `TweenService:GetValue`, `analyzer_easing` fallback), `easing_crosscheck_max_diff`;
  - `stall_frames`: the longest run of frames with no recorded change while the expected value
    had moved by more than the value tolerance (a late start counts);
  - integer offsets: `start_error_aware` / `end_error_aware` against the first/last integer step
    of the expected curve, `offset_rounding` and `offset_rounding_source` (`criteria`, `probe` =
    the runner's read-back test of the engine, `inferred` from the data, which can hide a
    timing error, or `inferred_not_trusted`: with the default `offset_rounding_require_probe: true`
    an inferred rule is not used and the integer-aware checks are `NO_DATA`);
- `overflow` (rows from `overflow_frame` on are left out of all results), `gone`, `visibility`
  transitions, the nested-UIScale check, `overhead` (callback ms, frame ms from the runner's
  minimal frame timer, delta vs the recorder-off baseline, compared like-for-like only);
- `checks[]` and `verdict`: each check is `PASS`/`FAIL` only against `analyzer/criteria.json`;
  no data gives `NO_DATA`, a null criterion gives `NOT_SET`, and a scenario is `PASS` only if every
  check passed (`INCOMPLETE` otherwise).

- `<seg>.easing_crosscheck` (security fix F2): the engine's eased value per frame
  (`expected_frames`) must agree with the analyzer's formula for the tween's **declared** style and
  direction, within `easing_crosscheck_max` (0.001) or, for the four easings whose formula is known
  to differ from the engine (Elastic In/Out/InOut, Back InOut), `easing_crosscheck_divergent_max`
  (0.2). Above it the check FAILS: a dump whose expectation does not belong to the tween it claims
  is never scored against itself. For those four easings the cross-check is weaker.

Exit codes: 0 ok/empty (a FAIL verdict is in the result, CONTRACTS §9), 2 input or argument error
(missing/duplicate/corrupted chunks, a chunk number over 9 digits or a chunk total over 1,000,000
(`TOTAL_TOO_LARGE`), mixed device classes, unreadable file), 3 partial (an unexpected overflow),
6 `RESOURCE_LIMIT` (the log is larger than `--max-log-mb`, default 256 MB), 1 internal. Missing
chunks are counted, never listed in full; `collect` finds sessions in one pass over the log.

**Trust (read this before using a result as evidence):** the log is **unauthenticated**. Any
script in the place, or anyone editing the saved text, can print `TTRACE|` lines with a valid
CRC: the checksum proves the chunks were not damaged in transport, not who wrote them. The
**device class is self-reported** by the dump (`meta.device_class`, `meta.is_studio`): a dump that
says `physical` is believed unless its own meta contradicts it. Results carry
`device_class_source: "self-reported"` and `log_authenticated: false`. A `physical` result is only
as good as the custody of the log (who ran it, on which phone, with which place file).

**Device classes:** every dump carries `meta.device_class` (`desktop-studio`, `emulator`,
`physical`, set by the runner's `DeviceClass` attribute). The analyzer refuses input that mixes
classes unless `--device-class` selects one, and never relabels a run. A label the dump's own meta
contradicts is refused (exit 2, `DEVICE_LABEL_CONTRADICTED`): `physical` requires
`is_studio = false`; `desktop-studio` and `emulator` with `is_studio = false` are refused too.
`desktop-studio` with touch enabled is a warning (it may be the emulator).

## Limits and what this kit does NOT do

- It has **not** run in Roblox. Frame accuracy, overhead in the engine, Output throttling of
  thousands of print lines, and the ordering of tween updates vs render step are all unmeasured.
- The cost figures are from Lune with fake instances; they exclude the engine's property reads
  (reading `AbsolutePosition`/`AbsoluteSize` may force a layout pass in the engine).
- UDim offsets are integers in Lune's UDim2 type (it truncates) and, INFERRED, in the engine, so
  offset values are quantised to whole pixels; the analyzer reports raw and integer-aware errors
  and timings. Verdicts use the integer-aware numbers by default (`offset_int_aware: true`, rule
  from the runner's probe); the owner may change that in `criteria.json` before a session.
- Per-frame expectations use `os.clock()` at the render step as the tween's clock; if the engine
  advances tweens at another point of the frame, that shows as a steady lag (measured, not
  corrected).
- Overhead baseline: the recorder is off (not created, not bound); all overhead runs, baseline
  included, are timed by the same minimal frame timer, so its small cost is in both.
- The analyzer's own easing is a cross-check from public formulas; Roblox's constants for
  Back/Elastic InOut are not documented, so value errors use the engine's values whenever the
  runner emitted them.
- `Tween:Cancel()` is assumed to leave the property at its current value (the TweenService page
  does not say): the expected values model that, and the measured error will show if it is wrong.
- One Output/log file per analysis; runs from several files must be analyzed separately.
