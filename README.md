# Studio Toolkit

**Measure game and media work instead of describing it.** Command-line tools, Roblox kits and agent
skills that turn claims like "the panel opens smoothly", "the camera comes back" or "the trailer is
ready" into numbers with their precision, or an explicit "not measured". Built for Roblox and game
developers, and for teams that let AI agents do part of the work.

> **Status: beta `0.1.0-beta`.** Not production-ready: expect changes. Tested on
> one Windows 11 machine. All reviews so far were done by Claude agents; the **Codex cross-provider
> review is PENDING** for every component. Licensed under **MIT**. Names are provisional. Built by ThisIsGoofy Studio, an
> independent project not affiliated with or endorsed by Roblox, Anthropic or OpenAI.

![Overview: inputs go to the measuring tools, results go into evidence records, a person decides](docs/assets/toolkit-overview.svg)

## The problems

- **UI motion is judged by eye.** "Matches the spec" is hard to check when nobody can see the value
  of a property on each rendered frame.
- **Cameras get lost.** Two systems take the camera, or the player respawns mid-cutscene, and the
  camera is never handed back.
- **Asset limits show up after the upload.** A mesh or texture is over a Roblox import limit, and
  you find out only in Studio.
- **Gameplay videos and audio are checked by ear.** Is the hit sound 40 ms late? Is the trailer too
  loud? Are there black or frozen frames?
- **AI agents say "done, tested".** There is often no record of what was measured, on which build,
  and whether the files changed since.
- **Agents forget the studio's knowledge.** A fresh session does not find the right note, and notes
  go stale.

## What the toolkit does

Every tool reads local files, prints numbers with their precision or `not_measured`, and never
turns a missing measurement into a pass. Results can be stored in an evidence record that pins
the exact bytes they came from. Taste (feel, framing, fun) is left to a person.

| Area | What it solves | Status | Page |
|---|---|---|---|
| Media Core (`tig-media`) | Video and audio timing and QC: frame-exact motion events, integrity, loudness, true peak, A/V offset | Verified offline | [media-core](docs/products/media-core.md) |
| Evidence (`tig-evidence`) | Records that state a claim and pin its artifacts by SHA-256; detects changed files | Verified offline | [evidence](docs/products/evidence.md) |
| Knowledge Tools (`tig-kb`) | Lint a Markdown knowledge base, point agents at it, measure whether retrieval finds the right note | Verified offline | [agent-kb](docs/products/agent-kb.md) |
| Video Analysis MCP (`video-mcp`) | Deterministic video facts for agents over MCP, nothing uploaded | Verified offline; `describe_frames` Experimental (never run with a real model) | [video-mcp](docs/products/video-mcp.md) |
| TweenTrace | Record GUI property values on every rendered frame in Roblox and score them against the tween | **Experimental.** Desktop Studio, strict criteria unchanged: 32 PASS, 10 FAIL, 1 INCOMPLETE, 1 NO_DATA of 44 | [tweentrace](docs/products/tweentrace.md) |
| CameraLease | One camera owner at a time; camera restored on every end path, respawn included | **Verified in Studio desktop** (kit 0.3.0, 18 / 18, one run) | [camera-lease](docs/products/camera-lease.md) |
| Motion Specs (`tig-motion`, `Motion.luau`) | Named UI motion tokens, played in Roblox and checked against recordings | **Verified in Studio desktop** (check kit 6 / 6 after a fix, one run) | [motion-specs](docs/products/motion-specs.md) |
| Asset Readiness (`tig-asset`) | Check meshes and textures against documented Roblox import limits before importing | **Experimental** (rules from Roblox docs; import experiments not run) | [asset-readiness](docs/products/asset-readiness.md) |
| Roblox Inspector | Read place and model files without Studio: tree, assets, bounds, GUI, stats, scripts | Verified offline (needs no engine) | [roblox-inspector](docs/products/roblox-inspector.md) |
| Studio Skills | Six agent skills that run these tools and end in an evidence record | Verified offline (dry runs); Studio steps inherit the kits' status | [skills](docs/products/skills.md) |

**Status labels.** *Verified offline*: its automated tests and documented examples pass on one
Windows 11 machine, without a game engine. *Verified in Studio desktop*: in addition, every case of
its runtime kit passed in one run of desktop Roblox Studio 0.751. *Experimental*: works offline,
but its main claim is not confirmed in the engine. "Verified" here never means independently
reviewed, and never covers the Studio device emulator, phones, macOS or Linux, none of which were
run.

TweenTrace also has an opt-in **rounding-aware** reading (`--eval-mode rounding-aware`): a one-pixel
miss is excused only when the expected value lies within an independently derived uncertainty band of
a rounding boundary. Re-analysing the final recording gives 41 PASS, 1 FAIL; the strict 32 / 10
above remains the result of record ([details](docs/measurements/tweentrace-timing.md)).

## Quick install

You need **Python 3.12 or newer with numpy already installed**; ffmpeg and ffprobe for media tools;
Lune 0.10.x for the Roblox file tools; bash (Git Bash on Windows) for the skills. Nothing is bundled.

**A. Run from source, no install.** `tig.py` uses only the standard library and runs every Python
tool from the checkout. It installs nothing and needs no network, but it is **not**
dependency-free: the prerequisites above must already be on the machine.

```bash
git clone <repository-url> studio-toolkit && cd studio-toolkit
python tig.py --list
python tig.py motion validate python/motion-specs/examples/studio-ui.motion.json
```

**B. Install with pip or uv** into a virtual environment. This **needs network access** for the
build backend (setuptools >= 78.1.1) and numpy unless they are cached; offline installation is not
supported.

```bash
python -m pip install -e python/media-core -e python/evidence -e python/agent-kb \
  -e python/motion-specs -e python/asset-readiness -e python/video-mcp -e luau/tweentrace/analyzer
```

Five-minute path with expected output: [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md). Details,
environment variables, uninstall: [INSTALL.md](INSTALL.md).

## Examples

All four were run on 2026-12-16 in a scratch folder outside the checkout (bash; `TIG_TOOLKIT`
names the checkout). One quick start per area: [docs/QUICKSTARTS.md](docs/QUICKSTARTS.md).

**Is the hit sound in sync?** A 3 s test clip with a white square at 1.0 s and a beep at 1.04 s:

```text
$ python "$TIG_TOOLKIT/tig.py" media motion-events clip.mp4 --region 0,0,1,1
1: 1.0000 .. 1.0000 s  frames 1  peak 127.5 at 1.0000 s  (+/- 33.3 ms)
2: 1.5333 .. 1.5333 s  frames 1  peak 127.5 at 1.5333 s  (+/- 33.3 ms)
2 event(s) in 90 frames, region px [0, 0, 320, 240]
$ python "$TIG_TOOLKIT/tig.py" media av-offset clip.mp4 --visual-times 1.0
visual 1.0000 s -> audio 1.0401 s, offset +40.1 ms
```

**Will this mesh import?** Checked offline against limits Roblox documents (labelled REPORTED):

```text
$ python "$TIG_TOOLKIT/tig.py" asset check crate.glb            # exit 3
crate.glb: GLB, 20001 triangles, 10302 vertices, 1 mesh(es)
  rules: 1 fail, 0 warn, 7 pass, 0 not inspected, 11 n/a
  [FAIL] RBX-TRI-PER-MESH (error, REPORTED): 1 mesh(es) over 20000 triangles (largest 20001)
```

**What did this branch add to the place?** No Studio needed:

```text
$ lune run "$TIG_TOOLKIT/lune/roblox-inspector/inspect.luau" stats places/head.rbxl
instances 30035, parts 30021 (meshparts 0, unions 0), models 9
...
FLAG parts = 30021 (flag when > 10000)
```

**Did the evidence change since the agent said "done"?**

```text
$ python "$TIG_TOOLKIT/tig.py" evidence verify record.json --root .     # exit 3
verify record.json: PARTIAL (exit 3)
  identity_verified: True  (1 artifact(s), 4012 bytes)
  claim_verified: None
  - [warning] NO_VERIFIER: the claim names no verifier: only identity can be checked
# after editing the file:                                                  # exit 7
verify record.json: FAILED (exit 7)
  ...
  - [error] EVIDENCE_TAMPERED: 'studio-ui.motion.json': size 4014 differs from recorded 4012
```

Exit 3 is the honest answer: the hash proves which bytes were recorded, not that the claim is true.
See [artifact integrity vs claim verification](SECURITY.md#artifact-integrity-vs-claim-verification).

## Demonstrations

Offline demos built from original, generated inputs; each is one command and checks its own
ground truth ([demos/README.md](demos/README.md)). Previews from the demos' own output:

| Reference vs candidate UI animation (a planted 40 ms late start) | CameraLease vs direct camera writes (offline simulation, not an engine run) |
|---|---|
| ![Contact sheets of a reference and a candidate UI animation side by side](demos/media/reference-animation/preview.png) | ![Timeline: without CameraLease the camera is not restored; with it every end path restores it](demos/roblox/camera-conflict/preview.svg) |

More: [trailer video and audio analysis](demos/media/video-audio-analysis/README.md),
[place inspection](demos/roblox/inspection/README.md),
[motion conformance](demos/roblox/motion-conformance/README.md),
[asset validation](demos/roblox/asset-validation/README.md),
[studio skills](demos/roblox/studio-skills/README.md),
[agent verification](demos/evidence/agent-verification/README.md),
[knowledge retrieval benchmark](demos/knowledge/retrieval-benchmark/README.md).

## Verification results

**Automated tests** (clean checkout, 2026-12-16, Windows 11, Python 3.12, numpy 2.5.5, ffmpeg
9.0.2, Lune 0.10.5, network guard loaded): **1,941 passed, 10 skipped, 0 failed**: Python 1,744
passed and 9 skipped; Lune 197 passed and 1 skipped. Per suite:
[docs/release/TEST_RESULTS.md](docs/release/TEST_RESULTS.md).

**Desktop Roblox Studio 0.751** (new blank places only; Play pressed by a person):

- TweenTrace, strict criteria unchanged in all three runs: 3 / 39 / 1 / 1, then 5 / 37 / 1 / 1,
  then **32 PASS, 10 FAIL, 1 INCOMPLETE, 1 NO_DATA of 44**. The 10 FAILs miss the 0.5 px rule by
  one pixel. TweenTrace is not frame-accurate overall.
- CameraLease kit 0.3.0: **18 / 18** (the parser reports the run `partial`: a Studio log file is
  unauthenticated).
- Motion Specs check kit: **6 / 6** after a chained-step fix found by the first run.
- Asset Readiness import experiments: prepared, **not run**.

**CI:** GitHub Actions, Windows, Python 3.12.10 and 3.13.17, ffmpeg 9.1.0: 1,676 passed, 36 skipped, 2 deselected, 0 failed per job (no Lune on the runners). **Not supported yet:** macOS, Linux (CI found failures; see known limitations).
**Not run:** the Studio device emulator,
any phone, a real model for `describe_frames`. **Reviews:** Claude-only; Codex cross-provider
review PENDING (backlog kept privately until the reviews are done). A PASS is a measurement against stated
criteria on one machine, not a guarantee on other devices.

## Claude Code and Codex

- **Studio Skills:** six skills in the Agent Skills format. Copy one folder to `.claude/skills/`
  (Claude Code) or `.agents/skills/` (Codex) and set `TIG_TOOLKIT`. Table and one-line installs:
  [skills/README.md](skills/README.md).
- **Video Analysis MCP:** a stdio MCP server. Claude Code: `claude mcp add --transport stdio video
  -- <python> <checkout>/tig.py video-mcp --root <media folder>`; Codex: an `[mcp_servers.video]`
  block in `config.toml`. Exact set-up: [python/video-mcp/README.md](python/video-mcp/README.md).
- **Knowledge Tools:** `tig-kb install CLAUDE.md` (or `AGENTS.md`) adds a small, removable pointer
  block so fresh sessions find your notes ([agent-kb](docs/products/agent-kb.md)).

## Security and honesty

The command-line tools open no network connections of their own and write only under the `--out`
you give, but this is **not complete network isolation**: known gaps (for example a link swapped
in during a check, `subst` drives, network mounts on macOS and Linux, and programs such as ffmpeg
and Lune that are checked by command line only) are listed in [SECURITY.md](SECURITY.md). Evidence
records are **not signed**, and Roblox kit logs are **unauthenticated**.

## Documentation

- Start: [getting started](docs/GETTING_STARTED.md), [quick starts](docs/QUICKSTARTS.md),
  [install](INSTALL.md), [Studio Skills](skills/README.md)
- Products: one page per area in `docs/products/` (links in the table above)
- Release: [release notes](docs/release/RELEASE_NOTES_0.1.0-beta.md),
  [known limitations](docs/release/KNOWN_LIMITATIONS.md),
  [compatibility](docs/release/COMPATIBILITY.md), [test results](docs/release/TEST_RESULTS.md),
  [changelog](CHANGELOG.md)
- Trust: [security](SECURITY.md), [network audit](docs/security/network-audit.md),
  [how the code was written](docs/CLEAN_ROOM.md), [provenance](PROVENANCE.md),
  [open ownership and licence questions](docs/release/OWNERSHIP_QUESTIONS.md)
- Engineering: [contributing](CONTRIBUTING.md), [contracts](docs/contracts/CONTRACTS.md),
  [standards](docs/STANDARDS.md), [roadmap](docs/ROADMAP.md), [dependencies](DEPENDENCIES.md)

## Licence

MIT, see [LICENSE](LICENSE). Third-party attribution, AI-generation and trademark notices:
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). Remaining ownership notes:
[docs/release/OWNERSHIP_QUESTIONS.md](docs/release/OWNERSHIP_QUESTIONS.md).
