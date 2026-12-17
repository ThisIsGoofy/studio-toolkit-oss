"""`tig-kb bench`: retrieval benchmark harness (spec section 3.4).

The builtin engine is a plain Okapi BM25 baseline, not a search product:

    idf(t)   = ln(1 + (N - df + 0.5) / (df + 0.5))
    score    = sum over unique query terms t of idf(t) * tf * (k1 + 1) / (tf + k1 * (1 - b + b * len / avglen))
    k1 = 1.2, b = 0.75

Each note is one bag of words: title and headings twice (a light boost) plus the body once. Tokens
are Unicode word runs (`\\w+`) after case folding and NFKC, so Arabic and other scripts work.
Front matter is not indexed except `title` and `tags`.

Metrics, with binary relevance and cut-off k:

    recall@k = |relevant in top k| / |relevant|
    RR       = 1 / rank of the first relevant result within the top k, 0 if none (mean = MRR)
    nDCG@k   = DCG@k / IDCG@k, DCG@k = sum_i rel_i / log2(i + 1), IDCG uses min(|relevant|, k) ones
"""
from __future__ import annotations

import json
import math
import os
import re
import unicodedata
from typing import Any

from . import markdown, runner
from ._contracts import input_error
from .kb import Kb, nfc, safe_relpath

K1 = 1.2
B = 0.75
TOKEN_RE = re.compile(r"\w+")
MAX_QUERIES_BYTES = 8 * 1024 * 1024


def tokenize(text: str) -> list[str]:
    return TOKEN_RE.findall(unicodedata.normalize("NFKC", text).casefold())


def note_fields(rel: str, text: str, fm_data: dict[str, Any], body: str) -> list[str]:
    title = fm_data.get("title") if isinstance(fm_data.get("title"), str) else None
    headings = markdown.headings(body)  # linear scanner; skips code blocks and HTML comments
    if title is None:
        title = headings[0] if headings else os.path.splitext(os.path.basename(rel))[0]
    tags = fm_data.get("tags")
    tag_text = " ".join(tags) if isinstance(tags, list) else (tags if isinstance(tags, str) else "")
    boosted = tokenize(title) + tokenize(" ".join(headings)) + tokenize(tag_text)
    return boosted + boosted + tokenize(body)


class Bm25:
    def __init__(self, kb: Kb) -> None:
        self.docs: list[str] = []
        self.tf: list[dict[str, int]] = []
        self.lens: list[int] = []
        df: dict[str, int] = {}
        for rel in sorted(kb.notes):
            note = kb.notes[rel]
            if note.text is None or note.fm is None:
                continue
            toks = note_fields(rel, note.text, note.fm.data if note.fm.terminated else {}, note.fm.body)
            counts: dict[str, int] = {}
            for t in toks:
                counts[t] = counts.get(t, 0) + 1
            self.docs.append(rel)
            self.tf.append(counts)
            self.lens.append(len(toks))
            for t in counts:
                df[t] = df.get(t, 0) + 1
        self.n = len(self.docs)
        self.avglen = (sum(self.lens) / self.n) if self.n else 0.0
        self.idf = {t: math.log(1.0 + (self.n - d + 0.5) / (d + 0.5)) for t, d in df.items()}
        self.postings: dict[str, list[int]] = {}
        for i, counts in enumerate(self.tf):
            for t in counts:
                self.postings.setdefault(t, []).append(i)

    def search(self, query: str, k: int) -> list[tuple[str, float]]:
        terms = sorted(set(tokenize(query)))
        scores: dict[int, float] = {}
        for t in terms:
            idf = self.idf.get(t)
            if idf is None:
                continue
            for i in self.postings[t]:
                tf = self.tf[i][t]
                norm = 1.0 - B + B * (self.lens[i] / self.avglen if self.avglen else 0.0)
                scores[i] = scores.get(i, 0.0) + idf * tf * (K1 + 1.0) / (tf + K1 * norm)
        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], self.docs[kv[0]]))
        return [(self.docs[i], s) for i, s in ranked[:k] if s > 0.0]


def load_queries(path: str) -> list[dict[str, Any]]:
    if not os.path.exists(path):
        raise input_error("INPUT_NOT_FOUND", f"queries file not found: {path}")
    if not os.path.isfile(path):
        raise input_error("INPUT_NOT_A_FILE", f"queries file is not a regular file: {path}")
    if os.path.getsize(path) > MAX_QUERIES_BYTES:
        raise input_error("INPUT_UNSUPPORTED", f"queries file is larger than {MAX_QUERIES_BYTES} bytes")
    try:
        with open(path, "rb") as fh:
            obj = json.loads(fh.read().decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, ValueError, RecursionError) as exc:
        raise input_error("INPUT_UNSUPPORTED", f"queries file is not valid UTF-8 JSON: {type(exc).__name__}")
    if not isinstance(obj, list):
        raise input_error("INPUT_UNSUPPORTED", "queries file must be a JSON list")
    out, ids = [], set()
    for i, q in enumerate(obj):
        if not isinstance(q, dict) or set(q) - {"id", "query", "relevant"}:
            raise input_error("INPUT_UNSUPPORTED", f"query {i}: must be an object with id, query, relevant")
        qid, text, rel = q.get("id"), q.get("query"), q.get("relevant")
        if not isinstance(qid, (str, int)) or isinstance(qid, bool) or str(qid) in ids:
            raise input_error("INPUT_UNSUPPORTED", f"query {i}: 'id' must be a unique string or integer")
        if not isinstance(text, str) or not text.strip():
            raise input_error("INPUT_UNSUPPORTED", f"query {i}: 'query' must be a non-empty string")
        if not isinstance(rel, list) or not rel or not all(isinstance(r, str) for r in rel):
            raise input_error("INPUT_UNSUPPORTED", f"query {i}: 'relevant' must be a non-empty list of paths")
        norm = []
        for r in rel:
            n = safe_relpath(r)
            if n is None:
                raise input_error("INPUT_UNSUPPORTED", f"query {i}: relevant path is not a relative path: {r!r}")
            if n not in norm:
                norm.append(n)
        ids.add(str(qid))
        out.append({"id": qid, "query": text, "relevant": norm})
    return out


def metrics(retrieved: list[str], relevant: list[str], k: int) -> dict[str, float]:
    top = retrieved[:k]
    rel = set(relevant)
    hits = [1 if d in rel else 0 for d in top]
    recall = sum(hits) / len(rel)
    rr = 0.0
    for i, h in enumerate(hits, start=1):
        if h:
            rr = 1.0 / i
            break
    dcg = sum(h / math.log2(i + 1) for i, h in enumerate(hits, start=1))
    idcg = sum(1.0 / math.log2(i + 1) for i in range(1, min(len(rel), k) + 1))
    return {"recall": recall, "rr": rr, "ndcg": dcg / idcg if idcg else 0.0}


def parse_engine_output(stdout: str, kb_dir: str) -> list[str]:
    s = stdout.strip()
    items: list[Any]
    if s.startswith("["):
        try:
            items = json.loads(s)
        except ValueError:
            items = s.splitlines()
        else:
            if not isinstance(items, list):
                items = []
    else:
        items = s.splitlines()
    kb_abs = os.path.normcase(os.path.abspath(kb_dir)).replace("\\", "/").rstrip("/") + "/"
    out: list[str] = []
    for it in items:
        if not isinstance(it, str):
            continue
        p = it.strip().replace("\\", "/")
        if not p:
            continue
        if os.path.isabs(p) or re.match(r"^[A-Za-z]:/", p):
            cand = os.path.normcase(os.path.abspath(p)).replace("\\", "/")
            if cand.startswith(kb_abs):
                p = os.path.abspath(p).replace("\\", "/")[len(kb_abs):]
        n = safe_relpath(p)
        p = n if n is not None else nfc(p)
        if p not in out:
            out.append(p)
    return out


def _resolve_paths(kb: Kb, paths: list[str], mismatches: set[str]) -> list[str]:
    """Map paths to the KB's own spelling with kb.resolve (exact, or a unique case-insensitive match),
    so relevant and retrieved paths compare the same way lint resolves links."""
    out: list[str] = []
    for p in paths:
        hit, exact = kb.resolve(p)
        if hit is not None and not exact:
            mismatches.add(p)
            p = hit
        if p not in out:
            out.append(p)
    return out


def run_bench(kb: Kb, queries: list[dict[str, Any]], *, engine: str, engine_cmd: str | None, k: int,
              timeout: float, allow_batch_shim: bool = False) -> dict[str, Any]:
    if k < 1 or k > 10_000:
        raise input_error("ARGUMENT_INVALID", "--k must be between 1 and 10000")
    index = None
    template = None
    if engine == "builtin":
        index = Bm25(kb)
    elif engine == "command":
        if not engine_cmd:
            raise input_error("ARGUMENT_INVALID", "--engine command needs --engine-cmd")
        template = runner.split_template(engine_cmd)
        # Check every query's argv before running any (batch files on Windows).
        for q in queries:
            runner.check_batch(runner.fill(template, {"query": q["query"], "k": str(k)}),
                               allow_batch_shim=allow_batch_shim, what="--engine-cmd")
    else:
        raise input_error("ARGUMENT_INVALID", f"unknown engine: {engine}")
    rows: list[dict[str, Any]] = []
    missing_relevant: set[str] = set()
    relevant_case: set[str] = set()
    retrieved_case: set[str] = set()
    for q in queries:
        relevant = _resolve_paths(kb, q["relevant"], relevant_case)
        row: dict[str, Any] = {"id": q["id"], "query": q["query"], "relevant": relevant}
        for r in relevant:
            if kb.resolve(r)[0] is None:
                missing_relevant.add(r)
        if index is not None:
            hits = index.search(q["query"], k)
            retrieved = [h[0] for h in hits]
            row["scores"] = [h[1] for h in hits]
        else:
            argv = runner.fill(template, {"query": q["query"], "k": str(k)})
            res = runner.run(argv, cwd=None, timeout=timeout)
            row["argv"] = argv
            if res.start_error or res.timed_out or res.exit_code != 0:
                row["error"] = (f"could not start: {res.start_error}" if res.start_error else
                                f"timed out after {timeout} s" if res.timed_out else f"exit code {res.exit_code}")
                row.update(retrieved=[], recall=None, rr=None, ndcg=None)
                rows.append(row)
                continue
            retrieved = _resolve_paths(kb, parse_engine_output(res.stdout, kb.root), retrieved_case)[:k]
        row["retrieved"] = retrieved
        row.update(metrics(retrieved, relevant, k))
        rows.append(row)
    scored = [r for r in rows if "error" not in r]
    n = len(scored)
    mean = {m: (sum(r[m] for r in scored) / n if n else None) for m in ("recall", "rr", "ndcg")}
    return {
        "engine": engine,
        "k": k,
        "notes_indexed": index.n if index is not None else None,
        "queries": rows,
        "mean": {"recall_at_k": mean["recall"], "mrr": mean["rr"], "ndcg_at_k": mean["ndcg"]},
        "scored_queries": n,
        "errors": [r["id"] for r in rows if "error" in r],
        "zero_results": [r["id"] for r in rows if "error" not in r and not r["retrieved"]],
        "zero_relevant_hits": [r["id"] for r in rows if "error" not in r and r["recall"] == 0],
        "relevant_not_in_kb": sorted(missing_relevant),
        "relevant_case_mismatch": sorted(relevant_case),
        "retrieved_case_mismatch": sorted(retrieved_case),
    }
