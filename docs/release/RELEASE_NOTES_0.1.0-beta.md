# Release notes: 0.1.0-beta

Prepared 2026-12-16 from the integration branch at commit `054bd1b`; documentation updated in the
final polish step (reporting corrections, onboarding, security wording).
This is a **beta**. It is
licensed under MIT (see `LICENSE` and `THIRD_PARTY_NOTICES.md`), and is not production-ready.

## What is in it

Ten product areas, each with its own page in [`docs/products/`](../products/):

- **Media Core** (`tig-media`): PTS-exact video timing and integrity, contact sheets, BS.1770-4
  loudness and true peak, onsets and A/V offset.
- **Evidence** (`tig-evidence`): claim records with artifact hashes, tamper detection (exit 7),
  build identity and independent re-measurement hooks; run receipts.
- **Knowledge Tools** (`tig-kb`): lint, install/uninstall pointer blocks, retrieval doctor and
  benchmark for Markdown knowledge bases.
- **Video Analysis MCP** (`video-mcp`): 14 deterministic video tools over MCP stdio, `qc` verdicts,
  gated local-only frame description.
- **TweenTrace**: in-engine GUI motion recorder, 44-scenario kit, analyzer and launchers.
- **CameraLease**: camera ownership and restoration module with an 18-case runtime kit (0.3.0).
- **Motion Specs** (`tig-motion`, `Motion.luau`): motion tokens, compiler, player, conformance check
  and a Studio check kit.
- **Asset Readiness** (`tig-asset`): offline import checks with sourced rules and an import
  experiment kit.
- **Roblox Inspector**: place and model inspection with Lune, no Studio.
- **Studio Skills**: six agent skills that end in evidence records.

Plus `tig.py` (run any Python tool with no install), offline demos, and the release documents:
[INSTALL](../../INSTALL.md), [SECURITY](../../SECURITY.md), [CONTRIBUTING](../../CONTRIBUTING.md),
[CHANGELOG](../../CHANGELOG.md), [KNOWN_LIMITATIONS](KNOWN_LIMITATIONS.md),
[COMPATIBILITY](COMPATIBILITY.md), [DEPENDENCIES_INVENTORY](DEPENDENCIES_INVENTORY.md),
[PROVENANCE_MANIFEST](PROVENANCE_MANIFEST.md), [RELEASE_CHECKLIST](RELEASE_CHECKLIST.md),
[TEST_RESULTS](TEST_RESULTS.md), [OWNERSHIP_QUESTIONS](OWNERSHIP_QUESTIONS.md); and onboarding:
[Getting started](../GETTING_STARTED.md), [Quick starts](../QUICKSTARTS.md).

## Evidence at this point

- **Automated tests** (clean checkout, Windows 11, 2026-12-16; network guard loaded): **1,941
  passed, 10 skipped, 0 failed**: 1,744 pytest tests passed and 9 skipped across 12 suites; 197 Lune
  tests passed and 1 skipped across 5 runs. Per-suite counts: [TEST_RESULTS.md](TEST_RESULTS.md).
  (An earlier summary said 1,702; it left out the 21-test motion-specs kit suite.)
- **Real install** (fresh clone, fresh venv, uv, Python 3.12.16): install exit 0, console scripts
  created, real commands on real inputs (Media Core on an ffmpeg-made clip, Motion validate, Asset
  check exit 3 as documented, Knowledge lint, Video MCP `initialize` + `tools/list` = 14 tools),
  clean uninstall.
- **Roblox Studio 0.751, desktop, Windows 11** (new blank places only; no existing game opened):
  - TweenTrace, three runs with `criteria.json` unchanged: PASS 3 / FAIL 39, then PASS 5 / FAIL 37
    (frame_step time base), then **PASS 32 / FAIL 10 / INCOMPLETE 1 / NO_DATA 1 of 44** (v2 tween
    rounding probe, stall fix). Root cause of the early FAILs: the expectation time base (about
    12.4 ms ahead of the engine) and a rounding probe whose tween never moved. Alignment is now
    within about 0.01 ms on desktop Studio (median 0.0095 ms). The 10 remaining FAILs miss the
    0.5 px rule by one pixel (13 near-boundary mismatches); the rule was not relaxed and the owner
    decides whether it should be integer-aware at boundaries. Not frame-accurate overall.
    Opt-in rounding-aware reading (`--eval-mode rounding-aware`, re-analysis of the recorded data,
    no new run): 41 PASS, 1 FAIL, 1 INCOMPLETE, 1 NO_DATA. A miss is excused only within an
    independently derived uncertainty band of a rounding boundary (13 frames); strict stays the default.
  - CameraLease: kit 0.2.0 gave 10 / 11 (respawn subject restored one frame late); after the fix,
    kit 0.3.0 gave **18 / 18** (respawn restores to the current Humanoid; release info reports what
    was restored). The parser reports the run `partial` because a Studio log file is
    unauthenticated by design; the per-session nonce binds the lines but is not authentication.
    CFrame is restored only when the camera started as `Scriptable`.
  - Motion Specs: the first run found that chained same-property steps never showed; the fix passed
    6 / 6 in a rerun.
  - Asset Readiness import experiments: prepared (16 boundary assets plus a manifest, RUNBOOK
    steps), not run (postponed by the owner).
- **Network audit** (offline, no real host contacted): five findings N1-N5 (links to shares
  followed, ffmpeg playlist inputs, command-line UNC paths, lazy git fetch) fixed with regression
  tests; every suite then ran under a network guard with 0 network attempts. Remaining limitations
  are in [KNOWN_LIMITATIONS](KNOWN_LIMITATIONS.md).
- **CI:** GitHub Actions, Windows, Python 3.12.10 and 3.13.17, ffmpeg 9.1.0: 1,676 passed, 36 skipped, 2 deselected, 0 failed per job (no Lune on the runners).
- **Not supported yet:** macOS, Linux (CI found failures; see KNOWN_LIMITATIONS).
- **Not run:** the Studio device emulator, any physical phone, a real local model
  for `describe_frames`.
- **Reviews:** Claude-only interim and security reviews; every reproduced defect fixed with a
  regression test. **Codex cross-provider review: PENDING for every component**
  (tracked in the private review backlog).
- **Who wrote it:** every implementation and fix stream by fresh Claude Code subagents; specs,
  contracts, scaffold and repository tools by the Lead session, which had seen restricted material.
  Procedural isolation only, not a clean room: [how the code was written](../CLEAN_ROOM.md).
- **Integrity is not verification:** evidence hashes prove which bytes were recorded, not that a
  claim is true; records are not signed and kit logs are unauthenticated
  ([SECURITY.md](../../SECURITY.md#artifact-integrity-vs-claim-verification)).

## Upgrade notes

There is no earlier release. Within the development history, two error codes changed: video-mcp
input paths outside its roots, on network shares or on devices, and evidence's unsafe `--artifact`,
are now `ARGUMENT_INVALID` (with `details.reason`) instead of `OUTPUT_UNSAFE`.

## Before this candidate can become a release

Open ownership and licence questions are listed in [OWNERSHIP_QUESTIONS.md](OWNERSHIP_QUESTIONS.md).
Owner decisions: licence, push, a public repository and publication, the emulator and
physical-device passes, the asset import experiments, the TweenTrace pixel criterion at rounding
boundaries, and the Codex review. Engineering: CI on three operating systems. See
[RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md).
