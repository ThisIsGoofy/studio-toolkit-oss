# Knowledge base: lint, retrieval benchmark and pointer-block install (tig-kb)

## What you are looking at
`kb_source.py` holds 35 short, original notes (plus a generated `START_HERE.md`) about making *Puddle Hop*, a
made-up, calm, kid-friendly game about a frog hopping across lily pads in a rainy garden, and 24 questions labelled
with the notes that answer them (q21-q24 are deliberate paraphrases that share few words with their notes). Two
problems are planted: a **stale note** (`art/old-palette.md`, reviewed 2026-05-02, review every 60 days) and a
**broken link** (`levels/rain-storm-level.md` → `thunder-level.md`).

The report (`out/index.html`) shows:
- a per-question chart of recall@5, reciprocal rank and nDCG@5 from `tig-kb bench --engine builtin` (BM25), with the means;
- the questions the baseline missed, with what it returned instead;
- the `tig-kb lint` findings (date fixed with `--today 2026-12-16`), each marked planted or not;
- `tig-kb install --preview`, `--apply` (twice) and `uninstall --apply` on a scratch `AGENTS.md`: sizes,
  SHA-256 at every step, the diff after install and hex dumps before and after.

## Command
From the repository root (Python 3.10+, no ffmpeg needed):

```
python demos/knowledge/retrieval-benchmark/run.py    # exit 0 = all checks pass
```

About 1-2 s. Open `demos/knowledge/retrieval-benchmark/out/index.html` (works offline).

## What the numbers prove
- Lint finds exactly the two planted problems (exit 3) and nothing else.
- recall@k, MRR and nDCG@k agree (within 1e-9) with the definitions recomputed by the demo from bench's own ranked
  lists; a control question whose words are a note's title ranks that note first.
- `--preview` writes nothing; install keeps the original bytes as a prefix; installing twice equals installing once;
  install + uninstall gives back the original file byte for byte.

## What they do not prove
- The metric values themselves describe a tiny hand-labelled set and a BM25 baseline (no stemming or synonyms):
  they are not a quality claim about any real engine or a larger knowledge base. The labels are the author's judgement.
- Lint checks labels, dates and links; it does not judge whether a note is true.
- `doctor` (which runs a real agent CLI and costs usage) is not part of this demo.
