# Known limitations (0.1.0-beta)

Collected from every package README, the stream status reports, the security reviews, the network audit
and the desktop Roblox Studio runs (2026-12-16). Each line says what does not work or was not checked. Nothing
here is production-ready.

## Across the toolkit

- **Codex cross-provider review is PENDING for every component** (tracked in the private review backlog).
  All reviews so far were done by Claude agents (same provider), which is weaker evidence.
- **Independent implementation, not a clean room.** All code was written by Claude agents with
  procedural isolation only; the Lead that wrote the specs had seen restricted material
  ([CLEAN_ROOM.md](../CLEAN_ROOM.md)). Licence and ownership questions are open
  ([OWNERSHIP_QUESTIONS.md](OWNERSHIP_QUESTIONS.md)).
- **Integrity is not verification.** Evidence hashes prove which bytes were recorded, not that a
  claim is true; records are not signed; Roblox kit logs are unauthenticated
  ([SECURITY.md](../../SECURITY.md#artifact-integrity-vs-claim-verification)).
- **Windows only.** Tested on one Windows 11 machine and on GitHub's Windows runners (CI). macOS and
  Linux are not supported yet: CI found failures there (listed at the end of this page). See [COMPATIBILITY.md](COMPATIBILITY.md).
- **No offline install.** `python tig.py <tool>` installs nothing but needs Python, numpy and the
  external tools already present; `pip install` needs the network for the build backend.
- **Desktop Studio only.** Emulator and physical-phone passes have not been run for any Roblox kit;
  all Studio results are from Studio 0.751 on one Windows 11 machine.
- Only one JSON Schema file is published (`schemas/evidence-record.v0.schema.json`, plus
  asset-readiness' own result schema); the other result envelopes are documented, not schema-checked.
- The secret scanner (`tools/scan_staged.py`) works on text patterns: it cannot catch secrets built
  at run time (concatenation with `+`, runtime decoding), and it joins split literals only when
  they use the same quote.
- **Not complete network isolation.** The tools open no connections of their own, but network paths
  are only partly detected (after the network audit, N1-N5 fixed; [network-audit.md](../security/network-audit.md)):
  - a link swapped in between the link walk and `realpath` is followed once (video-mcp still refuses
    the opened file by its final path, but the network attempt has happened);
  - no real UNC symlink could be created on the test machine (no symlink privilege); the walk is
    tested with fake link shapes and real local junctions;
  - links inside a path typed directly on the command line (media-core, agent-kb, motion-specs, the
    TweenTrace analyzer, the parsers, the skills scripts) are not walked; only the string is checked;
  - `subst` drives, other DOS device mappings to the network, mount points onto network volumes and
    cloud-sync placeholders are not detected; on POSIX nothing is refused (network mounts look local);
  - the network guard sees Python processes only; ffmpeg, Lune and git are checked by command line;
  - the ffmpeg reference-format list matches ffmpeg 9.0.2's demuxers and default probesize;
  - `PATH` entries, `TIG_FFMPEG`/`TIG_LUNE` and video-mcp's operator-chosen roots on a share are not
    checked (a root on a share is allowed by design);
  - `GIT_NO_LAZY_FETCH` needs git 2.45 or newer (tested with 2.56).
- `tig-evidence run-receipt` records the program's absolute path, which can contain a user name.
- File-symlink cases are partly untested: the test machine's account cannot create file symlinks
  (Windows needs Developer Mode or admin), so one agent-kb test skips; junction cases were tested.

## Media Core

- Damage that ffmpeg decodes silently is not detected (three reviewer files stay `ok`).
- A truncated MPEG-TS cut exactly on a packet boundary looks intact.
- Rotation metadata is reported, never applied.
- `av-offset`'s onset refinement is a few samples late for a sharp sine (+0.0625 ms on the test
  clip); AAC was tried on one clip only.
- True peak reads 0.2-0.35 dB under an ideal reconstruction on content at Nyquist; edges show
  band-limited ringing.
- Only ffmpeg 9.0.2 and mainly H.264 were tested; not 4K or hour-long files.

## Evidence

- No signatures: a record does not prove its author.
- No registered verifiers for media, motion or camera claims, so such records verify with
  `claim_verified: null` (exit 3).
- `--check-build` does not report a dirty worktree; SHA-256 git repositories are not supported.

## Knowledge Tools

- Does not judge whether a note is true; `doctor` scores citations by text.
- BM25 baseline only (no stemming; Arabic diacritics split words).
- `doctor` / `bench --engine-cmd` run the command you give, which may use the network and paid
  usage.
- The install lock is local and advisory.

## Video MCP

- **Closing stdin cancels every in-flight and queued call** (a security fix against orphaned
  servers): a piped one-shot script that closes stdin immediately gets no `tools/call` answer.
  Real MCP clients keep stdin open.
- `describe_frames` has never run against a real local model (only a fake loopback server).
- The describe ledger and spend record are tamper-evident, not tamper-proof.
- Residual check-then-use window: a link swapped in and back during a filter-tool or `qc`
  subprocess is not caught (needs write access inside a root).
- No MCP resources, prompts, sampling, progress, HTTP transport or the 2026-07-28 revision.

## TweenTrace

- **Not frame-accurate overall.** Final desktop Studio run (third run, session `6b2306929799`):
  PASS 32 / FAIL 10 / INCOMPLETE 1 / NO_DATA 1 of 44, `criteria.json` unchanged. Value/time
  alignment is within about 0.01 ms on desktop Studio (median 0.0095 ms, 95 % CI −0.0046…0.0299 ms)
  after the time-base fix (the old base was 12.4 ms off). The 10 FAILs miss the unchanged 0.5 px
  rule by one pixel (`value_error_px` 1.0, and `layout_error_px` in 6); the analyzer counts 13
  one-pixel mismatches near a .5 rounding boundary. Whether the pixel criterion should be
  integer-aware at boundaries is an **owner decision, pending**; the rule was not relaxed.
- `memory_cap` is INCOMPLETE and `overhead.baseline` NO_DATA by design.
- The frame_step time-base rule and the delay rule are measured on desktop Studio only.
- **Easing cross-check tolerance:** for Elastic In/Out/InOut and Back InOut the analyzer's formula
  differs from the engine (desktop run: up to 0.133 for Elastic InOut, 0.066 for Back InOut), so the
  cross-check uses 0.2 instead of 0.001 for those four: a forged expectation for them is caught
  less strictly.
- **Results from logs are unauthenticated:** any script in the place, or anyone editing a saved log,
  can print valid chunks; the device class is self-reported.
- Studio's Play must be pressed by a person (one key press per pass).
- `collect` session-id prefix ambiguity (`aaa` also claims chunks of `aaa-111`).
- `launch.sh` (macOS) tested in dry-run mode only.

## CameraLease

- **One Studio run per kit version:** kit 0.2.0 gave 10/11 (respawn defect); kit 0.3.0 with the fix
  gave 18/18 (desktop Studio 0.751 only). The respawn wait (2 s) and restore deadline (5 s) are
  choices, not measurements; the `slow`/`double`/`clear` respawn modes are test fixtures.
- **CFrame:** only CameraType, CameraSubject and FieldOfView are restored; the CFrame is snapshotted
  only when the camera started as `Scriptable`, so from `Custom` the cutscene's last CFrame can show
  for the frame of the release.
- **Parser results from a Studio log file are unauthenticated** (`UNAUTHENTICATED_SOURCE`, partial,
  never a pass; the 18/18 run is reported `partial` for this reason): only an Output copy showing
  the runner as the source authenticates. The kit-0.3.0 session nonce binds a session's lines
  together but is not authentication: any script in the place or a Studio plugin can read it from
  the Output. A person editing a saved text file can still forge it.
- One re-assert frame only; module copies do not coordinate; no queue; no server side; no Luau type
  check.

## Motion Specs

- The chained-step fix passed 6/6 in one desktop Studio run only; latency at 30 fps and on phones not
  measured.
- Back, Elastic and Exponential constants are INFERRED; Elastic InOut is not tested.
- No repeat/reverse tweens in v0.

## Asset Readiness

- No VERIFIED rule: the import experiments (16 boundary assets plus a manifest, and RUNBOOK steps)
  are prepared but **not run** (postponed by the owner). The texture page states both 4096 and 1024.
- FBX parsed only to its header; Draco/meshopt/KTX2/WebP contents not read; "per mesh" mapping to
  MeshParts not verified; `.gltf` file size excludes its `.bin` and images.

## Roblox Inspector

- No triangle counts (Lune 0.10.5 exposes none); no union geometry, terrain, attributes or tags.
- Memory grows with the file (whole file loaded): 282-356 MB on a 50,000-part place.
- Unknown classes cannot have their properties scanned.

## Studio Skills

- Records the skills write verify with `claim_verified: null` until verifiers exist.
- Command sequences need bash; Windows PowerShell 5.1 is not supported for them.
- Taste is left to a person.

## Python version differences

- Asset Readiness (unsupported Python 3.10 and 3.11 only): a glTF file whose JSON is nested close to 1,000 levels deep
  is rejected with `GLTF_JSON_DEPTH` ("JSON nesting too deep", exit 2), because the standard `json`
  decoder hits Python's recursion limit. Python 3.12 and later parse it and drop the deep values. Both
  are clean results; neither crashes.
- Media Core: with some ffmpeg 9.1 builds (seen on Windows CI) an MPEG-TS file that was cut short is
  reported as `DECODE_ERRORS` (status `partial`, exit 3) instead of `TRUNCATED`. It is never reported
  as complete.
- Media Core: peak memory of `av-offset` on macOS grew by about 11 MB between a 1-minute and a
  10-minute file (CI); it does not grow with the length the way decoding the whole file would.

## Linux and macOS (not supported yet)

GitHub Actions ran the suites on Ubuntu (ffmpeg 8.0) and macOS (ffmpeg 9.1) on 2026-12-17. They are not
supported in 0.1.0-beta; CI runs them only on manual dispatch, without failing the run. Failures seen:

- **Video Analysis MCP** (Ubuntu, ffmpeg 8.0): `black_frames` and `frozen_frames` returned no segments on
  clips that have them, and `qc` reported black as `not_measured`. Do not rely on these tools on Linux.
- **Video Analysis MCP** (Ubuntu, macOS): the UNC-path refusal tests assume Windows path rules; on POSIX
  a `\\host\share` string is an ordinary relative file name and is looked up locally.
- **Evidence** (Ubuntu, macOS): five tests that emulate Windows program lookup (`PATH`/`PATHEXT`) fail on a
  POSIX filesystem. Windows lookup on Windows is tested and passes.
- **Agent KB** (macOS): `doctor` did not report one fake-agent case (`test_doctor_fake_agent_found_missed_error`).
- **Skills** (also on Windows): the two tests that run the `media-qc-before-publish` example exceeded their
  10- and 15-minute limits on GitHub's hosted Windows runners, on Python 3.12 and 3.13; the cause is not yet
  identified (locally the example finishes in under a minute). They are excluded from CI and run in the
  local clean-checkout suite.

