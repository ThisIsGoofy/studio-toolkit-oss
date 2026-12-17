# Test results (0.1.0-beta)

Clean checkout of the public snapshot, 2026-12-17 (after the provenance check was made fail-closed).
The publication gate checks that these totals match the test log of that exact commit. Environment: Windows 11, Python 3.12, numpy 2.5.5,
ffmpeg 9.0.2, Lune 0.10.5, with `TIG_FFMPEG`, `TIG_FFPROBE` and `TIG_LUNE` set and the network
guard plugin (`tools/tests/netguard.py`) loaded. No test was skipped for a missing ffmpeg or Lune.

**Total: 1,941 passed, 10 skipped, 0 failed.**

## Python (pytest): 1,744 passed, 9 skipped

| Suite | Passed | Skipped | Skip reason |
|---|---:|---:|---|
| `python/media-core` | 266 | 0 | |
| `python/evidence` | 176 | 1 | a POSIX-only case (`:` in a program name is a drive letter on Windows) |
| `python/agent-kb` | 177 | 1 | creating file symlinks needs Developer Mode or admin on Windows |
| `python/motion-specs` | 141 | 1 | Elastic InOut: published variants differ, not a conformance claim |
| `python/asset-readiness` | 121 | 0 | |
| `python/video-mcp` | 93 | 2 | a real link to a network share needs the symlink privilege; a second, environment-dependent skip (see below) |
| `luau/tweentrace/analyzer` | 211 | 3 | the full-recording tests need `TIG_TT_RECORDINGS` (the Studio recordings are kept outside the repository; reduced fixtures are included) |
| `luau/camera-lease/parser` | 54 | 0 | |
| `skills/tests` (dry runs included) | 364 | 1 | an obsolete pending-dependency check |
| `tools/tests` (scanner, provenance, launcher, network guard) | 102 | 0 | |
| `demos/tests` | 18 | 0 | |
| `luau/motion-specs/kit` (kit log parser) | 21 | 0 | |
| **Python total** | **1,744** | **9** | |

## Lune: 197 passed, 1 skipped

| Suite | Passed | Skipped | Skip reason |
|---|---:|---:|---|
| `luau/tweentrace` (`tests/run_all.luau`) | 56 | 0 | |
| `luau/camera-lease` (`tests/run_all.luau`) | 72 | 0 | |
| `luau/motion-specs` (`tests/run_all.luau`) | 19 | 0 | |
| `luau/motion-specs` (`tests/test_kit.luau`) | 22 | 0 | |
| `lune/roblox-inspector` (`tests/run_all.luau`) | 28 | 1 | Lune cannot write a name with invalid UTF-8, so that fixture cannot be generated |
| **Lune total** | **197** | **1** | |

## Notes

- **video-mcp's skips depend on the machine.** One test skips when the account cannot create a
  symlink to a network share. `test_media_core_missing_is_dependency_error` skips when `media_core`
  is importable in the test interpreter (it cannot then simulate it missing); this is the likely
  second skip of the clean-checkout run (INFERRED). A rerun in the documentation worktree on the
  same day, with an interpreter that does not have `media_core` installed, gave **94 passed,
  1 skipped**.
- An earlier readiness summary stated 1,702 Python tests; it left out the motion-specs kit suite and
  is superseded by this page.
- **CI:** GitHub Actions, Windows, Python 3.12.10 and 3.13.17, ffmpeg 9.1.0: 1,676 passed, 36 skipped, 2 deselected, 0 failed per job (no Lune on the runners). Skips are the Lune suites' Python wrappers and tests that need a tool the runner lacks;
  the 2 deselected tests run the media-qc skill example, which timed out on hosted runners (KNOWN_LIMITATIONS).
  Ubuntu and macOS run only on manual dispatch and are not supported yet.
- **Not tested:** Python versions other than 3.12 and 3.13, ffmpeg versions other than 9.0.2 (local) and
  9.1.0 (CI), Lune versions other than the one above. macOS and Linux: not supported yet.

## Commands

The commands for every suite are in [CONTRIBUTING.md](../../CONTRIBUTING.md#running-the-tests) and
the release checklist ([RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md), section 2).

Licence: MIT (see `LICENSE` at the repository root) and `THIRD_PARTY_NOTICES.md`.
