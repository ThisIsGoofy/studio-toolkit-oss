# Security policy

## Supported versions

`0.1.0-beta` is the first and only version. It is a beta: fixes go into the next release, not into
back-ported patches.

## Reporting a vulnerability

Please do not open a public issue. Use GitHub's private vulnerability reporting: the repository's
**Security** tab, then **Report a vulnerability**. Include the component, the exact commands or input that reproduce the
problem, and what you expected. We treat only **reproduced** defects as findings, and every fix comes
with a regression test that fails before the fix.

## Threat model summary

The tools run locally on files the user points them at. The main risks we design against are
hostile **input files** (media, assets, place files, logs, evidence records, notes), hostile
**metadata or log text** trying to forge results, **path tricks** (traversal, links, junctions,
device and network paths), **resource exhaustion**, and **command injection** through tools that
run other programs. Results must never turn "not measured" into "pass".

| Component | Untrusted input | Main protections |
|---|---|---|
| Media Core | media files | network paths refused before any filesystem call (Windows); playlist/reference formats (HLS, DASH, IMF, ffconcat, SDP, AviSynth, VapourSynth) refused before ffmpeg runs; inputs must be regular files; ffmpeg gets `file:<path>` (no URL, `%d` or `concat:`); streamed decoding; caps (`--max-frames`, `--max-seconds`, `--max-outputs`, `--max-sheets`) give exit 6; outputs only under `--out`, never overwritten without `--overwrite`, names never taken from metadata |
| Evidence | records and their artifacts | strict JSON (depth, size, duplicate keys, number range, linear time); relative POSIX artifact paths inside `--root`; links to a network location inside `--root` refused before they are resolved; verifiers get private snapshots re-hashed afterwards; `--check-build` runs only `git rev-parse` (no repository filters or hooks); receipt `argv` is never executed |
| Knowledge Tools | notes, `kb.json`, agent output | no note text ever becomes instructions; unsafe Unicode refused in install text; link scanner without regular expressions (linear); symlinks never followed in the walk; `doctor`/`bench` run only the command line you give, with `shell=False`, placeholders filled inside arguments, Windows batch shims refused, process tree killed on timeout |
| Video MCP | MCP messages, media, ffmpeg logs | allowed roots; UNC, mapped-drive and device paths refused before any filesystem call; links inside a root walked before `realpath` (network and device targets refused); playlist/reference formats refused; held input handles with identity checks (`INPUT_CHANGED`); filter graphs never contain client text; log lines counted only with a random per-run instance tag; message, queue, output and image caps; stdout is protocol only; shutdown on stdin EOF; `describe_frames` only to a loopback URL, behind a human-approved plan and an image budget |
| TweenTrace | Output/log chunk lines, dumps | CRC32 + length per dump; missing, duplicate or corrupted chunks refused; chunk-count, digit and log-size caps; contradicted device labels refused; easing cross-check so an expectation cannot belong to another tween. **Logs are unauthenticated** and the device class is self-reported (stated in every result) |
| CameraLease | Output/log lines | only anchored lines from `CameraLeaseKitRunner` count; kit 0.3.0 lines must carry the session nonce (binding, not authentication); log-file results are unauthenticated and never a pass; an earlier failing session cannot be hidden; `--out` must stay inside the working directory |
| Motion Specs | spec files, dumps | strict JSON, size caps (64 MiB spec, 512 MiB dump); inherits TweenTrace's trust limits |
| Asset Readiness | GLB/glTF/OBJ/FBX/PNG/JPEG | every count and offset checked before reading or allocating; referenced files must be relative and resolve inside the asset's folder; links to a network location refused before they are resolved; anchored format detection; strict custom rules |
| Roblox Inspector | place and model files | never runs scripts, never writes, source printed only with `--show-source`, every property read under `pcall` |
| Skills | commands in SKILL.md, review findings | portable, checked command references; repro commands are "plain" only in an allowlisted form; READY never given for custom rules, mismatched places, unauthenticated or multi-session logs |
| Repository tools | staged blobs | `scan_staged.py` scans index blobs (not the working tree), non-ASCII and spaced names, decoded candidates; `check_provenance.py`; git runs with `GIT_NO_LAZY_FETCH=1` (no fetch from a partial clone's remote) |

## Artifact integrity vs claim verification

These are different things, and the tools keep them apart:

- **Artifact integrity** (what a hash gives you). An evidence record lists each artifact with its
  size and SHA-256. `tig-evidence verify` re-hashes the files and fails with exit 7
  (`EVIDENCE_TAMPERED`) if any byte changed. This proves **which bytes** the record was made from,
  and that they have not changed since. It says nothing about whether the claim is true.
- **Claim verification** (whether the claim holds). Only a registered verifier that independently
  re-measures the claim can set `claim_verified: true`. None is registered yet for media, motion
  or camera claims, so such records verify with `claim_verified: null` and exit 3 (partial), which
  is the honest answer. Of the two built-in verifiers, `file.sha256` checks identity only, and
  `json.metric` reads a number from the claimant's own JSON artifact (low independence: a match
  leaves `claim_verified` null, a contradiction fails).
- **Records are not signed.** Nothing proves who wrote a record or ran a measurement; the
  `approver` field is a statement, not an authentication. Anyone who can edit a record and its
  artifacts can make a new, self-consistent record.
- **Log sources are unauthenticated.** TweenTrace and CameraLease results read from Roblox Output or
  log files can be printed by any script in the place, a Studio plugin, or a person editing a saved
  log. Results say so (`log_authenticated: false`, `UNAUTHENTICATED_SOURCE`, `partial`); the
  CameraLease session nonce binds a session's lines together but is not authentication. The device
  class is self-reported.
- **A PASS is a measurement, not a guarantee.** Verification tools report measurements against
  stated criteria on the machine and engine version that ran them (desktop Studio 0.751 on one
  Windows 11 machine so far). A PASS does not show correct behaviour on other devices, the Studio
  emulator, phones or other engine versions.

## Network behaviour per tool

| Tool | Network use |
|---|---|
| Media Core, Evidence, Knowledge Tools (`lint`, `install`, `uninstall`), Motion Specs, Asset Readiness, Roblox Inspector, TweenTrace analyzer, CameraLease parser, `tig.py`, `tools/` | **None.** No networking modules are imported (only `urllib.parse` for decoding text). A URL given as a media input is refused |
| Video MCP | none, except `describe_frames` to the loopback model URL the operator configured (off unless `--model-url` and `--model-name` are given) |
| `tig-kb doctor`, `tig-kb bench --engine-cmd`, `tig-evidence run-receipt` | none of their own; they run **your** command, which may use the network (an agent CLI usually does, and uses paid usage) |
| Roblox kits (TweenTrace, CameraLease, Motion Specs runners) | no HTTP requests (`HttpService` only for `GenerateGUID`); Roblox Studio itself is an online application |
| `pip` / `uv` install | downloads the build backend and dependencies from the package index |

"None" means the tool opens no network connection of its own. It is **not complete network
isolation**: a program the tools run (ffmpeg, Lune, git) is checked by its command line only, and
some paths can still reach a network share once (see the remaining limitations below).

### Network audit (2026-12-16, offline, Claude)

An offline audit ([docs/security/network-audit.md](docs/security/network-audit.md)) looked for any
way the offline tools could reach the network. No real host was contacted (targets were a TEST-NET
address that is always refused before the OS call, loopback, or local files). Five findings were
reproduced and fixed with regression tests:

- **N1** video-mcp followed a symlink or junction inside a root that pointed to `\\host\share`
  (one SMB attempt) before refusing it, and did not recognise mapped network drives. Links are now
  walked before `realpath`; network and device targets are refused.
- **N2** media-core and video-mcp handed HLS playlists (and DASH, IMF, ffconcat, SDP, AviSynth
  inputs) to ffmpeg, which opens their entries anywhere. Refused before ffmpeg runs.
- **N3** every path-taking CLI except video-mcp touched a `\\host\share` input (37 of 42 probe
  cases). Network paths on the command line are now refused before any filesystem call (Windows).
- **N4** evidence roots/artifacts and asset-readiness references followed a link to a share.
  Refused before `realpath`.
- **N5** `tools/scan_staged.py` in a partial clone ran a lazy `git fetch`. git now runs with
  `GIT_NO_LAZY_FETCH=1` in the repository tools and evidence.

After the fixes every suite ran under a network guard (`-p netguard`) with 0 network attempts. The
guard is an opt-in CI step (never run, nothing pushed).

**Remaining limitations:** a link swapped in between the walk and `realpath` is followed once,
which can cause one SMB connection attempt (video-mcp still refuses the opened file); no real UNC symlink could be created on the test machine
(the walk is tested with fake link shapes and real local junctions); links inside a path typed
directly on the command line are only string-checked; `subst` drives, other DOS device mappings,
mount points onto network volumes and cloud-sync placeholders are not detected; POSIX network
mounts are not detected; the guard sees Python only (ffmpeg, Lune and git are checked by command
line, and a child started with an environment that drops `PYTHONPATH` is not guarded inside); the ffmpeg reference-format list matches
ffmpeg 9.0.2 and its default probesize; `PATH` entries and `TIG_FFMPEG`/`TIG_LUNE` on a share are
not checked; `GIT_NO_LAZY_FETCH` needs git 2.45 or newer. See
[docs/release/KNOWN_LIMITATIONS.md](docs/release/KNOWN_LIMITATIONS.md).

## Security reviews done (Claude only; Codex review pending)

All reviews so far were done by Claude agents, the same provider that wrote the code. They are
**not** the cross-provider review the project requires: the Codex review of every component is
PENDING (tracked in the private review backlog).

- **Interim reviews per component** (2026-12-16): reviewers saw only the spec, the contracts and the
  code, and reported reproduced defects only. Examples fixed: evidence `verify --check-build` ran
  the checked repository's git filter drivers (code execution from an evidence bundle); a quadratic
  regex on hostile notes; a frozen value passing with zero error in TweenTrace.
- **Security review A** (8 findings, all fixed with regression tests): the secret scanner read the
  working tree instead of staged blobs and missed several secret shapes; an evidence check-then-use
  race let a changed file verify; Windows batch-name bypasses (`agent.bat.`, `::$DATA`) in
  agent-kb's runner; forged ffmpeg log lines from media metadata became video-mcp results; a UNC
  path made video-mcp wait about 21 s on the network before refusing; the frames cap could be
  bypassed by a lying container duration; video-mcp kept working for minutes after its client
  closed stdin; unsafe Unicode (line separators, bidi controls) in agent-kb's install block.
- **Security review B** (9 findings plus real-run defects, all fixed): an earlier failing CameraLease
  session hidden by a later one, and forged log lines accepted; the TweenTrace easing cross-check
  never judged; dangerous repro commands labelled plain; TweenTrace chunk-count, big-integer and
  session-scan resource limits; place builders writing through junctions; parser `--out` escaping
  through a junction; launcher argument quoting on PowerShell 5.1; custom asset rules reported as
  READY; place diffs mixing results from different places; build-backend floor raised to
  setuptools >= 78.1.1.
- **Network audit** (above): N1-N5 fixed with regression tests. This was an audit by the same
  provider, not a cross-provider review.

Residual items are listed in [docs/release/KNOWN_LIMITATIONS.md](docs/release/KNOWN_LIMITATIONS.md).

Licence: MIT (see `LICENSE` at the repository root) and `THIRD_PARTY_NOTICES.md`.
