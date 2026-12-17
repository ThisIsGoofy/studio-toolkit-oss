# Getting started in five minutes

This path needs no install and no network: it runs the tools from a checkout with `tig.py`. Every
command and output below was run on 2026-12-16 on Windows 11 in Git Bash, in a scratch folder
outside the checkout (paths shortened). macOS and Linux are untested; use `python3` there.

## 1. Check the prerequisites (1 minute)

```text
$ python --version
Python 3.12.16
$ python -c "import numpy; print(numpy.__version__)"
2.5.5
$ ffmpeg -version | head -1                 # only for media tools
ffmpeg version 9.0.2-essentials_build-www.gyan.dev Copyright (c) 2000-2026 the FFmpeg developers
$ lune --version                            # only for Roblox file tools
lune 0.10.5
```

| Need | Minimum | Used by |
|---|---|---|
| Python | 3.12 (3.12 and 3.13 tested) | everything |
| numpy | already installed (2.5.5 tested) | media, asset, tweentrace, motion `conform` |
| ffmpeg and ffprobe | 9.0.2 tested (6 or newer INFERRED) | Media Core, Video MCP |
| Lune | 0.10.x | Roblox Inspector, CameraLease and TweenTrace offline tests |
| bash | Git Bash on Windows | Studio Skills command sequences |

ffmpeg and Lune are not bundled. If they are not on `PATH`, name them:
`export TIG_FFMPEG=/path/to/ffmpeg TIG_FFPROBE=/path/to/ffprobe TIG_LUNE=/path/to/lune`
(PowerShell: `$env:TIG_FFMPEG = "C:\tools\ffmpeg\bin\ffmpeg.exe"`, and so on).

## 2. Get the code (1 minute)

```bash
git clone <repository-url> studio-toolkit
export TIG_TOOLKIT="$PWD/studio-toolkit"          # PowerShell: $env:TIG_TOOLKIT = "$PWD\studio-toolkit"
mkdir try-toolkit && cd try-toolkit               # work outside the checkout
```

Nothing is installed. To install the commands instead (`tig-media`, `tig-evidence`, ...), see
[INSTALL.md](../INSTALL.md); that route needs network access.

## 3. Your first three commands (3 minutes)

**1. List the tools.**

```text
$ python "$TIG_TOOLKIT/tig.py" --list
usage: python tig.py <tool> [arguments...]

tools:
  media       = tig-media       (python -m media_core)
  evidence    = tig-evidence    (python -m evidence_core)
  kb          = tig-kb          (python -m agent_kb)
  motion      = tig-motion      (python -m motion_specs)
  asset       = tig-asset       (python -m asset_readiness)
  tweentrace  = tig-tweentrace  (python -m tweentrace_analyzer)
  video-mcp   = video-mcp       (python -m video_mcp)
```

**2. Validate a motion spec** (six named UI motions built from shared tokens):

```text
$ cp "$TIG_TOOLKIT/python/motion-specs/examples/studio-ui.motion.json" .
$ python "$TIG_TOOLKIT/tig.py" motion validate studio-ui.motion.json
OK studio-ui.motion.json: 6 motion(s), 19 token(s)
```

**3. Record a claim, then catch a change.** An evidence record pins the file by size and SHA-256:

```text
$ python "$TIG_TOOLKIT/tig.py" evidence new --claim "studio-ui.motion.json defines 6 motions" \
    --kind observation --status experimental --label SIMULATED --device-class none --root . \
    --artifact studio-ui.motion.json --no-git --out record.json
wrote record.json (record_id f60a0647..., 1 artifact(s), build vcs none)
$ python "$TIG_TOOLKIT/tig.py" evidence verify record.json --root .        # exit 3
verify record.json: PARTIAL (exit 3)
  identity_verified: True  (1 artifact(s), 4012 bytes)
  build_matches: None
  claim_verified: None
  - [warning] NO_VERIFIER: the claim names no verifier: only identity can be checked
$ echo ' ' >> studio-ui.motion.json
$ python "$TIG_TOOLKIT/tig.py" evidence verify record.json --root .        # exit 7
verify record.json: FAILED (exit 7)
  identity_verified: False  (1 artifact(s), 0 bytes)
  build_matches: None
  claim_verified: None
  - [error] EVIDENCE_TAMPERED: 'studio-ui.motion.json': size 4014 differs from recorded 4012
  - [warning] RERUN_SKIPPED: claim not re-measured: artifacts failed identity
```

Exit 3 on the untouched file is correct: the hash proves which bytes were recorded, not that the
claim is true, and no verifier re-measured it. Exit 7 means the file changed. Your `record_id`
will differ. Exit codes are the same for every tool: 0 OK, 1 internal error, 2 input error,
3 partial, 4 dependency missing, 5 empty (with `--fail-empty`), 6 resource limit, 7 verification
failed ([contracts](contracts/CONTRACTS.md)).

## Where next

- **One quick start per product area:** [QUICKSTARTS.md](QUICKSTARTS.md).
- **Give an agent the skills:** [skills/README.md](../skills/README.md) (one-line installs for
  Claude Code and Codex).
- **Connect the video MCP server** to Claude Code or Codex:
  [python/video-mcp/README.md](../python/video-mcp/README.md).
- **Know the limits first:** [known limitations](release/KNOWN_LIMITATIONS.md) and
  [SECURITY.md](../SECURITY.md).
- **Remove what you made:** delete `try-toolkit/`; the checkout is unchanged.
