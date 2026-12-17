# Changelog

All notable changes are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions are
provisional, and every package still reports version `0.0.0` in its metadata.

## Unreleased

### Security
- `tools/scan_staged.py` no longer prints any part of a detected secret (it printed up to 80
  characters of the matching line, or the first 12 characters of a joined literal). Findings now
  give the file, line and kind only. Found by CodeQL ("clear-text logging of sensitive
  information") after the repository was made public.

## 0.1.0-beta - 2026-12-17 (first public beta)

The first published version. Everything below was written between the foundation and this beta
on the integration branch. All of it is offline-tested on Windows 11; Roblox Studio results are stated per
product. The Codex cross-provider review is pending for every component.

### Foundation
- Added frozen shared contracts v0 (time base, result envelope, exit codes 0-7, CLI conventions,
  path safety, resource bounds) and additive clarifications v0.1 and v0.2.
- Added engineering standards, the independent-implementation procedure (procedural isolation
  only; `docs/CLEAN_ROOM.md`), the dependency audit, `PROVENANCE.md`,
  behavioural specs for every product, and a cross-platform CI workflow (authored then; first run for 0.1.0-beta).
- Added `tools/scan_staged.py` (secret, private-path and import scan) and
  `tools/check_provenance.py`.
- Added `tig.py`, a no-install launcher: `python tig.py <tool> ...` runs any of the seven Python
  command-line tools from source with the same entry point and exit codes as the installed command.

### Media Core (`tig-media`)
- Added video commands `probe`, `scan`, `motion-events`, `frames`, `sheet` with PTS-exact times.
- Added audio commands `audio-info`, `first-sound`, `onsets`, `loudness` (BS.1770-4 / EBU R128),
  `true-peak`, `av-offset`.
- Added `--out FILE` for every command whose `--out` is not a folder, a global `--json`, coded text
  errors, and UTF-8-with-BOM / UTF-16 JSON input for `--visual-events`; added `frames --max-outputs`.
- Fixed: mid-stream resolution changes, nested ffmpeg log prefixes, edit-list and start-offset
  files reported as truncated, `%d` in paths, the VFR flag, output write failures, invented PTS,
  uncounted demuxer damage; truncated MPEG-TS now detected when cut inside a packet; decode errors
  that ffmpeg 9 glues onto other log lines are reconciled from its end-of-run statistics.
- Changed: K-weighting filter constants are now derived from the BS.1770-4 coefficient table (they
  had been written from memory), with a test forbidding the old values; partial channel masks,
  >4 GiB WAV sizes, zero data sizes, onset feed-size independence and the `.wav` ffmpeg fallback
  fixed.
- Changed: test media is generated in the system temp folder (or `TIG_MEDIA_TEST_DIR`), not in the
  repository.

### Evidence (`tig-evidence`)
- Added `new`, `validate`, `verify` (identity, build, independent re-measurement) and `run-receipt`,
  the record schema and a verifier registry.
- Fixed: quadratic parsing of hostile strings; `verify --check-build` running repository git
  filters; build mismatches exiting 0; unsafe schema path pattern; 8.3 short names; directories as
  artifacts; unbounded tolerances; an empty `--root`; run-receipt program resolution on Windows
  virtual environments; batch-shim injection.
- Security: verifiers now see private snapshots re-hashed afterwards (check-then-use race).
- Changed: an unsafe `--artifact` path is `ARGUMENT_INVALID` (it was `OUTPUT_UNSAFE`).

### Knowledge Tools (`tig-kb`)
- Added `lint`, `install`, `uninstall`, `doctor`, `bench`.
- Fixed 14 review defects, including batch-shim injection, a regex blow-up on hostile notes
  (replaced by a linear scanner), doctor scoring by `SOURCE:` lines, process-tree kill, exact
  uninstall, code-fenced markers, strict `kb.json`, lint exit 3.
- Security: Windows batch names ending in `.`/space or holding `::$DATA` refused; unsafe Unicode
  refused in install text.
- Added: `uninstall --marker` defaults to `kb`; files created by `install --create` are deleted
  when only the block was in them; `--clean-backups`; tests use the system temp folder.

### Video Analysis MCP (`video-mcp`)
- Added a stdio MCP server with 14 tools (Media Core delegation, ffmpeg scene/black/frozen/silence
  filters, `qc`, gated `describe_frames` with approvals and a ledger).
- Fixed 11 review defects (surrogate-safe framing, one response per id, strict `qc`, held input
  handles with `INPUT_CHANGED`, file-locked ledger and spend record, output caps and cleanup,
  open-ended black at end of stream, bounded queue, fresh-checkout tests).
- Security: forged ffmpeg log lines ignored (per-run instance tags); UNC paths refused before any
  filesystem call; frames cap enforced whatever the container says; the server exits soon after
  stdin closes, cancelling queued and running calls.
- Changed: input paths outside the roots, on network shares or devices are `ARGUMENT_INVALID` with
  a `details.reason` (they were `OUTPUT_UNSAFE`); README set-up for Claude Code and Codex and a
  cleanup section added.

### TweenTrace
- Added the recorder, 44 scenarios, an automatic runner, a blank-place builder, the analyzer
  (`analyze`, `collect`), strict `criteria.json`, launchers and a RUNBOOK.
- Fixed 10 review defects (per-frame value scoring and stall metric, quantisation-aware timing,
  contradicted device labels refused, Unicode transport agreement, NaN change detection, nested
  UIScale case, recorder-off baseline).
- Security: easing cross-check; chunk-count, digit and log-size caps; builder refuses linked `out/`;
  launcher refuses unsafe path arguments and opens Studio directly (the first real run showed the
  file-association route fails).
- Added: launcher preflight (exit 4 before building if numpy or Lune is missing), `collect --log`
  with a missing file is exit 2 at once, Lune suites skip place tests with a reason when
  `TIG_LUNE` is unset.
- Fixed the expectation time base: the engine starts a tween at the render-step time of the frame
  in which `Play()` ran and shows the previous frame's step (frame_step base); the old base was
  about 12.4 ms ahead. Both bases are reported; the dump declares which one the checks use.
- Added optional sampling probes (engine game clock, reads at other frame events) and an additional
  `layout_error_px` check against the existing `value_px` limit.
- Added the v2 tween rounding probe (built like a scenario, read every frame, re-classified by the
  analyzer). The analyzer no longer falls back silently to the constructor probe's trunc rule:
  without a verified tween probe the integer-pixel checks are NO_DATA (INCOMPLETE, never PASS).
- Fixed the stall check counting frames after the tween had ended.
- Desktop Studio runs with `criteria.json` unchanged: run 1 PASS 3 / FAIL 39, run 2 (frame_step)
  PASS 5 / FAIL 37, **run 3 (v2 probe) PASS 32 / FAIL 10** (each with 1 INCOMPLETE, 1 NO_DATA of
  44). Alignment within about 0.01 ms; the 10 FAILs are one-pixel misses near rounding boundaries
  against the 0.5 px rule (owner decision pending; not frame-accurate overall).

### CameraLease
- Added the lease module, Roblox adapter, offline tests, an 11-case runtime kit and a log parser.
- Fixed 7 review defects (kit verifies applied state, pending restore survives a missing camera,
  atomic acquire, never a nil subject, anchored parser lines with count checks, `--out` folder
  error, builder refuses links).
- Security / real run: earlier failing sessions can no longer be hidden; log-file results are
  unauthenticated; Studio 0.751's `[FLog::CreatorOutput]` prefix recognised; unrecognised markers
  are partial, not empty; `--out` cannot escape through a junction.
- Fixed: after a respawn the subject is restored to the current local Humanoid; the `respawn`
  trigger waits (at most 2 s, on render steps) for the new Humanoid (found in the first Studio run,
  10 of 11, where the subject was restored one frame late).
- Added `Released(reason, info)` / `lease.releaseInfo` (what was restored), `RestoreSettled`, and
  kit 0.3.0: 18 cases (7 new), respawn modes `double`, `slow`, `clear`, a per-session nonce on every
  line; the parser checks session binding (log files stay unauthenticated).
- Desktop Studio run of kit 0.3.0: 18 of 18 PASS (parser status `partial`, log file).

### Roblox Inspector
- Added `tree`, `assets`, `bounds`, `gui`, `stats`, `scripts` for place and model files via Lune.
- Fixed 10 review defects (explicit nulls, non-Content asset ids, URL forms, kinds, bounded output,
  duplicate and empty name paths, control-character escaping, CLI edge cases, `UNSET_PROPERTY` as
  info, unknown classes) and added `.rbxlx` prolog handling.

### Motion Specs (`tig-motion`, `Motion.luau`)
- Added `validate`, `compile`, `conform`, `diff` and the Luau `Motion` player.
- Fixed 9 review defects (end error from the last change frame, rounding never inferred,
  interrupted handles, replay supersede, atomic play, all tokens resolved, `--fail-on-fail` exit 7,
  INCOMPLETE verdict, typed easing reference points).
- Added a blank-place Studio check kit with six engine cases and its parser.
- Fixed: same-property chained steps are now played after the earlier step ends (found in Studio:
  the two-step press animation never showed); confirmed 6/6 in a desktop Studio rerun.
- Added a global `--json`.

### Asset Readiness (`tig-asset`)
- Added offline GLB/glTF/OBJ/FBX-header/PNG/JPEG checks against sourced Roblox import rules and an
  import experiment kit: 16 boundary assets plus a manifest, with RUNBOOK steps (prepared, not run;
  postponed by the owner).
- Fixed 5 review defects (anchored format detection, whitespace OBJ split, sanitised copied values,
  normalised indices refused, strict rules validation) and added Windows device-name refusals.

### Studio Skills
- Added six skills: `measure-ui-motion`, `verify-camera-restoration`, `inspect-place-before-merge`,
  `media-qc-before-publish`, `asset-import-preflight`, `independent-review`, each with an offline
  dry run.
- Fixed 16 review defects, including strict receipt confirmation, literal SKILL.md execution in dry
  runs and owner-approval steps for outside review.
- Security: repro commands are plain only in an allowlisted form; custom asset rules never READY;
  mismatched place results refused; every skill says to quote path placeholders.
- Changed: skills are portable (`${CLAUDE_SKILL_DIR}`, `$TIG_TOOLKIT`), work from another
  project's `.claude/skills/` or `.agents/skills/`, and `asset-import-preflight` needs no install.

### Network audit (all offline tools)
- Security: network paths on the command line refused before any filesystem call in every CLI
  (Windows); links to a network location inside video-mcp roots, evidence roots and artifacts and
  asset references refused before `realpath`; mapped network drives recognised; HLS/DASH/IMF/
  ffconcat/SDP/AviSynth inputs refused before ffmpeg; `GIT_NO_LAZY_FETCH=1` for git in the
  repository tools and evidence (findings N1-N5).
- Added a pytest network guard (`tools/tests/netguard.py`) and an opt-in CI step that reruns every
  suite under it.

### Demos
- Added offline demos: reference vs candidate animation, video and audio analysis, agent claim
  verification, knowledge-base benchmark, Roblox inspection, camera conflict, motion conformance,
  asset validation, studio skills. All inputs are generated by the scripts.

### Documentation
- Rewrote the top-level README; added product pages (`docs/products/`), the media-core README,
  INSTALL, SECURITY, CONTRIBUTING, this changelog and the release files in `docs/release/`.
- Updated every page with the final desktop Studio results, the network audit and the test counts
  at `054bd1b`; removed references to private, untracked files.
- Final polish: corrected the test totals to the clean-checkout run (1,919 passed, 7 skipped at that point, 1,933 with the rounding-aware mode, 1,936 after the fail-closed provenance tests, and 1,941 passed, 10 skipped with the scanner tests for 0.1.0-beta; the
  earlier 1,702 left out the motion-specs kit suite) in `docs/release/TEST_RESULTS.md`; rewrote
  `docs/CLEAN_ROOM.md` to say who wrote the code (Claude subagents and the Lead; Codex wrote none)
  and that isolation was procedural only; added `docs/release/OWNERSHIP_QUESTIONS.md`; added
  "Artifact integrity vs claim verification" to SECURITY and the evidence page; replaced the README
  with a shorter landing page (environment variables moved to INSTALL); added
  `docs/GETTING_STARTED.md`, `docs/QUICKSTARTS.md`, an overview diagram and a skills install table;
  status labels (Verified offline, Verified in Studio desktop, Experimental) on the product pages.
