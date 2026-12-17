# video-mcp (Stream E, v0, provisional name)

An MCP server that gives agents **deterministic, structured facts about video files** without
uploading media or guessing: probe, integrity scan, scene cuts, black / frozen / silent segments,
loudness, true peak, A/V offset, frames and contact sheets, motion events, and a `qc` composite.
Model-based description is optional, **local only**, and behind a human approval and an image budget.

- Transport: MCP over **stdio**, newline-delimited JSON-RPC 2.0, written with the standard library
  (no MCP SDK). Implements `initialize`, `notifications/initialized`, `ping`, `tools/list`,
  `tools/call` and `notifications/cancelled`.
- Protocol revisions: the handshake ("legacy") revisions `2025-11-25`, `2025-06-18`, `2025-03-26`
  and `2024-11-05`. A client asking for another version gets `2025-11-25`. The handshake-free
  `2026-07-28` revision is not implemented; its `server/discover` probe gets `-32601`, which the
  public spec defines as the signal to fall back to `initialize`.
- Dependencies: Python ≥ 3.10 standard library. Measurements come from
  **media-core through its CLI only** (`python -m media_core <cmd> ... --json`, subprocess) and from
  ffmpeg filters. ffmpeg/ffprobe are found by `--ffmpeg/--ffprobe`, then `TIG_FFMPEG/TIG_FFPROBE`,
  then `PATH`.

## Install / run

```
python -m video_mcp --root <MEDIA_DIR> [--root <ANOTHER_DIR>] [--out <OUT_DIR>]
```

With the source tree instead of an installed package: put `<REPO>/python/video-mcp/src` on `PYTHONPATH`,
or use the repository's launcher, which needs no `PYTHONPATH` and points the media-core child at
`<REPO>/python/media-core/src` by itself (unless `--media-core-path` or `VIDEO_MCP_MEDIA_CORE_PATH`
is given): `<PYTHON_WITH_NUMPY> <REPO>/tig.py video-mcp --root <MEDIA_DIR>` (same options).

**Locating media-core** (it is a separate package and needs numpy):
- `--media-core-python <EXE>`: the interpreter that runs `-m media_core` (default: the server's own).
  It must have numpy; if it does not, every media-core measurement fails and `qc` reports those
  checks as `not_measured`.
- `--media-core-path <DIR>` or `VIDEO_MCP_MEDIA_CORE_PATH=<DIR>`: a folder put first on the child's
  `PYTHONPATH` (for a source checkout: `<REPO>/python/media-core/src`). With neither, the
  installed `media_core` package is used.

Other options: `--timeout S` (per subprocess, default 600; the whole process tree is killed when it
expires), `--max-images N` (default 4 per call), `--max-image-bytes B` (default 1 500 000),
`--max-message-bytes B` (default 4 MiB), `--workers N` (concurrent calls, default 4),
`--log-level`. Logs go to stderr only.

### Client configuration (placeholders, replace every `<...>`)

Claude Code, project `.mcp.json`:

```json
{
  "mcpServers": {
    "video": {
      "command": "<PYTHON_WITH_NUMPY>",
      "args": ["-m", "video_mcp", "--root", "<MEDIA_DIR>",
               "--media-core-path", "<REPO>/python/media-core/src"],
      "env": {
        "PYTHONPATH": "<REPO>/python/video-mcp/src",
        "TIG_FFMPEG": "<FFMPEG_EXE>",
        "TIG_FFPROBE": "<FFPROBE_EXE>"
      }
    }
  }
}
```

Claude Code expands `${VAR}` and `${VAR:-default}` in `command`, `args` and `env` of `.mcp.json`, so a
file checked into a project can name machine paths through variables instead of placeholders, e.g.
`"command": "${TIG_PYTHON}"`, `"--media-core-path", "${TIG_TOOLKIT}/python/media-core/src"`,
`"TIG_FFMPEG": "${TIG_FFMPEG}"`. A variable that is not set (and has no default) makes the server
fail to load, which `/mcp` shows.

The same server from the command line (stdio; every option, `-e` included, comes **before** the
server name, and `--` separates the name from the server's own command; `--scope project` writes the
`.mcp.json` above, `--scope local` (the default) keeps it to you):

```bash
claude mcp add --transport stdio --scope project \
  -e PYTHONPATH=<REPO>/python/video-mcp/src \
  -e TIG_FFMPEG=<FFMPEG_EXE> \
  -e TIG_FFPROBE=<FFPROBE_EXE> \
  video -- <PYTHON_WITH_NUMPY> -m video_mcp --root <MEDIA_DIR> --media-core-path <REPO>/python/media-core/src
```

With the launcher no `PYTHONPATH` is needed:
`claude mcp add --transport stdio -e TIG_FFMPEG=<FFMPEG_EXE> -e TIG_FFPROBE=<FFPROBE_EXE> video -- <PYTHON_WITH_NUMPY> <REPO>/tig.py video-mcp --root <MEDIA_DIR>`.
On Windows write the paths with forward slashes or quote them (`"C:/Tools/ffmpeg/bin/ffmpeg.exe"`).
`claude mcp list` / `/mcp` show whether it started.

Codex, `~/.codex/config.toml`:

```toml
[mcp_servers.video]
command = "<PYTHON_WITH_NUMPY>"
args = ["-m", "video_mcp", "--root", "<MEDIA_DIR>", "--media-core-path", "<REPO>/python/media-core/src"]
env = { PYTHONPATH = "<REPO>/python/video-mcp/src", TIG_FFMPEG = "<FFMPEG_EXE>", TIG_FFPROBE = "<FFPROBE_EXE>" }
# Codex gives up on a tool call after tool_timeout_sec (60 s unless set); the server's own limit is
# --timeout (600 s per subprocess). Set the client's limit above the server's, or lower --timeout:
tool_timeout_sec = 660
```

A client that gives up earlier than the server sees a timeout while the measurement goes on; the
server kills the subprocess tree only at its own `--timeout` (or on `notifications/cancelled`).

### Files the server writes, and how to remove them

- `--out` (default `<first root>/.video-mcp-out`, **inside your media folder**): one fresh folder per
  call that writes images, named `<tool>-<UTC time>-<random>` (PNGs plus their JSON), and the
  default describe ledger `describe-ledger.jsonl` with its `describe-ledger.jsonl.lock`. Pass
  `--out <DIR>` to keep them out of the media folder (created if missing).
- Next to the approvals file (only with `--approvals`): `<approvals>.spent.jsonl` (the spend
  record) and `<approvals>.lock`.
- To clean up: stop the server, then delete the per-call folders, or the whole `--out` folder
  (`rm -rf <MEDIA_DIR>/.video-mcp-out`; PowerShell:
  `Remove-Item -Recurse -Force <MEDIA_DIR>\.video-mcp-out`). The `.lock` files are empty and safe to
  delete while no server runs.
- **Ledger and spend record go together.** Deleting `describe-ledger.jsonl` while
  `<approvals>.spent.jsonl` still names its lines makes every later describe run fail with
  `EVIDENCE_TAMPERED` (on purpose: that is how a rolled-back ledger is caught). Keep both, or delete
  the ledger, the spend record and the approvals file together, which also discards every approval
  and its remaining budget: a decision for the human who approves runs.

## Security model

- **Allowed roots.** Every media path is resolved (symlinks and junctions followed, `..` collapsed)
  and must land inside a `--root` (default: the current directory); relative paths start at the
  first root. Escapes, network (UNC) paths and device / extended paths (`\\.\`, `\\?\`) are input
  errors: `isError` with `ARGUMENT_INVALID` and `details.reason` = `outside_roots`, `network_path` or
  `device_path` (until the DX fixes of 2026-12-16 they were `OUTPUT_UNSAFE`, which CONTRACTS groups
  with outputs); NUL bytes, `:` streams (Windows) and malformed paths are `ARGUMENT_INVALID` too. An
  approvals file inside `--out`, or the same file as the ledger, is `ARGUMENT_INVALID`.
- **Check-then-use (TOCTOU).** The input is opened **once** and held open for the whole call. The
  *opened handle's* final path (Windows `GetFinalPathNameByHandleW`; `/proc/self/fd` or
  `F_GETPATH` elsewhere) must be inside a root; that verified path is what ffmpeg and media-core
  get, and the SHA-256 in `input` is read through the held handle. After every subprocess the
  server checks that the path still names the same file (device, file id, size, mtime) as the held
  handle; otherwise the call fails with `INPUT_CHANGED` (exit class 2) and no result. Delegated
  tools also compare media-core's own `input.sha256` with the held file's. On Windows the held
  handle also blocks renaming the folders above it. *Residual risk:* a link swapped in and swapped
  back while a subprocess runs (both inside the call) is not seen by the identity check; for
  delegated tools the hash comparison still catches it, for the filter tools and `qc` (which run
  media-core with `--no-hash`) it is not caught. The attacker needs write access inside a root.
- **Outputs** go only into fresh, server-named folders under `--out`
  (default `<first root>/.video-mcp-out`). Write failures are exit-2-class errors (`OUTPUT_UNSAFE`).
- Input paths reach ffmpeg as `file:<path>`, so `%d`, `concat:` and similar are never interpreted.
  Filter graphs never contain client text (only numbers the schema validated).
- **stdout is protocol only**: at start-up fd 1 is duplicated for the protocol, and fd 1,
  `sys.stdout` and the Windows standard-output handle are pointed at stderr.
- **Subprocesses** run without a shell, with a timeout; on timeout or cancellation the whole tree is
  killed (Windows Job Object with kill-on-close, `taskkill /T` fallback; POSIX process group).
- Limits: message size (`-32600` when exceeded, the server keeps going), batch size 100, ffmpeg log
  lines 64 KiB, media-core output 64 MiB, images per call and per image.
- **Queue bound.** At most `--max-pending` (64) requests and `--max-queued-bytes` (64 MiB) of
  request text are queued or running; more get `-32000` "Server busy" at once. Every request id gets
  exactly one response (a cancelled call gets none, as MCP requires); a response that cannot be
  encoded (for example a lone surrogate) is replaced by `-32603` for the same id, without the text.
- **Invalid Unicode.** A message whose decoded JSON holds a lone surrogate escape (`"\\ud800"`)
  anywhere is refused: `-32600` for that id when the id itself is usable, else `-32700` with id null.
- **Output caps** (checked from `ffprobe` before anything is written; over a cap → `ARGUMENT_INVALID`):
  `frames` writes at most `--max-output-frames` (1000) images per call and `every` must be
  ≥ 0.001 s; one contact sheet canvas is at most `--max-sheet-pixels` (40 000 000, estimated with
  margins and labels), at most `--max-sheets` (20) sheets per call; one call writes at most
  `--max-output-pixels` (500 000 000) pixels. On an error, timeout, cancellation or changed input
  the call's output folder is **deleted**: a folder under `--out` is always a complete result.
- No network, except `describe_frames` to a **loopback** model URL the operator configured.

## Tools

Every success is one text item holding JSON. Delegated tools return **media-core's own
`tig.media-result/v0` envelope verbatim**. The ffmpeg-filter tools and `qc` return the same envelope
shape with `"tool": "video-mcp"`. Failures are `isError: true` with a `tig.error/v0` object
(media-core's own error objects are passed through unchanged, including `details.partial_result`
on `RESOURCE_LIMIT`). JSON-RPC-level errors: `-32700` parse, `-32600` invalid request, `-32601`
unknown method, `-32602` bad params / unknown tool, `-32002` request before `initialize`.
Arguments that break a tool's schema are tool errors (`ARGUMENT_INVALID`), as MCP 2025-11-25
recommends, so the model can correct itself.

| Tool | Backed by | Result |
|---|---|---|
| `probe` | `media_core probe` | streams, time bases, rates, sizes, `has_audio` |
| `scan` | `media_core scan` | integrity: frames, VFR, discontinuities, decode errors, truncation |
| `motion_events` | `media_core motion-events` | `events[{start, end, ...}]` in a region |
| `frames` | `media_core frames` | PNGs at `times` or `every`; `include_images` adds image items |
| `sheet` | `media_core sheet` | contact sheets + `sheet.json`; `include_images` |
| `scenes` | ffmpeg `select='gt(scene,T)'` + `metadata` + `showinfo` | `scenes[{t, pts, score, index, t_resolution}]` |
| `black_frames` | ffmpeg `blackdetect` + `showinfo` | `segments[{start, end, end_exclusive, duration, ...}]` |
| `frozen_frames` | ffmpeg `freezedetect` + `showinfo` | same |
| `silences` | ffmpeg `silencedetect` | same (sample times) |
| `loudness` | `media_core loudness` | BS.1770-4 integrated, momentary/short-term max, LRA |
| `true_peak` | `media_core true-peak` | dBTP, sample peak |
| `av_offset` | `media_core av-offset` | pairs; `visual_events` may be a whole `motion_events` result |
| `qc` | all of the above | `verdict` and `checks[]`, each `pass/fail/not_measured` with the measured number |
| `describe_frames` | optional local model | plan / run (see below) |

**Times.** The filter tools run ffmpeg with `-copyts` (container time, never re-zeroed) and
`-fps_mode passthrough` (no frame-rate conversion). `showinfo` lists every frame's integer PTS and the
time base; each time is `pts × time_base` exactly. The detectors' own printed times (6 significant
digits) are snapped to the nearest frame; `max_snap_error` reports the largest snap. For video
segments `start` and `end` are the first and last frames in the segment (CONTRACTS C-T3),
`end_exclusive` is the first frame after it (ffmpeg's `*_end`), `duration` is ffmpeg's
(`end_exclusive − start`). A segment still running at the end of the stream is `open_ended`.
Silences carry sample times; `end` is one sample before ffmpeg's `silence_end`.

**Parse visibility.** Lines are parsed with plain string scanning (no regular expressions), with
any number of `[ctx @ addr]` prefixes. Each result reports `parsed_lines`,
`unparsed_relevant_lines` (first 20) and `unparsed_relevant_count`; any miss, PTS discontinuity or
decode error makes the status `partial`.

**`qc` defaults** (all are parameters): loudness −14 LUFS ± 1 LU, true peak ≤ −1 dBTP, longest
black segment ≤ 0 s (detected from 0.1 s), longest frozen segment ≤ 1 s (detected from 0.5 s),
longest silence ≤ 1 s (detected from 0.5 s at −60 dB). The verdict is `fail` if any check
fails, `pass` only if **every** check passed, otherwise `incomplete`. No audio, audio too short for
integrated loudness, a failed sub-measurement, or an incompletely parsed log all give
`not_measured`, never `pass`. There are no taste checks.

Strictness (a check passes only on a clean measurement):

| Check | `pass` only if | `fail` | `not_measured` |
|---|---|---|---|
| integrity | media-core `scan` status `ok`, `kept_frames` > 0, no decode errors / discontinuities / truncation, one frame size, the filter pass decoded the whole input | scan `partial` (damage measured), frame size changes, ffmpeg filter pass failed | no timed frames (`kept_frames` 0, e.g. a raw `.h264`), scan failed, no video |
| black / frozen | the filter pass was clean and the scan was `ok` | a measured segment longer than the limit (stands even when partial) | otherwise (reason given) |
| silence | the filter pass had no unparsed lines or decode errors | as above | otherwise |
| loudness / true_peak | media-core status `ok`, value present, no decode errors in the filter pass | outside the target | media-core `partial`/`empty`/error, decode errors, null value |

A black (or frozen) segment that lasts to the end of the stream is reported `open_ended`, with
`end` = the last frame and `end_exclusive` = the end of the stream; ffmpeg prints the last frame's
time as `black_end` there, so the server marks real ends with ffmpeg's `lavfi.black_end` frame
metadata and treats an unmarked end as the end of the stream.

## `describe_frames` (optional, gated)

Disabled unless the server is started with both `--model-url http://127.0.0.1:<PORT>/v1` and
`--model-name <NAME>`. Only loopback hosts are accepted (`127.0.0.0/8`, `::1`, or `localhost` that
resolves only to loopback); the request goes to the checked IP with no proxy and no redirects.
The answer is read from `message.content`, falling back to `message.reasoning_content`;
`answer_field` says which. The model's text is marked `model_output_untrusted: true`.

1. `mode: "plan"` returns the plan (input SHA-256, frame times, image count and size, prompt,
   token limit, model, estimated tokens) and `plan_hash` = SHA-256 of the plan's canonical JSON
   (sorted keys, no spaces, UTF-8).
2. A human approves it: `python -m video_mcp approve <plan_hash> --budget-images N --approvals <FILE>`
   appends an approval and prints its token. Start the server with `--approvals <FILE>`; the file
   must be outside the server's `--out` folder. The server only reads it, again on every run.
3. `mode: "run"` with the same arguments plus `approval_token`. The plan is rebuilt and hashed; a
   different hash, an unknown or revoked token, or a run that needs more images than remain is
   refused. Images are charged to a hash-chained ledger (`--ledger`, default
   `<out>/describe-ledger.jsonl`, storing only a hash of the token) **before** the model is called.
   A broken chain, or a ledger missing lines this server wrote, refuses every run.
4. **Several servers.** The read-check-append is done under OS file locks (`msvcrt.locking` on
   Windows, `fcntl.flock` elsewhere) on `<approvals>.lock` and `<ledger>.lock`, so servers sharing the
   files cannot overspend.
5. **Spend record.** Each charge is also appended to `<approvals>.spent.jsonl` (token hash, images,
   ledger path, ledger line hash). The spent count is the larger of the ledger's and the spend
   record's; spend-record lines missing from their ledger (deleted or rolled back, even between
   restarts) refuse every run with `EVIDENCE_TAMPERED`, and pointing the server at a fresh `--ledger`
   does not reset the budget. *Residual risk:* someone who can delete **both** the ledger and the
   spend record (or edit them consistently) can reuse a budget; the files are tamper-evident, not
   tamper-proof. The approvals folder should be writable by the human only.

## Tests

```
cd python/video-mcp
TIG_FFMPEG=<FFMPEG_EXE> TIG_FFPROBE=<FFPROBE_EXE> <PYTHON_WITH_NUMPY> -m pytest tests -q          # all
... -m pytest tests -q -m "not slow"                                                              # quick
<PYTHON_WITH_NUMPY> tests/perf/measure_qc.py 10 60                                               # measurement
```

Fixtures are generated with ffmpeg lavfi under `tests/_generated/` (ignored) with their ground truth
(`tests/gen.py`). The tests start the real server as a subprocess and talk MCP to it
(`tests/mcp_client.py`); media-core is taken from `../media-core/src`.

## Accuracy and performance

Measured (VERIFIED, 2026-12-16, Windows 11, ffmpeg 9.0.2): see `docs/measurements/video-mcp.md`
and an internal stream report (not published). Scene cuts and black/frozen segments within one frame of
the generated truth; silences within 10 ms; A/V offset within 1 ms through `motion_events → av_offset`.
`qc` on a 60 s 1080p60 clip with audio: about 4 s, tree peak about 157 MB (ffmpeg included), server
process about 30 MB.

## What it does not do

- No cloud models, no uploads, no telemetry. No taste or aesthetic judgement.
- No MCP resources, prompts, sampling, logging capability, progress notifications or tasks; no
  HTTP transport; no `2026-07-28` (handshake-free) protocol.
- Scene detection is ffmpeg's scene score: fades and dissolves may give no cut or several.
- Ledger protection is tamper-evident, not tamper-proof: deleting or rewriting both the ledger and
  the spend record next to the approvals file is not detected.
- The token estimate for `describe_frames` is a rough estimate (`ceil(w×h/750)` per image).
