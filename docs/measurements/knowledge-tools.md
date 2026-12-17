# Measurements: knowledge tools (Stream H)

**Date:** 2026-12-16. **Label:** VERIFIED (we ran it), one machine, 3 runs each, median reported.
No time target exists in v0 (spec section 4 asks for the measurement only).

## Platform

| Item | Value |
|---|---|
| OS | Windows 11 (`Windows-11-10.0.26300-SP0`), AMD64, 24 logical CPUs |
| Python | 3.12.16 (project venv `<venv python>`) |
| pytest | 9.2.0 |
| Package | `python/agent-kb` (tig-kb 0.0.0), standard library only |

## Command

From `python/agent-kb`:

```
<venv python> tests/perf/measure_kb.py --notes 5000 --queries 200 --runs 3
```

The script generates the KB under `tests/_generated/perf/` (ignored, never committed), runs each command
as a fresh process (`python -m agent_kb ... --json`, so interpreter start-up is included) and writes
`tests/_generated/perf/measure_kb.json`. Wall time is `time.perf_counter()` around `subprocess.run`.

**Corpus:** 5,000 notes in 50 folders plus `START_HERE.md` (5,001 notes, 5,849,406 bytes of Markdown).
Each note has full front matter, 80-220 random words from a 47-word vocabulary, and links to two
children (a binary tree from the entry note, so every note is reachable). Ground truth from the
generator: a broken link on every 97th note (52) and an old review date on every 50th (100).
**Queries:** 200, each naming one target note's number plus 3 random vocabulary words.

## Results

| Command | Runs (s) | Median (s) | Exit | Output |
|---|---|---|---|---|
| `lint --today 2026-12-16` | 0.74, 0.72, 0.71 | **0.72** | 3 (partial) | `BROKEN_LINK` 52, `STALE` 100: matches the ground truth |
| `bench` (builtin BM25, k=5, 200 queries) | 2.53, 2.54, 2.71 | **2.54** | 0 | recall@5 = MRR = nDCG@5 = 1.0 |

The bench metric values say nothing about retrieval quality: every query contains its target's unique
number, which appears in that note's title. They show only that the pipeline runs and scores at this
size. The timing is the result.

## After the review fixes (same day, same machine, same command)

The review replaced the link and heading regular expressions with a linear scanner
(`agent_kb/markdown.py`). Re-run of the same command:

| Command | Runs (s) | Median (s) | Exit | Output |
|---|---|---|---|---|
| `lint --today 2026-12-16` | 0.67, 0.68, 0.69 | **0.68** | 3 (partial) | `BROKEN_LINK` 52, `STALE` 100 |
| `bench` (builtin BM25, k=5, 200 queries) | 2.50, 2.45, 2.58 | **2.50** | 0 | unchanged |

Hostile single lines of about 1 MB (heading padding, `[a](bbbb` repeated without `)`, backtick runs,
`[` runs, nested `(`, unclosed `<!--`) each finish in under 2 s in-process
(`tests/test_review_fixes.py::test_fix02_*`, `test_fix03_*`). Before the fix the reviewer measured
3.0 s for a 1.6 KB heading line (exponential) and quadratic growth for unclosed links.

## Regression found by this measurement

The first run gave lint 5.4 s. Profiling (`cProfile`) showed 4.4 s inside `BufferedReader.read`:
each note was read with `read(max_note_bytes + 1)`, and Python allocates the whole requested buffer
(4 MiB) before reading, for every note. Reading `min(size, cap) + 1` bytes fixed it (5.4 s → 0.72 s).
`tests/test_perf.py::test_lint_and_bench_5000_notes` (marked `slow`) now asserts lint < 4 s and
bench < 15 s in-process on 5,000 notes, plus the exact finding counts.

## Not measured

- Peak memory (no RSS harness for this package; the KB is held in memory, about the size of the notes'
  text plus the BM25 postings).
- Other machines, macOS and Linux.
- `doctor` cost: it is dominated by the agent command, which the tests replace with a fake script.
