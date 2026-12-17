# TweenTrace: in-engine recorder for Roblox GUI motion (feasibility kit)

**Status:** recorder, runner, analyzer and launchers implemented and offline-tested (Lune + Python).
**Three desktop Roblox Studio runs (Studio 0.751, Windows 11), `criteria.json` unchanged in all
three.** Final run (`6b2306929799`): **PASS 32, FAIL 10, INCOMPLETE 1, NO_DATA 1 of 44.** Value/time
alignment on desktop Studio is within about 0.01 ms (median 0.0095 ms, 95 % CI −0.0046…0.0299 ms);
the 10 FAILs each miss the unchanged 0.5 px rule by one pixel (the analyzer counts 13 one-pixel
mismatches near a .5 rounding boundary). TweenTrace is **not** frame-accurate overall: whether the pixel criterion
should be integer-aware at rounding boundaries is an owner decision, pending. An opt-in
**rounding-aware** evaluation mode (offline re-analysis of the recorded data, not a new run) excuses 13 of
those one-pixel frames as within a measured uncertainty band of a rounding boundary and gives PASS 41,
FAIL 1, INCOMPLETE 1, NO_DATA 1; strict remains the verdict of record. Desktop only: emulator
and physical phone not run. Codex cross-provider review PENDING. Package README:
[`luau/tweentrace/README.md`](../../luau/tweentrace/README.md); session steps:
[`luau/tweentrace/RUNBOOK.md`](../../luau/tweentrace/RUNBOOK.md).

## Problem solved

To check a UI animation against its intended timing you need what the engine actually drew, frame
by frame. TweenTrace records GUI property values at every rendered frame inside Roblox, ships them
through the Output log as checksummed chunks, and an offline analyzer scores timing, values,
stalls and recorder overhead against written criteria (`analyzer/criteria.json`).

## Features (what exists)

- `src/TweenTrace.luau`: recorder bound at `RenderPriority.Last`, change-only rows, marks, memory
  cap with explicit overflow, chunk encoder/decoder with CRC32.
- `kit/`: 44 scenarios in 11 groups, an automatic runner, a blank-place builder (Lune), per-frame
  engine expectations (`TweenService:GetValue`) on the frame_step time base, a tween rounding probe
  (v2) and a constructor rounding probe (reported only), optional sampling probes at other frame
  events, a recorder-off overhead baseline.
- `launch.ps1` / `launch.sh`: preflight (exit 4 if numpy or Lune is missing, nothing built),
  build, open Studio (Windows: `RobloxStudioBeta.exe -task EditFile -localPlaceFile`, from
  `TIG_STUDIO` or the newest installed version), wait and collect. `-DryRun` never opens Studio.
- `analyzer/` (`tig-tweentrace` / `python tig.py tweentrace`): `analyze` and `collect`, strict
  criteria file, easing cross-check, device-class checks. Two evaluation modes: `strict` (default,
  the verdicts of record) and `rounding-aware` (opt-in, `analyze --eval-mode rounding-aware`).

## Quick start: offline (run 2026-12-16 on commit `054bd1b`, Lune 0.10.5, Python 3.12.16)

From `luau/tweentrace/` (bash; `lune` is `"$TIG_LUNE"` if Lune is not on `PATH`):

```text
$ lune run tests/emit_sample.luau out/sample.txt          # one dump from the real recorder, fake clock
emit_sample: 14 chunks, play_t=200.17066666666679
$ python ../../tig.py tweentrace analyze out/sample.txt
device_class: desktop-studio  runs: 1  verdicts: {'PASS': 1}
PASS       durations.linear_0.50  frames=60 median_dt_ms=16.7 gaps=0 max|start_err|_ms=12.7 max|end_err|_ms=12.7 overflow=False
timing play_clock: alignment tau median 0.60 ms, per-segment max px error median 0.80, segments 1
timing frame_step: alignment tau median -12.07 ms, per-segment max px error median 10.00, segments 1
```

The fake clock of this sample follows the old play_clock timing, so its frame_step line is off by
about a frame; real Studio dumps declare frame_step and are scored on it.

With `--json` the result carries `device_class_source: "self-reported"` and
`log_authenticated: false`. This is a synthetic dump: it shows the pipeline works, not that the
engine is measured accurately.

## Quick start: Studio (owner-attended)

`powershell -NoProfile -ExecutionPolicy Bypass -File launch.ps1` (Windows) builds a **new blank
place**, opens it in Studio and waits; someone must press **Play (F5)** in Studio (Play cannot be
started from the background), then the collector writes
`tweentrace-<session>-{chunks.txt,report.json,summary.md,evidence-draft.json}`. Full steps in the
RUNBOOK. Never open an existing game with the kit.

## Runtime evidence (desktop Studio, 2026-12-16)

Roblox Studio 0.751.0.7511587, Windows 11, a new blank place each time, Play (F5) pressed by the
owner. 44 scenarios per run; `criteria.json` identical in all three runs.

| Run (session) | Kit / analyzer | Verdicts |
|---|---|---|
| 1 (`6b22d930d181`) | original (play_clock time base) | PASS 3, FAIL 39, INCOMPLETE 1, NO_DATA 1 |
| 2 (`6b2301951212`) | frame_step time base | PASS 5, FAIL 37, INCOMPLETE 1, NO_DATA 1 |
| 3 (`6b2306929799`) | + v2 tween rounding probe, stall fix | **PASS 32, FAIL 10, INCOMPLETE 1, NO_DATA 1** |

- **Time-base root cause (MEASURED).** The original runner expected the value at
  `os.clock()` minus the clock read next to `Play()`. The engine starts the tween at the render-step
  time of the frame in which `Play()` was called, and the value read in frame k is the tween at the
  previous frame's sample time (frame_step base). The old base ran ahead of the engine by about one
  frame minus the render-step-to-Heartbeat gap: alignment median 12.4 ms. On the frame_step base:
  0.007 ms (run 2) and 0.0095 ms (run 3, 95 % CI −0.0046…0.0299 ms), with no fitted parameter.
- **Rounding (MEASURED).** Tween-written UDim offsets round to nearest; the UDim2 constructor
  truncates. Run 2's v1 tween probe never saw its tween move, and the analyzer then silently used the
  constructor's trunc rule (most of run 2's FAILs). In run 3 the **v2 probe** (built like a scenario,
  read every frame, classified again by the analyzer) reported `round`, verified by the analyzer;
  all 39 moving segments use that rule. The stall check no longer counts frames after the tween has
  ended.
- **The 10 FAILs of run 3:** `durations.linear_0.10`, `durations.linear_0.50`,
  `durations.linear_1.00`, `easing.quad_out`, `easing.back_inout`, `easing.bounce_inout`,
  `properties.size`, `overlapping.two_properties`, `dropped_frames.busy_200ms`,
  `visibility.toggles`. Each fails `value_error_px` (and 6 also `layout_error_px`) with 1.0 px
  against the 0.5 px limit; the analyzer counts 13 one-pixel mismatches near a .5 rounding boundary. The
  criterion was **not** relaxed; whether it should be integer-aware at boundaries is the owner's
  decision (pending).
- Run 3, other checks: start_error and end_error 0 s, stall_frames 0, easing cross-check 42/42,
  value_error_unit worst 0.00029, value_error_deg worst 0.0085°, overhead callback p95 at most
  0.39 ms and frame p95 delta at most 0.18 ms. `memory_cap` INCOMPLETE and `overhead.baseline`
  NO_DATA are by design.
- **Both evaluation modes, re-analysis of recorded data (offline, 2026-12-16).** Recorded files and
  the original reports are unchanged.

  | Session | Strict (verdicts of record) | Rounding-aware (opt-in) |
  |---|---|---|
  | `6b2306929799` | PASS 32, FAIL 10, INCOMPLETE 1, NO_DATA 1 | PASS 41, FAIL 1, INCOMPLETE 1, NO_DATA 1 |
  | `6b2301951212` | PASS 5, INCOMPLETE 38, NO_DATA 1 | same (no verified tween probe: not applicable) |
  | `6b22d930d181` | PASS 3, FAIL 4, INCOMPLETE 36, NO_DATA 1 | same (play_clock base, no tween probe: not applicable) |

  Final run: 13 value frames excused, each with the expected value within u of a .5 boundary
  (distances 0.0002–0.204 px, u 0.034–0.449 px; T = 0.057–0.282 ms of combined timing uncertainty
  per scenario). `durations.linear_1.00` stays FAIL: distance 0.0427 px > u 0.0370 px. Two excusals
  are weak (the 0.1 s tween's band is 0.449 px, near the 0.5 px cap; one frame clears by 0.0002 px).
- The first run also found a launcher defect (opening the place through a `.rbxl` file association
  that the PC lacked); it is fixed (the launcher now starts Studio directly).
- Details: [`docs/measurements/tweentrace-timing.md`](../measurements/tweentrace-timing.md).
- Not measured: the Studio device emulator, physical phones, 30 fps devices, the on-screen image.

## Architecture

Recorder and runner run in Studio; the only transport is `TTRACE|` lines in Output (no HTTP, no
plugin). The analyzer reassembles chunks (refusing missing, duplicate or corrupted ones), scores
every rendered frame in each tween window and writes the report and an evidence draft.

## Compatibility

Lune 0.10.5 (offline tests and place builder), Python >= 3.10 with numpy (analyzer; tested
3.12.16), Roblox Studio 0.751 on Windows 11 (desktop pass only). `launch.sh` (macOS) is tested in
dry-run mode only. See [`docs/release/COMPATIBILITY.md`](../release/COMPATIBILITY.md).

## Security boundaries

- The kit makes no HTTP requests and writes only Output lines; the place builder writes a new file
  and refuses `out/` or target links.
- **The log is unauthenticated:** any script in the place, or anyone editing a saved log, can print
  valid chunks. The device class is self-reported by the dump. Results say so
  (`log_authenticated: false`).
- Analyzer resource caps: at most 1,000,000 chunks, 9-digit chunk numbers, a 256 MB log by default
  (`--max-log-mb`).
- Studio itself is an online application; opening it is outside the toolkit's no-network rule.

## Known limitations

- 10 of 44 scenarios fail the unchanged 0.5 px rule by one pixel on desktop Studio (rounding
  boundary cases); owner decision pending on the criterion. Not frame-accurate overall. The
  rounding-aware mode is a diagnostic: its band depends on the session's measured timing, its float
  term is an analytic bound with an assumed easing cost, and it assumes the tween clock is the
  engine's frame time (INFERRED).
- Desktop Studio only; the frame_step rule and the delay rule were measured on desktop runs only.
- The analyzer's formulas for Elastic In/Out/InOut and Back InOut differ from the engine, so their
  easing cross-check uses a 0.2 tolerance (weaker) instead of 0.001.
- Session-id prefix ambiguity in `collect` (a session `aaa` also claims chunks of `aaa-111`).
- One Output/log file per analysis.
- All limits: [`docs/release/KNOWN_LIMITATIONS.md`](../release/KNOWN_LIMITATIONS.md).

## Test evidence

- Lune `luau/tweentrace` `tests/run_all.luau`: 56 passed, 0 failed, 0 skipped (2026-12-16, commit
  `054bd1b`, `TIG_LUNE` set).
- Analyzer pytest `luau/tweentrace/analyzer`: 197 passed (includes a reduced fixture from each of the
  first two Studio runs). With the rounding-aware mode (merged): 214 passed with `TIG_LUNE` and
  `TIG_TT_RECORDINGS` set (17 new: strict verdict tables of the three sessions pinned, a reduced
  fixture of the final run, independent synthetic fixtures); 198 passed, 16 skipped without them.
- Offline measurements: [`docs/measurements/tweentrace-offline.md`](../measurements/tweentrace-offline.md).
- Reviews: Claude-only interim review (7 + 3 defects), Claude security review B (easing cross-check,
  resource bounds, builder link, launcher quoting), all fixed. Codex cross-provider review PENDING
  (backlog item 4).

## Contributing

See [`CONTRIBUTING.md`](../../CONTRIBUTING.md). Licence: MIT (see `LICENSE` at the repository root) and `THIRD_PARTY_NOTICES.md`.
