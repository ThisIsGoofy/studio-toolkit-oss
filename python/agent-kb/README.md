# tig-kb (agent_kb): knowledge-base tools for agent teams

Private, pre-release (v0, provisional names). Standard library only, Python 3.10 or newer.
Spec: `specs/knowledge-tools.md`. Contracts: `docs/contracts/CONTRACTS.md`.

It makes a folder of Markdown notes **findable by fresh agent sessions** and keeps it **honest about
staleness and evidence**. It is a thin layer next to existing retrieval engines, not a search engine.

| Command | What it does |
|---|---|
| `lint` | Front matter, status and evidence labels, staleness, superseded notes, broken links, missing entry note, orphans |
| `install` / `uninstall` | Adds, updates or removes a fenced pointer block in CLAUDE.md, AGENTS.md or similar, with backup and read-back |
| `doctor` | Runs an agent command you give, in an empty temporary folder, once per question, and scores whether it found the right note |
| `bench` | recall@k, MRR and nDCG@k of a retrieval engine (a builtin BM25 baseline, or your own engine command) |

## Install

```
pip install -e python/agent-kb        # gives the tig-kb command
python -m agent_kb --help             # works without installing, with src/ on PYTHONPATH
python tig.py kb --help               # from the repository root: no install, no PYTHONPATH
```

Tests: `cd python/agent-kb` then `python -m pytest -q` (`-m "not slow"` skips the 5,000-note test).

## Knowledge base layout

A folder of `.md` notes (any depth). Optional front matter, a small hand-parsed subset:

```
---
title: Dragon breath
status: verified            # experimental | verified | production | outdated
evidence: PLAYED            # PLAYED | SIMULATED | FORCED | DEV_UNLOCK | EMULATOR | NOT_TESTED | 64-hex record id; a [list] is allowed
reviewed: 2026-12-01
review_every_days: 30
superseded_by: topics/new-breath.md
tags: [dragon, combat]
---
```

Only `key: value` and `key: [a, b]` lines, blank lines and `#` comments are read. YAML tags, anchors,
block scalars, nested maps and duplicate keys are reported (`FRONT_MATTER_INVALID`) and never evaluated.
Optional `kb.json` at the root: `{"name": "...", "entry": "START_HERE.md", "stale_after_days": 90, "search_command": null}`.

## `tig-kb lint <kb_dir> [--today YYYY-MM-DD] [--strict] [--json]`

One finding per (note, problem), sorted by note path then code. Each finding has a `severity`:
`error`, or `info` for `LINK_CASE_MISMATCH`, `REVIEWED_MISSING` and `KB_CONFIG_UNKNOWN_KEY`.

| Code | Meaning |
|---|---|
| `FRONT_MATTER_MISSING`, `FRONT_MATTER_INVALID` | no `---` block; or a malformed, unterminated or unsupported line |
| `STATUS_INVALID`, `EVIDENCE_INVALID` | a value outside the lists above |
| `STALE` | `today − reviewed > review_every_days` (else kb.json `stale_after_days`, default 90) |
| `REVIEWED_INVALID`, `REVIEWED_IN_FUTURE`, `REVIEWED_MISSING`, `REVIEW_PERIOD_INVALID` | date problems (`REVIEWED_MISSING` only when `review_every_days` is set) |
| `OUTDATED_WITHOUT_SUPERSEDED_BY`, `SUPERSEDED_BY_MISSING`, `SUPERSEDED_BY_SELF` | `superseded_by` is resolved against the note's folder, then the KB root |
| `BROKEN_LINK` | a relative `[x](path.md)` link (inline or reference style) whose target is not a note, or leaves the KB |
| `LINK_CASE_MISMATCH` | the link works only on case-insensitive file systems (Windows, macOS) |
| `PATH_CASE_COLLISION` | two notes whose paths differ only by case |
| `ENTRY_MISSING`, `ORPHAN` | the entry note is missing; a note is not reachable by links from it |
| `NOTE_TOO_LARGE`, `NOTE_BINARY`, `NOTE_NOT_UTF8`, `NOTE_UNREADABLE` | the note was not parsed |
| `KB_CONFIG_INVALID` | kb.json is not valid, too large, or has a badly typed or non-normal value (`field` names it) |
| `KB_CONFIG_UNKNOWN_KEY` (info) | kb.json has a key the tool does not know |

Exit 0 when there are no `error` findings (`status: ok`; `empty` for a KB with no notes), 3 when there
are (`partial`). `--strict` also counts `info` findings as failures. Without `--today` the date is today
in UTC and is printed in `params.today`. Dates must use ASCII digits.

Links are found by a linear-time scanner (`agent_kb/markdown.py`, no regular expressions): inline links
with balanced parentheses in the destination, `<...>` destinations, titles, and reference definitions.
Links inside fenced code, indented code (4+ columns after a blank line, except list content), inline
code spans and HTML comments are ignored; URLs, `mailto:`, absolute paths and non-`.md` targets are not
checked. Symlinks and junctions inside the KB are never followed
(`LINK_SKIPPED` warning), so link loops cannot hang the walk. Folders starting with `.` are skipped.
Limits: `--max-note-bytes` (default 4 MiB; bigger notes are reported, not read) and `--max-notes`
(default 200,000; above it the run stops with exit 6 `RESOURCE_LIMIT`).

## `tig-kb install <target> --kb <kb_dir> [--preview | --apply] [--marker NAME] [--root DIR]`

The block is fenced by `<!-- tig-kb:NAME:start -->` / `<!-- tig-kb:NAME:end -->` (marker default `kb`)
and says where the KB is (relative to the target, or `--absolute-path`), the start note, the lookup
method and the trust rules. Its second line, `<!-- tig-kb:NAME:meta added-before=0|1 -->`, records
whether install added a line ending before the block. It is built from a fixed template plus `kb.json`
`name` and `entry` only. **No note is ever read by install**, so note text cannot become instructions.
kb.json values are used **exactly as written** or refused: a value with control characters (tabs too),
backticks, `<`, `>`, surrounding spaces, over the length limit, or a path not in normal form
(`./x.md`) gives exit 2 with `details.field` naming it; an invalid or over-64-KiB kb.json gives exit 2.
`search_command` is copied (and checked) only with `--include-search-command`.

- `--preview` (the default) prints a unified diff and writes nothing.
- `--apply` takes a lock file (`<target>.tig-kb-lock`), writes `<target>.tig-kb-backup-<UTC>` (never
  overwritten: a taken name gets `-1`, `-2`, …), appends the block or replaces the block with the same
  marker, writes atomically, reads the file back and compares every byte. On a mismatch it restores the
  backup and exits 1. Applying twice is the same as applying once (`action: unchanged`, no backup).
- Bytes outside the markers are never changed: BOM, CRLF or mixed line endings and a missing final
  newline are kept. The block uses the file's line ending. An append adds exactly one line ending
  before the block (recorded as `added-before=1`) and one after.
- `uninstall` removes the block's lines and the line ending after them. Only when the meta line says
  install added a line ending before the block, and the block is still at the end of the file, is that
  one line ending removed too. So install + uninstall gives back the original bytes, and a block the
  user wrote by hand (no meta, or `added-before=0`) leaves the user's text exactly as it was.
- If the write fails before the file is replaced (a read-only file, for example), the target is not
  modified: exit 2 `OUTPUT_UNSAFE` with `details.modified: false`, and the unneeded backup is removed.
- Refused with exit 2: a target that is a symlink or junction (`OUTPUT_UNSAFE`), outside `--root`
  (default: the current folder; checked after resolving links), not UTF-8 or containing NUL
  (`INPUT_UNSUPPORTED`), missing (unless `--create`), or with ambiguous markers (two starts, end first).
  Marker lines count only when the marker is the whole line, indented at most 3 spaces and outside
  fenced code (``` or ~~~); a marker quoted inside a sentence, a code span, a fenced or indented code
  block is left alone (`MARKERS_IN_CODE_IGNORED` warning), and a new block is appended. A target that
  ends inside an unclosed code fence is refused (exit 2): an appended block would be code there.

`tig-kb uninstall <target> [--marker NAME] [--preview | --apply] [--clean-backups]` removes the block the
same way (`--preview` and `--apply` together are an argument error, exit 2). `--marker` defaults to
`kb`, as for install.

- A file that `install --create` made records `created=1` in its meta line; when uninstall leaves such
  a file empty (nothing but the block was ever in it), `--apply` deletes the file instead of leaving
  an empty one (`file_deleted: true`; no backup, since nothing in it was yours). If you added text
  to it, only the block is removed, as usual.
- **Backups.** Every `--apply` that changes a file first writes `<target>.tig-kb-backup-<UTC time>`
  (for example `CLAUDE.md.tig-kb-backup-20261216T101500.123456Z`) next to it and keeps it. Restore by
  copying it back over the target. `--clean-backups` (with `--apply`) removes this tool's own backups
  of THAT target after the uninstall: only regular files named exactly
  `<target name>.tig-kb-backup-<UTC time>[-N]` in the target's folder, never links, folders, other
  files' backups or anything else; `--preview --clean-backups` lists them (`backups_to_remove`).
  It runs after the block is removed and the file read back, so the backup that uninstall itself just
  wrote is removed too. To remove them by hand: `rm <target>.tig-kb-backup-*`.

## `tig-kb doctor <kb_dir> --agent-cmd "<template>" --questions FILE [--yes | --dry-run]`

> **Cost:** doctor starts the agent command once per question. A real agent CLI uses your plan or API
> usage on every run. It needs `--yes`; `--dry-run` prints what would run and runs nothing.

- Questions: `[{"id": ..., "question": "...", "expect": {"note": "path.md"} | {"contains": "text"}}]`.
- A fresh temporary folder gets only the instruction file (`--instructions-name`, default `AGENTS.md`):
  a copy of `--instructions FILE`, or a generated pointer block with the KB's absolute path.
- The template is split shlex-style (on Windows backslashes stay literal), then the placeholders are
  filled **inside** each argument in a single pass (inserted text is never rescanned), so a question can
  never add arguments. It runs with `shell=False` in the temporary folder. The prompt is delivered by
  `{prompt}` (one argument), `{prompt_file}` (the path of a UTF-8 file holding the prompt, in its own
  temporary folder, removed afterwards), or stdin when the template has neither. `{cwd}` is the folder.
- **Windows batch files:** a `.cmd`/`.bat` program (also when found through PATHEXT, e.g. `claude` →
  `claude.cmd`) or `cmd.exe` is refused (exit 2) because cmd.exe re-parses its command line and quotes do
  not protect text there. `--allow-batch-shim` allows it, but any argument with `" & | < > ^ % !` or a
  line break is still refused, so use `{prompt_file}` or stdin with a shim. The same applies to
  `bench --engine-cmd`. Prefer pointing the template at the real program (`node.exe script.js`).
- **Response format:** the prompt asks for a short answer and a line `SOURCE: <path>` per note used
  (path relative to the KB), or `SOURCE: none`. Scoring:
  - an echoed prompt is ignored (text up to the last full copy, and lines equal to a prompt line);
  - `expect.note`: `found` only when a `SOURCE:` line (label case-insensitive, Markdown bold/backticks
    allowed, several paths separated by `,` or `;`) names exactly that note. Paths are compared after
    `\` → `/`, dropping `./`, making an absolute path under the KB relative, and NFC. A path that differs
    only by letter case counts when it names exactly one note case-insensitively (the rule lint uses for
    links). Mentions outside SOURCE lines never count (`I did not use a.md` is not a citation);
  - `expect.contains`: `found` when the cleaned answer contains the text (case-insensitive). A question
    whose expected text already appears in its own prompt is **not run** and reported `ambiguous`;
  - `error` on a timeout (`--timeout`, default 300 s), a nonzero exit or a program that cannot start.
  Errors or ambiguous questions make the run `partial` (exit 3).
- **Timeouts kill the whole process tree:** on Windows the command starts suspended inside a Job Object
  with KILL_ON_JOB_CLOSE (taskkill /T /F if a job cannot be made); on POSIX it gets its own session and
  the process group is killed. Closing the job after a normal exit also ends anything the agent left
  running in the background. `--timeout` must be a finite number of seconds above 0.
- The command comes only from the command line. `kb.json` `search_command` and anything else in the
  KB is never run, and is never put in the generated instruction file.

## `tig-kb bench <kb_dir> --queries FILE [--engine builtin|command] [--engine-cmd "..."] [--k 5]`

- Queries: `[{"id": ..., "query": "...", "relevant": ["path.md", ...]}]`.
- `builtin`: Okapi BM25 (k1 1.2, b 0.75, `idf = ln(1 + (N − df + 0.5)/(df + 0.5))`, unique query terms)
  over title, headings and tags (counted twice) plus body. Tokens are Unicode word runs after NFKC and
  case folding. **A baseline only**: no stemming, no phrase or fuzzy matching; Arabic diacritics split words.
- `command`: your engine, run with `{query}` and `{k}` filled inside arguments in one pass (`shell=False`,
  `--timeout` per call, process tree killed on timeout, batch files refused as for doctor). It prints a
  JSON list of paths or one path per line; absolute paths under the KB are made relative; only the first
  k are scored.
- Relevant and retrieved paths are resolved like lint resolves links: a path that differs from a note's
  only by letter case (and matches exactly one note) is replaced by the note's path, with a
  `RELEVANT_CASE_MISMATCH` / `RETRIEVED_CASE_MISMATCH` warning.
- Metrics (binary relevance): recall@k, reciprocal rank within the top k (mean: MRR) and nDCG@k
  (`DCG = Σ rel_i / log2(i+1)`, ideal DCG from `min(|relevant|, k)` hits). Means are over queries that
  ran; engine failures are listed in `errors` and make the run partial. `zero_results` and
  `zero_relevant_hits` list queries with nothing returned or nothing relevant.
- Deterministic: same inputs, same output; ties are broken by path.

## JSON output

Every command with `--json` prints one object: `schema: "tig.kb-result/v0"`, `tool: "tig-kb"`,
`command`, `status` (`ok | partial | empty`), `input`, `params`, `warnings`, `result`, following the
media-result envelope of CONTRACTS §2. Directory inputs carry `size: null, sha256: null, kind: "directory"`.
Errors print `tig.error/v0` objects with the contract's exit codes. No JSON Schema file exists yet for
`tig.kb-result/v0` (see an internal stream report (not published)).

## Measured

5,001 generated notes (5.8 MB): lint 0.68 s, bench (200 queries, builtin) 2.50 s, median of 3, on one
Windows 11 machine, 2026-12-16, after the review fixes (VERIFIED). Every parser is linear: a 1 MB hostile
line (heading padding, unclosed links, backticks, brackets) is handled in well under 2 s (tested). Details: `docs/measurements/knowledge-tools.md`.

## What it does not do

- It does not judge whether a note is *true*; only whether its labels, dates and links are consistent.
- No embeddings, no network access, no telemetry, no YAML library: the front matter subset only.
- `doctor` scores citations by text match; it cannot tell whether the agent really read the note.
- No file locking across machines (the lock file is local and advisory).
