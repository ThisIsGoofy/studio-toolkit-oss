# Spec: Video Analysis MCP (Stream E), v0

**Audience:** the implementer of `python/video-mcp/` (import name `video_mcp`; provisional).

**Read first:** `docs/contracts/CONTRACTS.md`, the media-core specs (`specs/media-core-video.md`, `specs/media-core-audio.md`) and the public MCP specification (modelcontextprotocol.io: lifecycle, the stdio transport, `tools/list` and `tools/call`).

**Dependencies:** the standard library plus **media-core through its CLI only**. Run `python -m media_core <cmd> ... --json` as a subprocess and parse the `tig.media-result/v0` envelope. That envelope is the frozen interface; do not import media-core internals. ffmpeg/ffprobe are found as in CONTRACTS §4. **No MCP SDK:** implement the stdio JSON-RPC 2.0 framing per the public spec.

## 1. Purpose
Give agents **deterministic, structured facts about video** without uploading media or guessing:
- probe;
- scenes / cuts;
- black and frozen frames;
- silences;
- loudness;
- A/V offset;
- frames and contact sheets for viewing;
- motion events.

Model-based description is optional, **local only** in v0, and gated.

## 2. Server
- **Start:** `python -m video_mcp` speaks MCP over stdio, newline-delimited JSON-RPC 2.0. It implements `initialize` (`protocolVersion` negotiation: answer with the version the client sent if it is supported, otherwise the latest version this server supports), `notifications/initialized`, `tools/list`, `tools/call` and `ping`.
- **Unknown methods** → JSON-RPC error -32601. **Malformed JSON** → -32700. **Bad params** → -32602.
- **Tool failures** are tool results with `isError: true`, and the text is the `tig.error/v0` JSON.
- **Output:** never write anything but protocol messages to stdout; logs go to stderr.
- **Tool results:** `content: [{type: "text", text: <JSON string>}]`. Image results add `{type: "image", data: <base64 PNG>, mimeType: "image/png"}`, only when requested and only under a size cap (default 1.5 MB per image, 4 images per call).

**Allowed roots (security):**
- Media paths must resolve inside one of the roots given at launch with `--root DIR` (repeatable). If none is given, the root is the current directory.
- Anything outside → `isError`, `OUTPUT_UNSAFE`/`ARGUMENT_INVALID`.
- Output directories are created only under `--out DIR` (default `<first root>/.video-mcp-out`).

## 3. Tools (input schemas are JSON Schema in `tools/list`)

| Tool | Backed by | Notes |
|---|---|---|
| `probe` | `media_core probe` | |
| `scan` | `media_core scan` | integrity |
| `motion_events` | `media_core motion-events` | region, threshold, gap |
| `frames` | `media_core frames` | `--times` or `--every`; optional `include_images` |
| `sheet` | `media_core sheet` | optional `include_images` |
| `scenes` | ffmpeg `scdet` filter (or `select='gt(scene,T)'` + `showinfo`) | Times are **PTS** from showinfo; threshold param. Returns `[{t, score}]` |
| `black_frames` | ffmpeg `blackdetect` | `[{start, end, duration}]`, PTS-based |
| `frozen_frames` | ffmpeg `freezedetect` | `[{start, end, duration}]` |
| `silences` | ffmpeg `silencedetect` | `[{start, end, duration}]`, with the noise dB and minimum duration params |
| `loudness` | `media_core loudness` | |
| `true_peak` | `media_core true-peak` | |
| `av_offset` | `media_core av-offset` | can take `visual_times` from a previous `motion_events` call result |
| `qc` | the composite above | One call reports: integrity, black / frozen / silence segments, loudness and true peak against **targets given as parameters** (defaults: −14 LUFS ±1, true peak ≤ −1 dBTP). Every check is `pass/fail/not_measured` with the measured number. **No taste checks**: nothing like "looks good" is ever reported as passed |
| `describe_frames` | optional local model | See §4 |

**Parsing rules for the ffmpeg-filter tools:** parse stderr lines tolerantly (any number of `[ctx @ addr]` prefixes). The result reports `parsed_lines` and `unparsed_relevant_lines`, so parse misses are visible.

## 4. `describe_frames` (optional, gated)
- **Endpoint:** any **OpenAI-compatible** local endpoint (`--model-url http://127.0.0.1:PORT/v1`, `--model-name`).
- **Disabled unless both are given.** It refuses non-loopback hosts in v0; cloud models are not supported yet.
- **Reasoning models:** read the answer from `message.content`, falling back to `message.reasoning_content` when content is empty. Report which field was used.

**Plan → approve → budget gate:**
1. `describe_frames` with `mode: "plan"` returns a plan: frame times, image count, estimated tokens and the model. It also returns `plan_hash` = SHA-256 of the canonical plan JSON.
2. Execution requires `mode: "run"` with `approval_token`. The token is checked against an approval file that lives **outside the server's write scope** (`--approvals FILE`, created by the human with `python -m video_mcp approve <plan_hash> --budget-images N`). The server only reads it.
3. A run whose plan hash differs from the approved one, or that exceeds the remaining budget, is refused. The budget is decremented in a separate ledger file that the server appends to; the approvals file is never written by the server.

## 5. Tests (pytest; fixtures generated with ffmpeg lavfi in tmp; no GPU, no network)
Required tests:
- `test_initialize_and_tools_list`: protocol version negotiation; every tool listed with a valid schema.
- `test_jsonrpc_errors`: -32700, -32601 and -32602; `isError` on tool failures; stdout carries only protocol messages (a stray print → test fails).
- `test_roots_enforced`: an outside path, `..`, and a symlink escape where possible.
- `test_scenes_known_cuts`: a generated clip with cuts at known PTS, within one frame.
- `test_black_frozen_silence_known_segments`: within one frame or 10 ms.
- `test_qc_targets_and_not_measured`: no audio → loudness `not_measured`, never pass.
- `test_media_core_delegation`: each delegated tool's JSON equals media-core's own result.
- `test_av_offset_chain`: `motion_events` output → `av_offset`, giving the known offset.
- `test_image_caps`.
- `test_describe_disabled_by_default`.
- `test_describe_gate`: plan hash binding, approval file read-only, budget ledger, wrong hash refused, budget exhausted refused, non-loopback refused. Uses a **fake local OpenAI-compatible server** (`http.server` in a thread) that returns an empty `content` with `reasoning_content` filled.
- `test_non_ascii_paths`.

If the audio commands of media-core are not yet available on the branch, those tests are skipped **with an explicit reason**, and STATUS lists them as NOT RUN.

**Measurements:** time and peak memory for `qc` on a 60 s 1080p clip with audio → `docs/measurements/video-mcp.md`.

## 6. Deliverables
- `python/video-mcp/`: pyproject, src, tests and a README, including a client config example for Claude Code / Codex with placeholder paths.
- `docs/measurements/video-mcp.md`.
- an internal stream report (not published).
