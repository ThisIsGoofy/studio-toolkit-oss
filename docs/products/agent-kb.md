# Knowledge Tools (`tig-kb`): keep a Markdown knowledge base findable and honest

**Status:** Verified offline. Implemented; offline-tested on Windows 11. Standard library only. Claude-only reviews
done; Codex cross-provider review PENDING. Package README:
[`python/agent-kb/README.md`](../../python/agent-kb/README.md).

## Problem solved

A team of agent sessions shares a folder of notes. Fresh sessions do not find the right note,
notes go stale, links break, and "verified" is written on things nobody tested. `tig-kb` checks
the notes' labels, dates and links, adds a small pointer block to `CLAUDE.md` / `AGENTS.md` so a
new session knows where to look, and measures whether retrieval actually finds the right note.
It is a thin layer next to search engines, not a search engine.

## Features (what exists)

- `lint`: front matter (a small hand-parsed subset, never YAML-evaluated), status and evidence
  labels, staleness, superseded notes, broken and case-mismatched links, entry note, orphans.
- `install` / `uninstall`: a fenced block in an instruction file, built from a fixed template plus
  two `kb.json` values; preview by default, `--apply` with backup, lock, atomic write and
  byte-for-byte read-back; install + uninstall restores the original bytes; `--clean-backups`.
- `doctor`: runs **your** agent command once per question in an empty temporary folder and scores
  whether it cited the expected note (`SOURCE:` lines). Needs `--yes`; `--dry-run` runs nothing.
- `bench`: recall@k, MRR, nDCG@k for the builtin BM25 baseline or your own engine command.

## Quick start (run 2026-12-16 on commit `eb4cd94`, Windows 11, Python 3.12.16)

A two-note knowledge base in `kb/` (`START_HERE.md` linking to `topics/camera.md`, which is dated
2026-06-01 and links to a missing `old.md`):

```text
$ python tig.py kb lint kb --today 2026-12-16                           # exit 3
topics/camera.md: BROKEN_LINK: link target does not exist (line 8)
topics/camera.md: STALE: last reviewed 198 days ago; the limit is 90 (default stale_after_days)
2 notes, 2 findings (today 2026-12-16)
$ python tig.py kb bench kb --queries queries.json --k 5
id                recall      RR    nDCG
q1                1.0000  1.0000  1.0000
mean              1.0000  1.0000  1.0000  (k=5)
$ cd proj && python ../tig.py kb install CLAUDE.md --kb ../kb --root ..  # preview: prints a diff, writes nothing
$ python ../tig.py kb install CLAUDE.md --kb ../kb --root .. --apply
appended: CLAUDE.md (backup: CLAUDE.md.tig-kb-backup-20261216T203225.064829Z)
$ python ../tig.py kb uninstall CLAUDE.md --apply --clean-backups
removed: CLAUDE.md (backup: CLAUDE.md.tig-kb-backup-20261216T203225.391541Z) (2 backup(s) removed)
```

`queries.json` was `[{"id":"q1","query":"camera restore cutscene","relevant":["topics/camera.md"]}]`.
After the uninstall, `CLAUDE.md` held exactly its original line and no backups were left.

## Architecture

`agent_kb`: `frontmatter.py` (subset parser), `markdown.py` (linear-time link scanner, no regular
expressions), `kb.py` (walk without following links, path resolution), `lint.py`, `install.py`,
`runner.py` (process launching: `shell=False`, Windows Job Object / POSIX process group, batch
shims refused), `doctor.py`, `bench.py`, `cli.py`.

## Compatibility

Python >= 3.12, standard library only; tested on 3.12.16, Windows 11. The POSIX process-group path
is untested (no macOS/Linux run). See [`docs/release/COMPATIBILITY.md`](../release/COMPATIBILITY.md).

## Security boundaries

- No network access of its own. `doctor` and `bench --engine-cmd` run the command **you** give; that
  command may use the network and your paid agent usage (doctor requires `--yes`).
- Nothing from the knowledge base is ever executed (`kb.json` `search_command` is never run) and no
  note text is copied into an instruction file; `kb.json` values with control, bidi or zero-width
  characters are refused.
- Placeholders are filled inside arguments, so a question cannot add arguments; Windows `.cmd`/`.bat`
  programs are refused unless `--allow-batch-shim`, and names ending in `.`/space or holding `::$DATA`
  are always refused.
- Install refuses symlink/junction targets and targets outside `--root`.

## Known limitations

- It does not judge whether a note is true; `doctor` scores citations by text, not by whether the
  agent really read the note.
- BM25 baseline only: no stemming; Arabic diacritics split words.
- The install lock is local and advisory.
- No JSON Schema file for `tig.kb-result/v0`.
- All limits: [`docs/release/KNOWN_LIMITATIONS.md`](../release/KNOWN_LIMITATIONS.md).

## Test evidence

- `python/agent-kb`: 177 passed, 1 skipped (creating file symlinks needs Developer Mode or admin on Windows) (pytest, 2026-12-16, commit `eb4cd94`).
- Measurements (VERIFIED, 2026-12-16): 5,001 notes, lint 0.68 s, bench 200 queries 2.50 s
  ([`docs/measurements/knowledge-tools.md`](../measurements/knowledge-tools.md)).
- Reviews: Claude-only interim review (14 defects, including a quadratic regex blow-up), Claude
  security review A (batch-name bypass, unsafe Unicode in install text), all fixed with regression
  tests. Codex cross-provider review PENDING (backlog item 8).

## Contributing

See [`CONTRIBUTING.md`](../../CONTRIBUTING.md). Licence: MIT (see `LICENSE` at the repository root) and `THIRD_PARTY_NOTICES.md`.
