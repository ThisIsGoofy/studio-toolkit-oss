# TweenTrace feasibility kit: offline results

**Scope:** offline tests and a Lune-only cost indication. **No accuracy claims.** Nothing here ran
in Roblox Studio or the Roblox client; frame accuracy and in-engine overhead are unmeasured.

- **Date:** 2026-12-16
- **Platform:** Windows 11 (the owner's PC; CPU model not recorded), Lune 0.10.5, Python 3.12.16,
  numpy 2.5.5, pytest 9.2.0
- **Label:** VERIFIED = we ran it, on this platform, with these commands.

## 1. Offline tests (VERIFIED)

| Suite | Command (from `luau/tweentrace/`) | Result |
|---|---|---|
| Lune recorder, transport, scenarios, runner core, place builder | `TIG_LUNE=<lune> lune run tests/run_all.luau` | 42 passed, 0 failed (after the automation task; 38 after the review fixes; 29 before) |
| Python analyzer, with the Lune interop test | `cd analyzer && TIG_LUNE=<lune> python -m pytest -q` | 129 passed (after the automation task; 94 after the review fixes; 60 before) |
| Python analyzer, without Lune | `cd analyzer && python -m pytest -q` | 123 passed, 6 skipped (the interop and launcher tests need `TIG_LUNE`) |
| Place builder | `lune run kit/build_place.luau out/tweentrace-feasibility.rbxl` | wrote a 24,273-byte place (28,427 bytes after the review fixes); re-opened by the test with Lune, 4 scripts after the review fixes, empty Workspace. After the automation task, `--pass desktop` writes 29,923 bytes |
| Launchers, dry run (never opens Studio) | `powershell -NoProfile -ExecutionPolicy Bypass -File launch.ps1 -DryRun`; `sh launch.sh --dry-run` (Git Bash) | build, `PLACE:` line with the full path, collect run against a synthetic log: tested in `analyzer/tests/test_launchers.py` (5 passed). The real Studio opening is NOT RUN |

Test names per requirement are in the analyzer and Lune test modules.

Scenario time per session (computed from `kit/Scenarios.luau` with `Scenarios.endTime`, not
measured): `all` = 44 scenarios, 69.9 s; `representative` = 13 scenarios, 24.5 s. Printing and the
0.5 s pause between scenarios come on top.

## 2. Recorder core cost under Lune (VERIFIED as a Lune measurement; NOT a Roblox number)

Command: `lune run tests/bench_recorder.luau 3000` (3 runs, ranges shown). Per frame, the time
spent inside the sampling callback, measured with `os.clock()`; 3,000 frames after 200 warm-up
frames. Fake instances hold `@lune/roblox` `UDim2` values, one tracked `Position` per instance.

| Tracked properties | Values change | Mean µs/frame | p95 µs/frame | Max µs/frame | Mean µs per property |
|---|---|---|---|---|---|
| 10 | every frame | 15.6–17.8 | 32.5–41.3 | 317–602 | 1.56–1.78 |
| 10 | never | 3.2–4.1 | 4.3–10.4 | 122–254 | 0.32–0.41 |
| 50 | every frame | 87.6–113.8 | 210.2–342.4 | 1,660–14,788 | 1.75–2.28 |
| 50 | never | 15.7–27.8 | 19.8–61.3 | 279–1,591 | 0.31–0.56 |
| 200 | every frame | 359.0–534.1 | 888.5–1,218.3 | 8,629–25,708 | 1.79–2.67 |
| 200 | never | 63.3–68.6 | 87.0–101.2 | 426–605 | 0.32–0.34 |

Reading it:
- The cost is roughly linear in tracked properties: about 0.3 µs per unchanged property and
  about 1.5–2.7 µs per changed property (row allocation and value encoding) in Lune.
- Max values include garbage-collection and OS scheduling spikes; the spread between runs was
  large on a busy desktop. An earlier set of runs on the same code before the byte-estimate change
  gave 283.8–295.9 µs mean for 200 changing properties.
- **Excluded:** the engine's own property reads. In Roblox, `inst[prop]` crosses into the engine,
  and `AbsolutePosition`/`AbsoluteSize` may trigger layout. In-engine cost is a TARGET for the
  Studio session (`overhead.*` scenarios), not a result.

After the review fixes (NaN-aware change detection), 2 more runs: mean per frame 12.9–16.0 µs
(10 changing), 64.9–84.1 µs (50), 260.5–263.3 µs (200); unchanged 3.0–3.3 / 12.6–15.2 /
50.3–51.0 µs. These are within the ranges above.

## 3. Dump size (VERIFIED in Lune)

Shape of `overhead.props_200`: 200 properties changing every frame for 300 frames.

| Rows | JSON in chunk lines | `TTRACE|` lines | `stats().bytes_estimated` | Lune encode time |
|---|---|---|---|---|
| 60,300 | 2,946,254 bytes | 3,276 | 2,804,292 (−4.8 %) | 0.20–0.28 s |

So the runner prints about 3,300 lines for that one scenario. Whether Studio's Output or log keeps
all of them is unverified (see the RUNBOOK's risks).

## 4. Findings from offline work

- **UDim offsets are integers** in Lune's `UDim2` type: a value set to 110.13 px reads back as
  110 (the runner's rounding probe classifies Lune's rule as `trunc`; test
  `lune_udim2_rounding_is_probed`). The cross-language test showed raw value errors up to 0.8 px against a float expectation.
  If the engine behaves the same (INFERRED, to verify), the 0.5 px value criterion would fail from
  storage alone against a float curve. The analyzer reports both `px` and `px_int_aware`; since the
  automation task the default is `offset_int_aware: true` with the runner's probe as the source of
  the rounding rule (`offset_rounding_require_probe: true`: no probe gives `NO_DATA`, not a guess).
- **Published easing formulas disagree** for Back InOut (overshoot ×1.525 or not) and Elastic
  InOut (period 0.45 or 0.3). Value errors therefore use the engine's `TweenService:GetValue`
  values from the runner; the analyzer's own curves are only a cross-check.
- **Lune 0.10.5:** the standard `io` library is absent (stderr goes through `@lune/stdio`); every
  other API the kit needs (`@lune/roblox` serialize/deserialize place, `@lune/luau` compile,
  `@lune/serde` JSON, `@lune/fs`, `@lune/process`) was present.
