# TweenTrace: the ~13 ms value offset (desktop Studio)

- Date: 2026-12-16. Stream: tt-timing. Desktop Studio only.
- Data: the first real run, session `6b22d930d181` (Studio 0.751.0.7511587, Windows 11, 44 scenarios,
  chunks sha256 `733ec3a2…57cf`). Re-analysed offline; no new Studio run was made for this note.
- Second real run (added by stream tt-probe, same day): session `6b2301951212`, Studio 0.751, kit with the
  frame_step time base, chunks sha256 `f77b1988…5f96`. See "Second run" and "Probe and stall fixes" at the end.
- Third (final) real run: session `6b2306929799`, kit with the v2 tween probe and the stall fix. See "Third run"
  at the very end.
- Status of each claim: **MEASURED** (from that run), **INFERRED** (explains the measurement, not observed
  directly), **PREDICTION** (for the next run, not yet measured).

## What was wrong: the time base, not the tween

The runner computed the expected value of frame k as `ease((S_k − play_t − delay) / duration)`, where
`S_k` is `os.clock()` at the main sampler (`BindToRenderStep`, priority Last) and `play_t` is `os.clock()`
read next to `tween:Play()`, which the runner calls after `RunService.Heartbeat:Wait()`. Call this the
**play_clock** base.

The engine does not use that time base. On this run the recorded values fit a rule with no free parameter,
the **frame_step** base (MEASURED):

1. the tween's clock starts at `S_p`, the main-sampler time of the frame in which `Play()` was called
   (Play is effectively backdated to its frame), not at `play_t`;
2. the value read in frame k is the tween at the **previous** frame's sample time:
   `elapsed(k) = S_(k−1) − S_p`. The first frame after `Play()` always shows the start value;
3. a `TweenInfo` delay ends at the first step whose elapsed time reaches it, and the movement restarts from
   zero at that step (the overshoot, up to one frame, is dropped). Evidence: one scenario only
   (`durations.linear_0.50_delay_0.20`): 0.49 px max with the rule, 13.9 px if the overshoot is kept;
4. after `Cancel()` or a superseding `Play()` in frame c, frame c+1 still shows the step of frame c; later
   frames keep that value.

So the play_clock expectation runs ahead of the engine by `dt_k − (play_t − S_p)`: one frame minus the gap
between the render step and the Heartbeat where `Play()` ran. In this session that gap was 3–5 ms in most
scenarios (lag ≈ 16.5 − 4 ≈ 12.5 ms) and 16–19 ms in seven (lag ≈ 0; those were the segments that already
nearly passed). That is the "~13 ms / ~0.8 frame" and why whole-frame shifts made it worse. INFERRED
mechanism: TweenService steps once per frame after the render-step callbacks, at a frame timestamp that
equals the Last-priority render-step `os.clock()` to within the resolution below. The next run's probes test
this (below).

### Numbers (MEASURED, re-analysis of all 42 scored segments)

| | play_clock (v0) | frame_step |
|---|---|---|
| Alignment τ, median of per-segment least-squares fits | **12.40 ms** (95 % bootstrap CI 11.82–12.83) | **0.006 ms** (CI −0.022…0.043) |
| τ range over segments | −1.5 … 92 ms | −0.85 … 0.91 ms |
| Per-segment max raw px error, median | 10.2 px | 0.50 px |
| Per-segment max raw px error, worst (non-divergent easing) | 104 px (busy 200 ms) | 1.05 px |

- Interval test on every Linear segment (excluding memory_cap, whose frames end mid-overflow): the elapsed
  time implied by each recorded integer offset was compared with `S_(k−1) − S_p`. 5 of 340 frames fall
  outside the implied interval, by at most **0.025 ms**. The 0.1 s tween (0.25 ms per px resolution) and the
  5–40 ms jitter and 200 ms busy-frame scenarios all fit. The play_clock base misses the jitter scenario by
  58 px and the busy one by 104 px.
- The engine `dt` handed to the render step equals the `os.clock` difference of successive samples
  (|Δ| ≤ 0.9 ms per frame over all runs). "Sum of dt from the first step" (the current frame's dt) fits worse than "previous frame"
  (jitter scenario: 32 px vs 0.49 px).
- Frame time in this session: median of run medians 16.56 ms; worst run p95 105.6 ms (busy scenario).

### "Unit exact" was vacuous

Every Position/Size scenario animates offsets only; the UDim scale components never move, so their 0.0
error says nothing. The two scenarios where a 0–1 value really moves (BackgroundTransparency) FAILED on
play_clock (0.05–0.06) and are 0.000 on frame_step. Rotation: 5.6° on play_clock, 0.04° on frame_step.

### Rounding: the probe measured the wrong code path

The runner's `offset_probe` writes `UDim2.new(0, x, 0, 0)` and reads it back: **trunc**. Tween-written
offsets are rounded to **nearest**: with the frame_step base, 3059 of 3079 non-divergent offset samples equal
`round(expected)` (99.35 %), 2124 equal `trunc` (69.0 %). The 20 misses sit within 0.07 px of a .5 boundary,
except Bounce InOut / Back In (≤ 0.6 px) and one Sine InOut frame (1.05 px), not explained. The constructor
probe stays; a new tween probe (below) measures the tween path.

### Property value vs rendered layout

`AbsolutePosition` / `AbsoluteSize` equal origin + the recorded offset in the **same sampled frame** in every
unscaled scenario (0 px, 26 runs). Layout does not add a frame of lag on top of the property. Absolute* is the
layout engine's result; nothing here was captured from the screen, so no on-screen pixel claim is made.

## What changed (kit and analyzer)

- Runner: emits a second engine table `expected_frames_frame_step` (`TweenService:GetValue` at frame_step
  alphas), declares `expected_time_base = "frame_step"`, records `play_frame` and `play_gt` per segment, and
  runs a **tween rounding probe** once per session (`meta.tween_offset_probe`). The v1 probe described here
  (Linear 1 s tweens to ±1, ±2, read at ≥ 0.35 s and ≥ 0.85 s) never saw its tween move in the second run and
  was replaced by v2 (stream tt-probe, below). The v0 `expected_frames` table is kept unchanged.
- Recorder: selectable sampling modes, recorded in `dump.sampling` and `meta.sampling`.
  `render_last` = v0. `render_last+probes` (the build default) = the same main sampler plus the engine game
  clock `time()` as a 6th frame-row column and probe reads of the tweened property at `RenderStep:First`,
  `PreAnimation`, `PreSimulation`, `PostSimulation` and `GetPropertyChangedSignal` (`P` rows). Overhead and
  memory_cap scenarios always run `render_last`, so overhead is measured exactly as before.
- Analyzer: scores every segment on **both** bases and reports both (`segments[].time_bases`); the checks use
  the dump's declared base (`--time-base` overrides; v0 dumps keep play_clock, so old reports reproduce).
  New outputs: alignment τ with 95 % bootstrap CI per segment and per session (`result.timing`), frame-time
  variation (dt median/p95/p99/std/jitter for os.clock, engine dt and game clock), runner-vs-analyzer alpha
  agreement (the runner's eased value is used only where its alpha equals the analyzer's), game-clock
  elapsed agreement, the probe order table, a count of 1-px misses near a rounding boundary, and a layout
  block. One **additional** check: `<seg>.layout_error_px` against the existing `value_px` limit.
- `criteria.json` is unchanged (limits, int-aware rule, require-probe rule). No check was removed or relaxed.

## Independent references

| Reference | Independent of | Status |
|---|---|---|
| Analyzer easing at the analyzer's own frame_step alpha | the runner's `GetValue` | in place (`easing_crosscheck`; divergent for Elastic ×3, Back InOut as before) |
| Engine game clock `time()` per frame | `os.clock` | recorded from the next run; analyzer reports elapsed agreement |
| Probe reads at other frame events | the main sampler's timing | recorded from the next run; shows where in the frame the value changes |
| Absolute* layout | the property value | in place (MEASURED: same frame, 0 px) |
| Tween rounding probe | the constructor probe | v1 failed in run 2 (tween never moved); v2 from the next run |

## What this does not show

- Nothing about the emulator or phones. Nothing about the actual screen image or its presentation time.
- The frame_step rule is fitted to nothing, but it was **found** on this data set; its confirmation is the
  next run. The delay rule rests on one scenario.
- The 1-px misses near a .5 boundary remain failures under the unchanged 0.5 px int-aware rule; whether they
  come from float32 interpolation or µs clock differences is not measured.

## Re-analysis of the existing run (MEASURED, offline)

| Analysis | Verdicts |
|---|---|
| play_clock, criteria.json (the original report) | FAIL 39, INCOMPLETE 1, NO_DATA 1, PASS 3 |
| frame_step, criteria.json (probe = trunc, the wrong path) | FAIL 37, PASS 5, INCOMPLETE 1, NO_DATA 1 |
| frame_step, criteria copy with `offset_rounding: round` (diagnostic only) | **PASS 27, FAIL 15**, INCOMPLETE 1, NO_DATA 1 |

The 15 remaining FAILs: 11 are a single 1 px int-aware miss within 0.1 px of a rounding boundary; 4 are the
divergent easings (Elastic In/Out/InOut, Back InOut) scored with the analyzer's formula because v0 dumps
have no engine values at frame_step alphas.

## PREDICTION for the next 44-scenario desktop run (not measured)

- `tween_offset_probe.mode` = `round`; session alignment τ on frame_step within ±1 ms, on play_clock ≈ 0–17 ms
  depending on where Heartbeat lands.
- Roughly 25–32 PASS. The divergent easings should behave like the others (engine values at frame_step
  alphas); about 8–14 scenarios will still FAIL on a single boundary pixel, and that count will vary run to run.
  memory_cap INCOMPLETE and overhead.baseline NO_DATA as before; the three overhead scenarios unchanged.
- Probes: `PreSimulation`/`PostSimulation` reads in frame k already show main frame k+1's value
  (`share_shows_next_main_value` ≈ 1); `RenderStep:First` shows frame k's value. If the probes show otherwise,
  the INFERRED mechanism above is wrong even if the rule still fits.

## Second run: session 6b2301951212 (MEASURED)

Studio 0.751.0.7511587, Windows 11, desktop, 44 scenarios, the kit with the frame_step base and probes
(place sha256 `8108b684…968a`). Chunks (private run evidence, not in the repository), sha256
`f77b19887460f2402d42f2bcbad22904b036002bcd3f74ab79f8d51d43655f96`.

- **Collected verdicts** (analyzer of that day): FAIL 37, PASS 5, INCOMPLETE 1, NO_DATA 1.
- **Time base confirmed:** session alignment τ on frame_step **0.007 ms** (95 % CI −0.021…0.028; range
  −0.16…0.22 ms over 42 segments); on play_clock 12.36 ms (CI 11.74–12.97). Per-segment max raw px error on
  frame_step: median 0.498 px, worst 1.03 px (play_clock: 10.3 px, 104 px). The prediction (τ within ±1 ms) held.
- **Delay rule:** `durations.linear_0.50_delay_0.20` 0.48 px max raw, τ −0.07 ms (second scenario-run that fits).
- **Probe order** (39 runs with probes): reads at PreAnimation, PreSimulation and PostSimulation (median 10.1–10.2 ms
  after the main sample) and at the next RenderStep:First (16.45 ms after) show the **next** main sample's value in
  every moving frame (share 1.0, 4091 and 1137 frames); `Changed` fires 0.08 ms after the main sample. The tween
  steps before PreAnimation, so the predicted order holds.
- **Layout:** Absolute* = origin + offset in the same sampled frame, 26 of 26 unscaled segments, 0 px.
- **Game clock `time()`** is quantised (steps of 16.67 / 20.83 ms); its elapsed times differ from os.clock's by a
  median 4.3 ms per segment (max 131 ms in the busy scenario), so it is not a sub-millisecond reference.
- Frame time: median of run medians 16.56 ms; worst run p95 97.1 ms (busy scenario).

The 37 FAILs were not engine errors; two tool defects caused them.

## Probe and stall fixes (stream tt-probe)

### D1: the tween rounding probe never saw its tween move

What the v1 probe read (in every dump's `meta.tween_offset_probe.pairs`, MEASURED): all eight reads were **0**,
at elapsed 0.512 s and 0.878 s, for targets +1, −1, +2, −2 (expected 0.46–1.76 px). Its classifier correctly
said `unknown` (a never-moving tween cannot read as trunc), and the analyzer then **silently used the constructor
probe (trunc)**. With trunc the integer-aware px error becomes 1.0 wherever round and trunc differ: value_error_px
FAIL ×39 and layout_error_px FAIL ×26 (raw max ≈ 0.5 px).

Why the tween did not move is NOT measured. The v1 probe differed from every scenario in three ways: its
ScreenGui was `Enabled = false` from creation, its tweens were created before the frames were in the DataModel,
and it ran first, 1 s after load. (Disabling a ScreenGui mid-tween does not stop a tween: `visibility.toggles`
kept moving through `enabled=false`, MEASURED.) v2 removes all three differences.

**v2 probe (kit, needs a new Studio run):** built like a scenario (enabled ScreenGui, frames parented before
`TweenService:Create`, 3 frames to settle, `Play()` from Heartbeat); Linear 1 s tweens from 0 to **+3 and −3 px**;
the offset read on **every frame** at RenderStep Last; raw readings `{frame_step elapsed, v(+3), v(−3)}` dumped in
the meta. Along the way the exact value passes through fractions where round, floor, ceil and trunc give
different integers for both signs. A reading counts only when every rule is constant over ±2 ms and ±0.05 px
(one 60 fps frame at 3 px/s, so a one-frame model error cannot flip it); a rule is chosen only when it fits
**every** counted reading, at least 20 are counted and each other rule is contradicted by at least 3. Otherwise
`unknown` / `not_moving` / `none` with a reason. A second attempt is made only if the first never moved.

**Analyzer:** the tween probe is the only rule source (an owner-set `offset_rounding` in criteria still wins).
A v2 probe is used only when the analyzer's own classification of the raw readings gives the same rule. The
constructor probe is reported, never used for tween values. Without a usable tween probe the rule is inferred
from the frames and flagged (`offset_rounding_source: inferred_not_trusted`); under the unchanged
`offset_rounding_require_probe: true` the integer-aware checks (value_error_px, layout_error_px, start_error,
end_error) are **NO_DATA**, so the scenario is INCOMPLETE, never PASS. Raw px errors are still reported
(`value_errors.px`, `layout.layout_error_px_raw`). Rationale: an inferred rule can hide a timing error (on the
first run's play_clock base, inference picked floor or ceil for 13 segments).

### D2: stall frames after the tween had ended

`stall_frames` counted frames with no recorded change while the expected value "had moved since the run began".
With the trunc rule the expected last step came one frame after the recorded (round) one; every later frame, where
both values already sat at the final value, counted: 23–28 frames (54 in `interrupted.override`). Fix: a frame
whose recorded and expected values are both at the tween's final value is not a stall. A real freeze (the value
stops short of the end) still counts, also past the expected end (test).

The 14 end_error and 6 start_error FAILs were the same rule's doing: under trunc the first and last *visible*
expected steps move by one frame (e.g. −0.0173 s on `durations.linear_1.00`). With round all are 0.000 s. They
are not a time-base mismatch: the integer-aware start/end already use the frame_step frames. The **raw**
`start_expected` / `end_expected` (reported, not used for verdicts while `offset_int_aware` is true) were still
`play_t + delay (+ duration)` on the frame_step base; they now use the first frame whose elapsed is above 0 and
the first frame whose previous step reached the duration (`start_expected_source: frame_step`).

### Re-analysis of the recorded data (offline, not a new run)

Fixed analyzer, `criteria.json` unchanged, `--time-base auto`:

| Run | Before (as collected / earlier analyzer) | After the fixes |
|---|---|---|
| 6b2301951212 (frame_step declared) | FAIL 37, PASS 5, INCOMPLETE 1, NO_DATA 1 | **PASS 5, INCOMPLETE 38, NO_DATA 1, FAIL 0** |
| 6b22d930d181 (v0, play_clock) | FAIL 39, PASS 3, INCOMPLETE 1, NO_DATA 1 | FAIL 4, PASS 3, INCOMPLETE 36, NO_DATA 1 |
| 6b22d930d181 with `--time-base frame_step` | FAIL 37, PASS 5, INCOMPLETE 1, NO_DATA 1 | FAIL 1, PASS 5, INCOMPLETE 37, NO_DATA 1 |

INCOMPLETE here means: no trusted rounding rule, so the integer-pixel checks have no data. Neither run has a
usable tween probe (run 1 has none, run 2's never moved). The 5 PASS on run 2 are background transparency,
rotation and the three overhead scenarios. Run 2 after the fixes: stall_frames worst 1 (0 FAIL), easing
cross-check 42/42 PASS, value_error_unit 41/41, value_error_deg 1/1. Run 1 FAILs on play_clock are the v0 time
base (transparency 0.058, rotation 5.6°, start/end); on frame_step one stall of 2 frames (`easing.elastic_in`).

Diagnostic only, NOT a verdict (criteria copy with `offset_rounding_require_probe: false`, rule inferred per
segment and flagged `inferred`): run 2 → **PASS 26, FAIL 16**, INCOMPLETE 1, NO_DATA 1; the inferred rule is
round in 39 of 39 segments. The 16 FAILs are single 1-px misses (value_error_px 17, layout_error_px 10, all 1.0;
no start, end or stall FAIL). 27 frames miss by one pixel; 24 of them lie within 0.1 px of a rounding boundary,
3 do not (`easing.linear_in` raw 1.03 px, `easing.bounce_out` 0.60 px, `easing.elastic_out` 0.62 px): not
explained, kept as FAIL. Run 1 frame_step: PASS 27, FAIL 15 (as before).

### What the next run must show (PREDICTION)

`tween_offset_probe.version = 2`, `mode = round`, `counted ≥ 20`, every other rule refuted; the analyzer's
`offset_probes.verified = true`. Then roughly the diagnostic table above: about 26 PASS with the remaining FAILs
single boundary pixels that vary run to run. If the v2 probe reports `not_moving` again, the cause is something
other than the three differences above and must be investigated in Studio.

Place for that run: `lune run kit/build_place.luau out/tweentrace-desktop.rbxl --pass desktop --overwrite` →
39811 bytes, sha256 `f423ba8efc374a664ab5dd64e59ce4cb83b52db6892730dd41a085d8f98e0c67` (reproducible build).

## Third run: session 6b2306929799 (MEASURED, final)

Studio 0.751.0.7511587, Windows 11, desktop, 44 scenarios, Play (F5) pressed by the owner, place built from
the kit with the v2 tween probe and the stall fix (place sha256
`f423ba8efc374a664ab5dd64e59ce4cb83b52db6892730dd41a085d8f98e0c67`). `criteria.json` unchanged.

| Run | Kit / analyzer | Verdicts |
|---|---|---|
| 6b22d930d181 | original | PASS 3, FAIL 39, INCOMPLETE 1, NO_DATA 1 |
| 6b2301951212 | frame_step time base | PASS 5, FAIL 37, INCOMPLETE 1, NO_DATA 1 (v1 probe never moved, trunc fallback) |
| 6b2306929799 | + v2 tween probe, stall fix | **PASS 32, FAIL 10, INCOMPLETE 1, NO_DATA 1** |

- **Alignment τ (frame_step):** median 0.0095 ms, 95 % CI −0.0046…0.0299 ms (run 2: 0.007 ms; old play_clock
  base: 12.4 ms).
- **Rounding rule:** `round`, from the v2 tween probe (version 2, verified by the analyzer's own
  classification of the raw readings; floor, ceil and trunc each refuted 42–44 times), used for all 39 moving
  segments. The constructor probe still reads trunc and is reported only.
- **The 10 FAILs:** `value_error_px` (and `layout_error_px` in 6 of them) measured 1.0 px against the 0.5 px
  limit; the analyzer counts 13 one-pixel mismatches near a .5 rounding boundary. Scenarios:
  durations.linear_0.10 / 0.50 / 1.00, easing.quad_out, easing.back_inout, easing.bounce_inout,
  properties.size, overlapping.two_properties, dropped_frames.busy_200ms, visibility.toggles.
- **Other checks:** start_error and end_error 0 s, stall_frames 0 in all 42, easing cross-check 42/42
  (worst 0.128 against the 0.2 tolerance), value_error_unit worst 0.00029, value_error_deg worst 0.0085°,
  overhead callback p95 ≤ 0.39 ms, frame p95 delta ≤ 0.18 ms.
- `memory_cap.rows_500_props_50` INCOMPLETE and `overhead.baseline` NO_DATA, by design.
- The predictions above held in direction: the v2 probe moved and gave `round`; the count of boundary-pixel
  FAILs (10) is inside the predicted 8–14.

**Not relaxed.** The 0.5 px rule was not changed. Whether the pixel criterion should be integer-aware at a
rounding boundary is the owner's decision (pending). Until then TweenTrace is not frame-accurate overall:
alignment is within about 0.01 ms on desktop Studio, and 10 scenarios still fail by one pixel. Emulator and
physical phone: not run.

## Rounding-aware evaluation mode (stream tt-roundmode, offline, no new Studio run)

Strict mode stays the default and the verdicts of record. The analyzer now also has an **opt-in**
mode, `analyze --eval-mode rounding-aware`, that asks one narrower question: could the engine's own
round-to-nearest legitimately have stored the recorded integer, given how precisely we know the
continuous value it rounded? Code: `analyzer/tweentrace_analyzer/roundaware.py`; tests:
`analyzer/tests/test_roundaware.py`.

### Rule

A frame's integer offset component is excused only when **all** of these hold:

1. the scenario is scored on the frame_step time base;
2. the rounding rule comes from the v2 tween probe and the analyzer verified it
   (`offset_probes.verified`); otherwise the mode returns exactly the strict checks, including
   NO_DATA / INCOMPLETE;
3. the recorded integer g differs from the strict expectation Q(v) by **exactly one** step;
4. u < 0.5 px (a band of half a pixel or more would excuse any one-pixel error: that is not a
   rounding argument, so such frames stay FAIL and are counted as `band_too_wide`);
5. g ∈ Q([v − u, v + u]): a rounding boundary lies within u of the expected value v.

Nothing else changes: raw (non-integer) errors, start/end, stall, unit, degree, easing cross-check,
overhead, overflow and UIScale checks are the strict ones. `layout_error_px` accepts origin + g only
in a frame where the property value g itself was excused. No limit in `criteria.json` changed.

### Derivation of u (per frame, from measured quantities only)

u = u_timing + u_float.

**Timing.** The expected value of frame k is v(e_k), e_k = S_(k−1) − S_p (os.clock). The engine
evaluated the curve at an elapsed time that may differ from e_k by up to

T = T_align + T_jitter + T_quantum,

- **T_align**: the largest |bound| of the session's 95 % bootstrap CI of the frame_step alignment τ
  (median over segments). It is at least the CI half-width and also covers a non-zero centre.
  Fallback for sessions with fewer than 3 segments: the largest |bound| of the segments' own CIs.
- **T_jitter**: the 95th percentile, over the scenario run's frames, of
  |(S_k − S_(k−1)) − engine_dt_k|, the os.clock frame time against the engine's own frame time
  (the dt column). With E_k the engine's frame time and S_k = E_k + d_k, this mismatch is
  d_k − d_(k−1), and the error of an elapsed time S_(k−1) − S_p is d_(k−1) − d_p: both are
  differences of two per-frame sample offsets and share one distribution, so its p95 bounds the
  per-frame elapsed error at the same 95 % level as T_align.
- **T_quantum**: the os.clock resolution, measured as the coarsest power-of-ten grid every frame
  timestamp lies on (1e−7 s in all three sessions); an elapsed time is a difference of two
  quantised reads.

u_timing = max |v(e′) − v(e_k)| over e′ ∈ {e_k ± T, e_k ± T/2} (the analyzer's easing; at
T ≈ 0.1 ms the curve is locally linear, so this is |dv/dt|·T).

**Float.** The engine computes v = a + (b − a)·w, w = ease(α), α = e/duration, in float32
(INFERRED; the bound holds for double too). With unit roundoff U32 = 2^−24 per operation:

u_float = U32 · (2|b − a||w| + |v| + K_EASE·|b − a|·max(1, |w|) + 2|dv/dα|·α),

terms: the subtraction and product (2|b−a||w|), the final sum (|v|), the easing function itself
(K_EASE = 8 roundoffs, an assumption: a few float32 operations; the max(1, |w|) absolute term covers
cancellation such as Sine's 1 − cos near 0) and the division for α (2|dv/dα|α). a and b are integer
offsets, exact in float32 below 2^24. At 400 px this is about 3e−4 px: it matters only for values
that sit essentially on a boundary.

u is computed for each mismatched frame from these quantities; the recorded values do not enter it
(T_align uses the raw residuals of every moving frame component of the session, 1,977 in the final run, of which the mismatches
are 14).

### Validation on independent synthetic fixtures (tests, generated in `test_roundaware.py`)

The generator is separate from the analyzer: easing from `tests/synth.py`, os.clock samples on a
1e−7 s grid, engine frame times E_k = S_k + d_k with d_k uniform in ±J (known), the value of frame
k = floor(v(E_(k−1) − E_p) + 0.5), optionally in float32, and injected whole-pixel errors.

| Fixture | Strict | Rounding-aware | What it shows |
|---|---|---|---|
| J = 0, double engine (4 easings) | PASS 4 | PASS 4, 0 excused, checks identical | with zero jitter the mode equals strict |
| J = 0, float32 engine, 3 frames placed 1e−6 px below a .5 boundary | FAIL | PASS, exactly those 3 frames excused, each with distance ≤ u_float | the only zero-jitter difference is the exact-boundary float case |
| J = 0.05 ms and 0.2 ms, 4 easings | FAIL (timing flips) | every excused frame is a true rounding of the true value, distance ≤ u < 0.5; of the flips with u < 0.5 at least 80 % are excused | excused only in band; u is not too small |
| + injected ±1 px at frames > 0.3 px from a boundary | FAIL | FAIL, those frames `no rounding boundary within u` | out-of-band 1-px errors stay FAIL |
| + injected 2 px at the frame nearest a boundary | FAIL | FAIL, `more than one step` | a 2-px error is never excused |
| J = 5 ms on an 800 px/s tween | FAIL | FAIL, `band_too_wide` | a wide band excuses nothing |
| unverified probe / no probe / play_clock base / `offset_int_aware: false` | — | identical to strict | preconditions |

### Re-analysis of recorded data (offline; recorded files and past reports unchanged)

Same analyzer, `criteria.json` unchanged, `--time-base auto`. Strict tables are pinned by
`test_strict_verdict_tables_of_the_recordings_are_pinned` (runs when `TIG_TT_RECORDINGS` points at
the private run folder).

| Session | Strict (verdicts of record) | Rounding-aware (opt-in) | Why |
|---|---|---|---|
| 6b2306929799 (final) | PASS 32, FAIL 10, INCOMPLETE 1, NO_DATA 1 | **PASS 41, FAIL 1**, INCOMPLETE 1, NO_DATA 1 | 13 value frames excused (8 layout frames follow them); 1 frame unexplained |
| 6b2301951212 | PASS 5, INCOMPLETE 38, NO_DATA 1 | PASS 5, INCOMPLETE 38, NO_DATA 1 | no verified tween probe (v1 never moved): not applicable, same as strict |
| 6b22d930d181 | PASS 3, FAIL 4, INCOMPLETE 36, NO_DATA 1 | PASS 3, FAIL 4, INCOMPLETE 36, NO_DATA 1 | v0 dump, play_clock base, no tween probe: not applicable |

Final run derivation: T_align = 0.0299 ms (session τ CI −0.0046…0.0299 ms), T_jitter 0.027–0.252 ms
per scenario (median 0.065 ms), T_quantum 0.0001 ms; T = 0.057–0.282 ms (median 0.095 ms). No
mismatch had u ≥ 0.5 px.

Excused frames, final run (value_error_px; X/Y = offset component):

| Scenario | Frame | Comp. | Recorded | Expected v | Strict Q(v) | Distance to boundary (px) | u (px) | u_float (px) | T (ms) |
|---|---|---|---|---|---|---|---|---|---|
| durations.linear_0.10 | 18 | X | 230 | 229.4024 | 229 | 0.0976 | 0.4489 | 2.4e−4 | 0.112 |
| durations.linear_0.10 | 20 | X | 366 | 365.2956 | 365 | 0.2044 | 0.4490 | 2.8e−4 | 0.112 |
| durations.linear_0.50 | 38 | X | 393 | 393.5320 | 394 | 0.0320 | 0.0674 | 2.8e−4 | 0.084 |
| easing.quad_out | 16 | Y | 107 | 106.4962 | 106 | 0.0038 | 0.0397 | 5.6e−5 | 0.103 |
| easing.back_inout | 26 | X | 104 | 104.5075 | 105 | 0.0075 | 0.0335 | 1.1e−4 | 0.062 |
| easing.bounce_inout | 35 | X | 256 | 255.4503 | 255 | 0.0497 | 0.1793 | 1.9e−4 | 0.109 |
| easing.bounce_inout | 37 | Y | 195 | 195.5045 | 196 | 0.0045 | 0.0482 | 8.9e−5 | 0.109 |
| easing.bounce_inout | 41 | X | 287 | 286.4924 | 286 | 0.0076 | 0.0818 | 1.7e−4 | 0.109 |
| properties.size | 31 | X | 237 | 237.5050 | 238 | 0.0050 | 0.0337 | 1.2e−4 | 0.112 |
| overlapping.two_properties | 31 | X | 247 | 247.5178 | 248 | 0.0178 | 0.0655 | 2.5e−4 | 0.065 |
| dropped_frames.busy_200ms | 43 | X | 333 | 333.5099 | 334 | 0.0099 | 0.0421 | 3.1e−4 | 0.084 |
| visibility.toggles | 21 | X | 86 | 86.5002 | 87 | 0.0002 | 0.0365 | 2.6e−4 | 0.073 |
| visibility.toggles | 58 | X | 397 | 397.5364 | 398 | 0.0364 | 0.0366 | 3.5e−4 | 0.073 |

Unexplained, stays FAIL in both modes: `durations.linear_1.00` frame 28, recorded 181, expected
181.5427 (strict 182), distance 0.0427 px > u 0.0370 px.

Caveats (read before quoting the rounding-aware numbers):

- Two excusals are weak. The 0.1 s tween moves 4,000 px/s, so its band is 0.449 px, just under the
  0.5 px cap: almost any one-pixel error in that scenario would be excused. `visibility.toggles`
  frame 58 is excused by 0.0002 px (distance 0.0364, u 0.0366).
- u depends on the session: on the 3-run reduced fixture (`fixtures/desktop-6b2306929799-reduced.txt`)
  T_align is 0.10 ms, the 0.1 s tween's band exceeds 0.5 px and its two frames stay FAIL
  (`band_too_wide`). The mode answers "is this mismatch explained by the measured uncertainty of
  this session?", not "is the engine correct?".
- The tween clock is assumed to be the engine's frame time (INFERRED from the probe order and the
  interval test above); T_jitter would be wrong if the engine used some other clock.
- The float bound is analytic with an assumed K_EASE; it is not measured.
- The 0.5 px strict rule and the strict verdicts stand. Whether the owner adopts the rounding-aware
  reading is the owner's decision (pending).
