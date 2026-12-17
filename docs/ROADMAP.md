# Roadmap (updated 2026-12-16, after the continuation directive)

All 10 product areas are retained. Names are provisional. Competitors existing is not a reason to drop an area: we use mature libraries, and our own work goes where we can measure a difference.

## Phase 0: foundation (done locally)
- Frozen contracts v0:
  - time base;
  - result envelope;
  - exit codes 0–7;
  - CLI;
  - path safety;
  - resource bounds.
- Standards, the independent-implementation procedure (procedural isolation only), dependency policy, provenance check, staged-file scan, and a cross-platform CI workflow (running on GitHub Actions since 0.1.0-beta, Windows).

## Phases 1–3: implemented locally (2026-12-16)
All ten areas have a local implementation on `dev/integration`, each written by a fresh Claude subagent from its spec (procedural isolation only; the owner authorized Claude for Stream B because Codex was at its usage limit). Each was reviewed by a separate Claude agent; the Lead re-reproduced every major defect before and after the fix. Status per component: the product pages in `docs/products/` and `docs/release/KNOWN_LIMITATIONS.md`.

**Still to do before any area can be called production-ready:**
- Codex cross-provider review of every component (tracked in the private review backlog).
- Studio runs: desktop runs done for TweenTrace (final: 32 PASS / 10 FAIL of 44, criteria unchanged), CameraLease (kit 0.3.0: 18/18) and the Motion Specs check kit (6/6); still to do: the emulator and physical-phone passes, the owner's decision on TweenTrace's pixel criterion at rounding boundaries, and the Asset Readiness import experiments (prepared, postponed by the owner; they would turn REPORTED rules into VERIFIED ones).
- CI on Windows, macOS and Linux, with Lune.
- Evidence verifiers that re-measure media claims (`media.motion-events`, `media.onset`), so skills' evidence can be `claim_verified: true`.
- A real local model run for `describe_frames`, with the owner's approval.

## Blocked on the owner
- Licence: MIT (LICENSE added for the public release; third-party notices kept separately).
- Pushing to GitHub. This is needed to run CI on Windows, macOS and Linux; until then CI is authored but untested.
- Codex usage limit: wait until 2026-12-22, or approve paid credits. Without either, every Codex review stays pending.
- The TweenTrace emulator and physical-phone passes (the desktop pass is done; see the RUNBOOK).
