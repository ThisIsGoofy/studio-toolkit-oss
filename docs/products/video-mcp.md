# Video Analysis MCP (`video-mcp`): measured video facts for agents

**Status:** Verified offline (`describe_frames`: Experimental). Implemented; offline-tested on Windows 11 with ffmpeg 9.0.2 (real server subprocess,
real MCP framing). Optional model description tested only against a fake loopback server. Claude-only
reviews done; Codex cross-provider review PENDING. Package README:
[`python/video-mcp/README.md`](../../python/video-mcp/README.md).

## Problem solved

An agent asked "is this trailer OK?" either guesses from a few frames or uploads the video
somewhere. `video-mcp` is an MCP server (stdio) that answers with deterministic measurements on
the local machine: integrity, scene cuts, black / frozen / silent segments, loudness, true peak,
A/V offset, frames and contact sheets, and a `qc` verdict that never turns "not measured" into
"pass".

## Features (what exists)

- MCP over stdio (newline-delimited JSON-RPC 2.0, standard library, no MCP SDK): `initialize`,
  `ping`, `tools/list`, `tools/call`, `notifications/cancelled`. Protocol revisions 2024-11-05
  to 2025-11-25.
- 14 tools: `probe`, `scan`, `motion_events`, `frames`, `sheet`, `loudness`, `true_peak`,
  `av_offset` (delegated to Media Core's CLI), `scenes`, `black_frames`, `frozen_frames`,
  `silences` (ffmpeg filters with PTS-exact times), `qc` (composite), `describe_frames`
  (optional, local model only, human-approved plan, image budget, hash-chained ledger).
- Allowed roots, held input handles with identity checks, output caps, process-tree kill on
  timeout or cancel.

## Quick start (run 2026-12-16 on commit `eb4cd94`, Windows 11, Python 3.12.16, ffmpeg 9.0.2)

Start the server from the repository root with no install (it finds Media Core's sources itself):

```bash
python tig.py video-mcp --root /path/to/media --out /path/to/mcp-out
```

A real client keeps stdin open; a small Python client (in a scratch folder, not in the
repository) sent `initialize`, `notifications/initialized`, `tools/list` and one `tools/call`
of `qc` on the 3 s test clip from [media-core.md](media-core.md), then closed stdin:

```text
initialize -> 2025-11-25 {'name': 'video-mcp', 'title': 'Video analysis (deterministic)', 'version': '0.0.0'}
tools/list -> 14 tools: probe, scan, motion_events, frames, sheet, scenes, black_frames, frozen_frames,
              silences, loudness, true_peak, av_offset, qc, describe_frames
qc -> ok verdict fail [('integrity', 'pass', 0), ('black', 'fail', 1.47), ('frozen', 'fail', 1.47),
      ('silence', 'fail', 1.86), ('loudness', 'fail', -16.02), ('true_peak', 'pass', -5.90)]
server exit 0
```

The clip is mostly black, still and silent, so `qc` correctly fails it against its defaults
(loudness -14 LUFS +/- 1 LU, no black, at most 1 s frozen or silent). Client set-up for Claude
Code (`.mcp.json`, `claude mcp add`) and Codex (`config.toml`, `tool_timeout_sec`) is in the
package README.

## Architecture

`server.py` (framing, queue bound, one writer thread, shutdown on stdin EOF), `tools.py` and
`schema.py` (tool definitions and argument checks), `paths.py` (allowed roots, UNC/device refusal,
held handles), `mediacore.py` (Media Core CLI subprocess, `VIDEO_MCP_MEDIA_CORE_PATH` /
`--media-core-path`), `filters.py` + `ffparse.py` (ffmpeg filter passes, instance-tagged log
parsing), `qc.py`, `describe.py` (plan / approve / run, loopback HTTP only), `procs.py`
(Job Object / process group).

## Compatibility

Python >= 3.10 (standard library; Media Core's child needs numpy); tested on 3.12.16, Windows 11,
ffmpeg 9.0.2. See [`docs/release/COMPATIBILITY.md`](../release/COMPATIBILITY.md).

## Security boundaries

- Network: none, except `describe_frames` to a loopback model URL the operator configured
  (`127.0.0.0/8`, `::1`, or `localhost` resolving only to loopback; no proxy, no redirects).
- Input paths given as UNC (`\\host\share`), on a mapped network drive, or as device paths are
  refused **before** any filesystem call. A symlink or junction **inside** an allowed root is
  walked component by component before `realpath`: a link to a network location that is not a
  configured root, to a device form, a loop or an unreadable link is refused without being followed
  (network audit N1). Remaining gap: a link swapped in between that walk and `realpath` is followed
  once (the opened file is still refused by the final-path check).
- HLS/DASH/IMF/concat/SDP/AviSynth/VapourSynth inputs, which make ffmpeg open other files, are
  refused before ffmpeg runs (`INPUT_UNSUPPORTED`, `reason: reference_format`; network audit N2).
- Client text never enters an ffmpeg filter graph; ffmpeg log lines count only with the run's
  random instance tag (forged metadata lines are `partial`, never a result).
- stdout carries protocol only; outputs go to fresh server-named folders under `--out` (default:
  `<first root>/.video-mcp-out`, inside your media folder).
- The describe ledger is tamper-evident, not tamper-proof.

## Known limitations

- Closing stdin cancels every in-flight and queued call (security fix): a piped one-shot script that
  closes stdin right after sending gets no `tools/call` answer. Real MCP clients keep stdin open.
- No resources, prompts, sampling, progress notifications, HTTP transport or the 2026-07-28
  handshake-free revision.
- Scene detection is ffmpeg's scene score (fades may give zero or several cuts).
- `describe_frames` was never run against a real local model.
- All limits: [`docs/release/KNOWN_LIMITATIONS.md`](../release/KNOWN_LIMITATIONS.md).

## Test evidence

- `python/video-mcp`: 93 passed, 2 skipped in the clean-checkout run of 2026-12-16 (tests start
  the real server and speak MCP to it). One skip needs the symlink privilege to create a real link
  to a network share; the other is environment-dependent (a test that skips when `media_core` is
  importable in the interpreter; INFERRED). A rerun the same day in an interpreter without
  `media_core` installed gave 94 passed, 1 skipped. See
  [TEST_RESULTS.md](../release/TEST_RESULTS.md).
- Real install test (2026-12-16, fresh clone and venv): `initialize` + `tools/list` returned 14 tools.
- Measurements (VERIFIED): `qc` on a 60 s 1080p60 clip about 4 s, tree peak about 157 MB
  ([`docs/measurements/video-mcp.md`](../measurements/video-mcp.md)).
- Reviews: Claude-only interim review (10 defects + a fresh-checkout test bug), Claude security
  review A (log injection, UNC delay, frames cap, orphaned server after EOF), all fixed with
  regression tests. Codex cross-provider review PENDING (backlog item 9).

## Contributing

See [`CONTRIBUTING.md`](../../CONTRIBUTING.md). Licence: MIT (see `LICENSE` at the repository root) and `THIRD_PARTY_NOTICES.md`.
