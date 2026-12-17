# motion-specs (Luau): `Motion.luau`

Plays named UI motions from the data `tig-motion compile` writes (`MotionTokens.luau`, schema
`tig.motion-tokens/v0`). Python side, token file format and conformance:
`python/motion-specs/README.md`. Spec: `specs/motion-specs.md`.

> Run in Roblox Studio 0.751.0.7511587 with the check kit (`kit/`, `RUNBOOK.md`), session
> `d784fb8e`, 2026-12-16: 4 PASS, 2 FAIL. The two FAILs were a real defect in `Motion` 0.0.0
> (below), fixed in 0.1.0. The fixed module ran once in Studio (session `525bbc77`): **6 PASS,
> 0 FAIL**; `chain_completion` completed at 0.207 s against the 0.200 s spec (+7 ms, inside the
> 20 ms tolerance), press visible (x 196..200). Desktop only; not measured at 30 fps or on
> phones. Tested offline in Lune 0.10.5 with fake instances, a fake TweenService adapter and a simulated engine
> that follows the measured order.

## Layout

| Path | What |
|---|---|
| `src/Motion.luau` | the runtime (no dependencies; the default adapter uses TweenService) |
| `adapters/SpringAdapter.example.luau` | example adapter for a generic spring library: an interface stub, no third-party code |
| `tests/test_motion.luau`, `tests/run_all.luau` | Lune tests with fake instances and a fake adapter |
| `tests/e2e_trace.luau` | offline end-to-end run: compiled tokens, a simulated tween engine, the real TweenTrace recorder, TTRACE lines on stdout (driven by `python/motion-specs/tests/test_lune.py`) |
| `kit/`, `RUNBOOK.md`, `tests/test_kit*.luau` | the blank-place Studio check kit (six engine cases), its builder, log parser and offline tests against a switchable simulated engine (`tests/test_kit_fakes.luau`, defaults = the measured Studio order) |

## API

```lua
local Motion = require(path.to.Motion)
local motion = Motion.new(require(path.to.MotionTokens))        -- adapter? env?
local handle = motion:play("panel.open", frame, { trace = recorder })
handle.tweens          -- per step: { tween, instance, property, step, child, goal, fields, tweenInfo,
                       --            started, chained?, startAt? }
handle:finished(function(state) end)   -- "completed" | "interrupted" | "cancelled"; returns { Disconnect }
handle:cancel()        -- cancels every step's tween; safe to call twice
```

- `Motion.new(tokens, adapter?, env?)`: `tokens` is the compiled table (its `schema` is checked);
  `adapter` defaults to TweenService (created on first play); `env.datatypes` may supply
  `UDim2`, `UDim`, `Color3`, `Vector2` constructors (default: the Roblox globals; tests pass
  Lune's).
- `motion:play(name, guiObject, opts?)`: unknown names raise. `play` first checks everything:
  every target (the object, every GuiObject child for `children` steps), every property exists and
  holds the step's value kind, every goal and `from` value can be built. On any problem it raises
  one error listing them all ("nothing was changed") and has changed nothing: no mark, no `from`
  write, no tween, no live handle cancelled. Only then, in order: with `opts.trace` (a TweenTrace
  recorder) `trace:mark("motion:" .. name)`, before anything changes, so `tig-motion conform` can
  align the recording; supersede; write `from` values; create every tween; play the tweens of
  the first step on each instance property (with their `DelayTime`) and schedule the chained ones
  (next point).
- **Chained steps** (a later step on the same instance and property as an earlier one, such as
  `button.press` step 2): its tween is created at `play` with `DelayTime` 0 (`chained = true`,
  `startAt` = its delay in seconds after `play`) and is Played only when both its time has come
  (`adapter.schedule`, `task.delay` in the default adapter) and the earlier step on that property
  has ended (Completed, or Cancelled by other code). It is never played while the earlier step
  runs, so the engine's conflict rule never cancels Motion's own earlier step. Steps on other
  properties, and children's staggered steps (one step per child property), keep `DelayTime`.
  Goals and `from` values are still resolved at `play`. An adapter with no `schedule` keeps the
  0.0.0 behaviour (every tween played at `play` with its `DelayTime`), which is only right for a
  library that does not cancel a running tween when a delayed one is played.
- **Supersede:** a live handle of the same `Motion` object that animates any of the same
  instance properties (the same motion replayed, or another motion overlapping it) is stopped
  first: its tweens are cancelled and it ends `interrupted`. A handle on other properties keeps
  playing.
- **Play-time rules:** `from` (first step on a property) is written when `play` is called; `by`
  steps add their offset to the value the property has when the step starts (the rest value or
  `from` for the first step, the previous step's target for later ones), resolved at `play`. The
  rest value is the property's value when no handle of this `Motion` is animating it; when a
  replay supersedes a live handle, the rest value that handle captured is used, so pressing a
  button repeatedly mid-motion never drifts its size;
  Color3 offsets are added per component. Steps with `target = "children"` play on each GuiObject
  child (non-GuiObjects such as layouts are skipped), ordered by LayoutOrder, then Name (byte
  order), then GetChildren order; child *k* (0-based) gets `stagger.children * k` extra delay.
  Tweens are created in step order, then child order.
- `handle:finished` fires once, with the handle's final `state`: `completed` when every step's
  tween reported `Completed`; `interrupted` when every step's tween has ended but at least one
  ended `Cancelled` by something other than this handle (another tween on the property, the
  instance destroyed, other code calling `Cancel`), or when a newer `play` superseded the handle;
  `cancelled` on `handle:cancel()`. Events after the handle ended are ignored. With no tweens (no
  children) it finishes at once (`completed`). A chained step whose earlier step was interrupted
  still starts at its time (the handle then ends `interrupted` when it ends).
- `handle:cancel()` and a superseding `play` also drop chained steps not started yet: their
  scheduled start is cancelled and their tween is never played (it is not `Cancel()`ed either,
  so its `PlaybackState` stays `Begin`).

## Adapter contract

```lua
adapter = {
	create = function(instance, tweenInfo, goals) return tweenLike end,
	tweenInfo = function(fields) return tweenInfo end,   -- optional
	schedule = function(seconds, fn) return cancel end,  -- optional: run fn once, `seconds`
	                                                      -- from now; cancel() (optional) drops it
}
-- fields = { Time, EasingStyle, EasingDirection, RepeatCount = 0, Reverses = false, DelayTime }
--          (style and direction as Roblox enum NAMES; without tweenInfo the adapter gets fields)
-- goals  = { [property] = value }  (UDim2, UDim, Color3, Vector2 or number)
-- tweenLike: :Play(), :Cancel(), .Completed:Connect(function(playbackState) end)
--            (Completed with "Completed" or Enum.PlaybackState.Completed counts as done)
```

The default adapter calls `TweenInfo.new(Time, Enum.EasingStyle[style], Enum.EasingDirection[dir],
RepeatCount, Reverses, DelayTime)` (parameter order from the TweenInfo reference),
`TweenService:Create`, and `schedule` = `task.delay` with a cancel flag. `adapters/SpringAdapter.example.luau` shows a library with no duration or
easing: `Time` becomes a frequency, the style a damping ratio, `DelayTime` is scheduled by the
caller's `schedule` function (`task.delay` in Roblox). It is an example of the contract only.

## Tests

```
lune run tests/run_all.luau       # from luau/motion-specs
lune run tests/test_kit.luau      # the check kit's offline tests (set TIG_LUNE for the builder tests)
```

## Measured in Studio (session `d784fb8e`, Studio 0.751.0.7511587, 2026-12-16)

Kit 0.1.0 with `Motion` 0.0.0, a new blank place (sha256 `27b7614d…687a`), desktop Studio Play
mode. Source: the run's Studio log and its `MOTION|` lines (private run evidence, not in the repository).

| Case | Verdict | What it measured |
|---|---|---|
| `tween_conflict` | PASS | Tween Conflict (docs rule) **confirmed**: a plain tween started mid-step cancels the step (PlaybackState Cancelled, Completed fired Cancelled at 0.609 s), the handle ends `interrupted`, the final Size is the plain tween's goal |
| `delayed_start_value` | PASS | A delayed tween reads its start value **when its delay ends** (23 playing samples between 200 and 300, none below 200) |
| `two_motion_instances` | PASS | Two `Motion.new` objects on one property: the engine cancels the first (`interrupted`), the second ends `completed` on its goal |
| `completion` | PASS | One-step, three-property play ends `completed` at 0.400 s (spec 0.400) with exact end values |
| `chain_completion` | **FAIL** | `button.press` (two steps on Size) ended `interrupted` at 0.198 s; Size stayed 200 on all 14 frames (`min_x = max_x = 200`): the press never showed |
| `tween_conflict_chain` | **FAIL** (timing) | step 1 was already Cancelled at 0.033 s, before the plain tween: the same cause |

**The defect (Motion 0.0.0).** `play` started every step's tween at once and delayed the later
ones with `TweenInfo.DelayTime`. In the engine a **delayed** tween on the same property cancels
the running earlier tween **when it is Played**, not when its delay ends. So step 2 cancelled
step 1 on the first engine update, then (reading its start value at delay end) tweened 200 to
200. Every spec with two or more steps on one instance property was affected. The offline tests
missed it because their simulated engine applied the conflict at delay end.

**The fix (Motion 0.1.0).** Chained steps are scheduled instead of delayed (API, "Chained
steps"). The kit's simulated engine now defaults to the measured order (conflict at Play, applied
on the next engine update, so a watcher connected right after `play` still sees it; start value
at delay end; deferred Completed events); with an adapter that has no scheduler it reproduces
the Studio lines exactly (`chain_completion` FAIL `min_x=200 max_x=200 reason=interrupted`,
`tween_conflict_chain` FAIL `timing: step 1 had ended (Cancelled) at 0.033 s`), and with the fix
both cases PASS in every in-frame order tried (timers before or after the tween update, chained
start before or after the previous step ends, deferred or immediate events).
**Studio re-run still to do** with the rebuilt place (`out/motion-specs-kit.rbxl`; its `_start`
line says `motion=0.1.0`).

## Limits

- **Added latency of a chained step (frame-quantized).** A chained step starts on the first
  frame at or after its time (`task.delay` resumes on a frame) *and* after the earlier step's
  Completed event has run, then moves from the next engine update: up to one frame later than a
  tween started exactly at its time (< 16.7 ms at 60 fps, < 33.3 ms at 30 fps). Its duration is
  kept, so its end moves by the same amount; the curve itself is exact. In the kit's simulated
  engine (which also starts delayed tweens on a frame) the fixed `button.press` finishes on the
  same frame as a one-step motion of the same length. In `tests/e2e_trace.luau` with the
  scheduler on (that engine starts delayed tweens *between* frames, at their exact time),
  `tig-motion conform` gives step 2 `start_error` 16.7 ms (PASS, `start_ms` 20); `end_error`, when
  Lune's truncated pixels resolve it, was 21 to 30 ms in 2 of 5 play phases tried (FAIL against
  `end_ms` 20) and `NO_DATA` in the other 3. Whether Roblox's own delayed start is frame-quantized
  (then the added latency is about zero) is not measured: the Studio re-run's
  `chain_completion finished_at` against `spec_end=0.200` will show it.
- The first step on a property still uses `DelayTime`; by the measured rule a delayed first
  step cancels other code's running tween on that property when `play` is called, not when its
  delay ends.
- Validated tokens never overlap steps on one property (`STEP_OVERLAP`); with unvalidated
  overlapping tokens a chained step waits for the earlier step to end instead of taking over.
- No repeat/reverse, no per-step callbacks, no pause/resume.
- Only handles of the same `Motion` object supersede each other; two `Motion.new` instances on
  one property rely on the engine's conflict rule (measured: it works, see above).
- Not measured in Studio: Studio on macOS, phones, `children` stagger targets, Color3/number
  chained steps (the rule is per property, so the fix applies the same way).
- The optional demo place builder for the attended TweenTrace session (spec §5 "Runtime") is not
  written.
