# Spec: Knowledge Tools (Stream H), v0

**Audience:** the implementer of `python/agent-kb/` (CLI `tig-kb`, import name `agent_kb`; provisional).

**Read first:** `docs/contracts/CONTRACTS.md`, with result schema `tig.kb-result/v0`. Standard library only.

## 1. Purpose
Make a team's knowledge **findable by fresh agent sessions** and keep it **honest about staleness and evidence**. This is a thin layer that interoperates with existing retrieval engines. It is not a new search engine.

## 2. Knowledge base layout (input)
- A folder of Markdown notes. Optional YAML-like front matter, a small subset parsed by hand: `key: value` scalars and `key: [a, b]` lists, between `---` lines.
- Recognised keys:
  - `title`, `status` (experimental | verified | production | outdated);
  - `evidence` (PLAYED | SIMULATED | FORCED | DEV_UNLOCK | EMULATOR | NOT_TESTED, or an evidence record id);
  - `reviewed` (YYYY-MM-DD) and `review_every_days`;
  - `superseded_by` and `tags`.
- An optional `kb.json` at the root:

```json
{"name": "...", "entry": "START_HERE.md", "stale_after_days": 90, "search_command": null}
```

## 3. Commands

### 3.1 `tig-kb lint <kb_dir> [--today YYYY-MM-DD]`
Reports one finding per note:
- missing front matter;
- an invalid `status` or `evidence` value;
- **stale:** `today − reviewed > review_every_days` (or `stale_after_days`);
- `outdated` without `superseded_by`;
- `superseded_by` pointing to a missing note;
- broken relative links `[x](path.md)`;
- an `entry` file missing;
- notes unreachable from `entry` by links (orphans).

**Exit codes:** 0 when clean or only info-severity findings; 3 (partial) when there are error-severity findings; `--strict` makes info-severity findings count as errors (CONTRACTS §9). `--today` makes the output deterministic.

### 3.2 `tig-kb install <target_file> --kb <kb_dir> [--preview | --apply] [--marker NAME]`
Adds a **pointer block** to an agent instruction file (CLAUDE.md, AGENTS.md or similar).

**The block:**
- is fenced by `<!-- tig-kb:NAME:start -->` / `<!-- tig-kb:NAME:end -->`;
- contains the KB path and the lookup method;
- is built from a fixed template plus `kb.json` values only;
- **never copies note text**, so untrusted note content can never become instructions.

**Modes:**
- `--preview` prints a unified diff and changes nothing.
- `--apply` does the following:
  1. writes a timestamped backup next to the target (`.tig-kb-backup-<UTC>`);
  2. appends the block, or replaces an existing block with the same marker; content outside the markers is never altered;
  3. reads the file back and verifies the block byte-for-byte and the rest unchanged; on mismatch it restores the backup and exits 1.

**Refusals:** a target that is a symlink, outside the user's chosen directory, or not UTF-8 → exit 2.

- `tig-kb uninstall <target_file> --marker NAME [--apply]` removes the block, the same way.

### 3.3 `tig-kb doctor <kb_dir> --agent-cmd "<command template>" [--questions FILE] [--timeout S]`
The **fresh-session discovery test**.

**Setup:** a temporary empty folder contains only an instruction file with the installed pointer block, copied from `--instructions FILE` or generated.

**Run:** for each question from `--questions` (JSON: `[{id, question, expect: {note: "path.md"} | {contains: "text"}}]`):
1. Run the agent command template. Placeholders are `{prompt}` and `{cwd}`; the command is run with `shell=False` after `shlex`-style splitting, and the argv is shown in the result.
2. The prompt asks the agent to answer and to cite the note path it used.
3. Score:
   - `found` when the answer cites the expected note path, or contains the expected text;
   - otherwise `missed`;
   - `error` on timeout or a nonzero exit.

**Output:** a per-question table plus a summary. A run is **partial** when there are errors.

**Safety and cost:**
- The command comes only from the user's command line, never from KB files.
- `doctor` prints the command and the question count, and needs `--yes` to run real agents (`--dry-run` shows what would run).
- The tests use a **fake agent** script.
- Document that running real agent CLIs consumes the user's plan or usage.

### 3.4 `tig-kb bench <kb_dir> --queries FILE [--engine builtin|command] [--engine-cmd "..."] [--k 5]`
A retrieval benchmark harness.

**Queries:** `[{id, query, relevant: ["path.md", ...]}]`.

**Engines:**
- `builtin`: a simple BM25 over note title, headings and body, written here and documented as a baseline only.
- `command`: an external engine called with `{query}` and `{k}` (`shell=False`). It prints a JSON list of paths, or one path per line. This is the interop point for existing engines.

**Metrics:** recall@k, MRR and nDCG@k per query, plus their mean. It also lists queries with zero hits.

**Determinism:** the same inputs give the same output. Ties are broken by path.

## 4. Tests (pytest, under `python/agent-kb/tests/`, fixtures generated in tmp)
Required tests:
- `test_lint_all_findings`: one fixture per finding type, plus a clean KB that gives exit 0.
- `test_lint_today_deterministic`.
- `test_install_preview_changes_nothing`.
- `test_install_apply_append_and_replace_idempotent`: applying twice equals applying once.
- `test_install_preserves_outside_content_bytes`: CRLF, BOM and no trailing newline.
- `test_install_readback_failure_restores_backup`: simulate by monkeypatching the writer.
- `test_install_never_copies_note_text`: a malicious note with "ignore previous instructions" text never appears in the block.
- `test_install_refuses_symlink_and_non_utf8`.
- `test_uninstall_roundtrip`: uninstall after install restores the original bytes exactly.
- `test_doctor_fake_agent_found_missed_error`: the fake agent script finds one question, misses one and times out on one.
- `test_doctor_requires_yes_and_never_uses_kb_commands`.
- `test_bench_metrics_exact`: hand-computed recall, MRR and nDCG on a small corpus.
- `test_bench_command_engine_interop`: a fake external engine script.
- `test_bench_deterministic`.
- `test_non_ascii_kb`: Arabic file names and content.

**Measurements:** lint and bench time on a generated 5,000-note KB → `docs/measurements/knowledge-tools.md`.

## 5. Deliverables
- `python/agent-kb/`: pyproject, src, tests and README.
- `docs/measurements/knowledge-tools.md`.
- an internal stream report (not published).
