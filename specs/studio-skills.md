# Spec: Original Studio Skills (Stream K), v0

**Audience:** the writer of `skills/`.

**Read first:**
- `docs/contracts/CONTRACTS.md`;
- every package README in this repository: media-core, evidence, tweentrace, video-mcp, roblox-inspector, camera-lease, agent-kb, motion-specs and asset-readiness;
- the public Agent Skills format docs (SKILL.md with YAML front matter `name` and `description`; Claude Code skills documentation at code.claude.com/docs).

All text is newly written. Do not copy any other skill collections.

## 1. Purpose
Agent skills that turn game-dev claims into **verifiable, tool-backed evidence**. Each skill:
- calls this repository's tools;
- states what counts as proof, and what does not;
- ends by producing an evidence record (`tig-evidence new`), or stating why one could not be produced.

## 2. Skills (one folder each: `skills/<name>/SKILL.md`, plus optional `scripts/` and `examples/`)
1. **`measure-ui-motion`**: record with TweenTrace (or capture video), analyze, compare against a motion spec (`tig-motion conform`), and report the numbers with the device class. It never says "smooth" without numbers.
2. **`verify-camera-restoration`**: use the CameraLease runtime kit's matrix, or the offline tests, to prove the camera is restored after every end path.
3. **`inspect-place-before-merge`**: Roblox Inspector `stats`, `assets` and `bounds` diffs between two place files, flagging new heavy content and unexpected asset ids.
4. **`media-qc-before-publish`**: the video-mcp `qc` (or media-core directly) on a trailer or clip, with loudness and true-peak targets, black, frozen and silence segments, and A/V offset; taste is explicitly left to a human.
5. **`asset-import-preflight`**: `tig-asset check` with rule labels, and what to do when a rule is only REPORTED.
6. **`independent-review`**: how to ask a reviewer for a review using only the spec and the diff, require reproduced defects, record them, and never treat the same provider as a cross-provider review.

**Each SKILL.md must:**
- have a `description` that says exactly when to use it;
- use steps with exact commands (placeholders, never machine paths);
- give the evidence labels to use;
- list failure modes and their honest reporting;
- include an "out of scope" section;
- stay ≤ 6 KB.

## 3. Tests (`skills/tests/`, pytest)
Required tests:
- `test_frontmatter_valid`: name and description present, `name` matches the folder, no unknown keys.
- `test_size_limits`.
- `test_commands_exist`: every `tig-*` / `python -m ...` / `lune run ...` command referenced by a skill resolves to a real CLI entry point or script in this repository. Parse the code blocks.
- `test_no_machine_paths_or_secrets`.
- `test_examples_run`: each skill's `examples/` has a runnable dry-run script against generated fixtures, where the tools allow it offline; the test runs them.

## 4. Deliverables
- `skills/` (6 skills, README and tests).
- an internal stream report (not published).
