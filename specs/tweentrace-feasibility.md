# Spec: TweenTrace feasibility kit (Stream D), v0

**Audience:** the implementer of `luau/tweentrace/`.

**Goal:** build the kit that will **measure, in a new blank Roblox place**, whether an in-engine recorder can capture GUI property timelines accurately and cheaply.
- This phase **prepares** the kit and tests everything that can be tested offline.
- The Studio run itself happens later, in an owner-attended session. Nothing in this stream opens Studio, touches an existing place or game, or claims frame accuracy.

**Public documentation you may use:**
- create.roblox.com/docs: TweenService, TweenInfo, `TweenService:GetValue`, RunService (RenderStepped, PreRender / PostSimulation), GuiObject properties, UIScale, `os.clock`, LogService, HttpService JSON;
- the Lune docs (lune-org.github.io/docs) for offline tests and place building;
- numpy docs.

**Must not use:** any other code that is not in this repository.

## 1. Layout
```
luau/tweentrace/
  src/TweenTrace.luau        recorder module (engine-agnostic core + Roblox adapter)
  kit/Scenarios.luau         scenario definitions (data)
  kit/Runner.client.luau     runs scenarios in Play mode, emits dumps
  kit/build_place.luau       Lune script: writes a NEW blank place file containing the kit
  tests/*.luau               Lune unit tests of the recorder core with a fake clock/instances
  analyzer/                  Python (stdlib + numpy): parse dumps, compute accuracy/overhead, pytest suite
  RUNBOOK.md                 step-by-step for the owner-attended Studio session
  README.md
```

## 2. Recorder requirements (`TweenTrace.luau`)

**API:**
```lua
local rec = TweenTrace.new({maxRows = 200000, clock = os.clock})
rec:track(instance, {"Position", "Size", ...})
rec:start()
rec:mark(label)   -- writes a marker row with the current time
rec:stop()
rec:dump()        -- returns a table
TweenTrace.encode(dump)   -- returns string chunks ≤ 900 bytes, each prefixed "TTRACE|<run>|<seq>/<total>|"
```

**Sampling:**
- Once per rendered frame: bind to a render-step event; document which one and why.
- For each tracked property, record a row **only when its value changed** since the last recorded value, plus the frame's timestamp and frame index.
- Every frame also records a frame row: time and delta time. Gaps (dropped frames) must be visible from these rows.

**Values to record:**
- **UDim2:** scale and offset, both axes.
- **Numbers:** as is.
- **Colour:** RGB.
- **Visible:** as is.
- **Rotation.**
- **Derived:**
  - `AbsolutePosition` and `AbsoluteSize`, so nested `UIScale` effects are captured;
  - **effective visibility**: the object and all GuiObject ancestors visible, and the ScreenGui enabled.

**Time source:**
- `os.clock()` at the render-step callback.
- Also record the engine's frame delta time argument.
- Document the difference between the two clocks.

**Memory cap:**
- When `maxRows` is reached, the recorder **stops**, sets `overflow = true` and records the time.
- It must **never** silently drop rows or keep recording.

**Robustness:**
- A destroyed or reparented instance records a `gone` row and stops tracking that instance.
- An unknown property is an error at `track` time, not a crash during sampling.

**Overhead:**
- `rec:stats()` returns rows, bytes (estimated), and time spent inside the sampling callback: per-frame mean, p95 and max, measured with `os.clock()`.

## 3. Scenarios (`Scenarios.luau`, data only)

Each scenario names:
- the GuiObject(s) to create;
- the tweens: property, from, to, duration, EasingStyle, EasingDirection, delay;
- the start offsets;
- the tracked properties;
- extra actions.

Required scenarios:
1. **Durations:** 0.10, 0.25, 0.50 and 1.00 s; Linear; Position.
2. **Easing styles:** Linear, Quad, Cubic, Back, Bounce, Elastic, Sine × {In, Out, InOut}; 0.5 s; Size.
3. **Properties:** Position, Size, BackgroundTransparency and Rotation, each with Quad Out 0.4 s.
4. **Interrupted:** a 1.0 s tween cancelled at about 0.4 s. Also a tween interrupted by a second tween on the same property, where the second one wins.
5. **Overlapping:** two tweens on different properties of the same object; two objects at once.
6. **Variable frame time:** a deliberate CPU busy-wait of 5–40 ms on a pseudo-random schedule with a fixed seed, during a 1.0 s tween.
7. **Dropped frames:** one busy-wait of about 200 ms in the middle of a tween.
8. **Visibility:** toggle Visible on the object and on its parent during a tween; disable the ScreenGui for 0.2 s.
9. **Nested UIScale:** the object inside frames with UIScale 2.0 and 0.5 (product 1.0) and 1.5; tween Size; `AbsoluteSize` must reflect the product.
10. **Memory cap:** `maxRows = 500` with 50 properties → overflow must trigger and be reported.
11. **Overhead:** 10, 50 and 200 tracked properties on 200 objects animating continuously for 5 s; plus a baseline with the recorder off. Report the frame-time distributions for both.

## 4. Ground truth and analysis (`analyzer/`)
- Expected values are computed **in the engine**: the runner calls `TweenService:GetValue(alpha, style, direction)` for each recorded sample time and emits it in the dump, so the reference is the engine's own easing function. Optionally the analyzer re-implements the Roblox easing formulas from public docs as a cross-check.
- **Per scenario, the analyzer reports:**
  - start-time error: first changed row vs the tween's `Play()` time + delay;
  - end-time error;
  - max and mean value error vs expected, at the sampled times;
  - missing frames (gaps larger than 1.5× median dt);
  - overflow;
  - for overhead scenarios: callback time mean/p95/max, and the frame-time delta vs baseline.
- **Frame accuracy is reported as measured.** The analyzer must not contain thresholds that make "PASS" automatic. It outputs numbers plus a verdict against criteria the owner sets in `analyzer/criteria.json`. Defaults: start/end within 1 frame at the measured median dt; value error ≤ 0.5 px or 0.005 for 0–1 properties.
- **Device labelling:** every run records `device_class`: `desktop-studio`, `emulator` (the Studio device emulator) or `physical` (a real phone in the Roblox client). The analyzer refuses to merge classes. Emulator results are never reported as physical.

## 5. Transport (getting dumps out without a custom bridge)
- The runner prints `TTRACE|…` chunks to Output.
- The analyzer reads either a saved Output text or a Roblox Studio log file given by path. It reassembles by run id and sequence, and verifies chunk count and a checksum (CRC32 or SHA-256 of the JSON) emitted in the last chunk.
- Missing or duplicate chunks → error, never a partial silent parse.

## 6. Offline tests (must pass in this phase)

**Lune** (`tests/*.luau`), with a fake clock and fake instances:

| Area | What it must show |
|---|---|
| Change-only rows | Rows are written only on change |
| Frame rows | Gaps are visible |
| Overflow | Stops exactly at `maxRows` and flags it |
| `gone` | Handling of destroyed instances |
| Unknown property | Error at `track` time |
| Encode/decode | Chunking round-trips, with Unicode-safe chunk boundaries |
| `stats()` | Fields are present |

**Python** (`analyzer/tests/`):
- **Synthetic dumps** made by an independent Python generator: simulate frames with known dt jitter and known easing, using an independent implementation of standard easing formulas.
- Assertions:
  - the analyzer recovers the start and end errors injected by the generator;
  - it flags gaps, overflow, mixed device classes, and missing, duplicate or corrupted chunks;
  - non-ASCII paths work.

**Place builder:**
- `lune run kit/build_place.luau out/tweentrace-feasibility.rbxl` writes a **new** place file containing only the kit.
- Test that the file re-opens with Lune and contains the expected scripts.
- It never reads or writes any other place file.

## 7. RUNBOOK.md (owner-attended session; prepared, not executed)
1. Open the generated **new** place in Studio. Never open an existing game.
2. Run each scenario group in Play mode on desktop.
3. Repeat the representative scenarios in the device emulator, labelled `emulator`.
4. Optionally run on a physical phone, labelled `physical`.
5. Save the Output or locate the log file.
6. Run the analyzer and attach evidence records.
7. Time estimate: about 2–3 h. List the exact clicks from current Roblox docs, with "verify in the current Studio UI" notes where unsure.

## 8. Deliverables
1. The tree above.
2. `docs/measurements/tweentrace-offline.md`: offline test results only. **No accuracy claims.**
3. A `STATUS.md` note.
