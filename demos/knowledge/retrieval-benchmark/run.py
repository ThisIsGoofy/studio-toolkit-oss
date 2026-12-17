"""Demo: a small original knowledge base, linted, benchmarked (builtin BM25), and its pointer
block installed into and removed from a scratch AGENTS.md.

One command regenerates everything under out/:
    python demos/knowledge/retrieval-benchmark/run.py

Only the public CLI `python -m agent_kb` is used. No ffmpeg needed.
Exit 0 when every check passes, 1 otherwise.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import math
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
sys.path.insert(0, str(HERE))
import kb_source as K  # noqa: E402
from demos.common.env import Checks, fresh_dir, run_cli, write_json  # noqa: E402
from demos.common.html import checks_section, esc, json_details, runs_section, table, write_page  # noqa: E402
from demos.common.svg import Svg  # noqa: E402

KVAL = 5
TOL = 1e-9
AGENTS_BEFORE = (b"# Agent instructions\n\nBe kind in code reviews.\nRun the tests before you say a task is done.\n")


def own_metrics(retrieved: list[str], relevant: list[str], k: int) -> tuple[float, float, float]:
    """recall@k, reciprocal rank within k, nDCG@k with binary relevance (the README's definitions)."""
    top = retrieved[:k]
    rel = set(relevant)
    hits = [1 if p in rel else 0 for p in top]
    recall = sum(hits) / len(rel)
    rr = next((1 / (i + 1) for i, h in enumerate(hits) if h), 0.0)
    dcg = sum(h / math.log2(i + 2) for i, h in enumerate(hits))
    idcg = sum(1 / math.log2(i + 2) for i in range(min(len(rel), k)))
    return recall, rr, dcg / idcg


def chart(rows: list[dict], mean: dict) -> str:
    n = len(rows)
    left, top, bar_h, gap = 330, 40, 6, 8
    row_h = 3 * bar_h + gap
    sv = Svg(1000, top + n * row_h + 90, "Per-query retrieval metrics")
    pw = sv.w - left - 30
    colors = {"recall": "#2563eb", "rr": "#16a34a", "ndcg": "#d9480f"}
    for v in (0, 0.25, 0.5, 0.75, 1.0):
        x = left + v * pw
        sv.line(x, top - 6, x, top + n * row_h, "#eef1f6")
        sv.text(x, top - 10, f"{v:g}", 10, "#5b6475", "middle")
    for i, r in enumerate(rows):
        y = top + i * row_h
        label = f"{r['id']}  {r['query']}"
        sv.text(left - 8, y + 13, label[:48], 11, "#1d2330", "end")
        for j, key in enumerate(("recall", "rr", "ndcg")):
            sv.rect(left, y + j * bar_h, r[key] * pw, bar_h - 1, colors[key],
                    title=f"{r['id']} {key} = {r[key]:.3f}")
    y = top + n * row_h + 20
    sv.text(left - 8, y + 12, f"mean over {n} queries", 12, "#1d2330", "end", "600")
    for j, (key, mk, lab) in enumerate((("recall", "recall_at_k", f"recall@{KVAL}"), ("rr", "mrr", "MRR"),
                                        ("ndcg", "ndcg_at_k", f"nDCG@{KVAL}"))):
        sv.rect(left, y + j * 16, mean[mk] * pw, 13, colors[key])
        sv.text(left + mean[mk] * pw + 6, y + j * 16 + 11, f"{lab} {mean[mk]:.3f}", 11, colors[key], "start", "600")
    return sv.render()


def hexdump(b: bytes, limit: int = 4096) -> str:
    out = []
    for i in range(0, min(len(b), limit), 16):
        chunk = b[i:i + 16]
        hx = " ".join(f"{c:02x}" for c in chunk)
        txt = "".join(chr(c) if 32 <= c < 127 else "." for c in chunk)
        out.append(f"{i:06x}  {hx:<47}  {txt}")
    return "\n".join(out)


def main() -> int:
    t0 = time.perf_counter()
    out = fresh_dir(HERE / "out")
    K.write_kb(out / "kb")
    write_json(out / "queries.json", K.QUERIES)
    runs: list = []

    lint = run_cli("agent_kb", ["--json", "lint", "kb", "--today", K.TODAY], cwd=out)
    runs.append(("lint", lint))
    bench = run_cli("agent_kb", ["--json", "bench", "kb", "--queries", "queries.json", "--engine", "builtin",
                                 "--k", str(KVAL)], cwd=out)
    runs.append(("bench (builtin BM25)", bench))
    if not isinstance(lint.data, dict) or not isinstance(bench.data, dict) or bench.exit_code != 0:
        sys.stderr.write(lint.stderr + bench.stderr + bench.stdout)
        return 2
    write_json(out / "lint.json", lint.data)
    write_json(out / "bench.json", bench.data)

    # install / uninstall round trip on a scratch AGENTS.md
    scratch = out / "scratch"
    scratch.mkdir()
    target = scratch / "AGENTS.md"
    target.write_bytes(AGENTS_BEFORE)
    preview = run_cli("agent_kb", ["--json", "install", "scratch/AGENTS.md", "--kb", "kb", "--preview"], cwd=out)
    runs.append(("install --preview", preview))
    after_preview = target.read_bytes()
    inst = run_cli("agent_kb", ["--json", "install", "scratch/AGENTS.md", "--kb", "kb", "--apply"], cwd=out)
    runs.append(("install --apply", inst))
    after_install = target.read_bytes()
    again = run_cli("agent_kb", ["--json", "install", "scratch/AGENTS.md", "--kb", "kb", "--apply"], cwd=out)
    runs.append(("install --apply again", again))
    after_again = target.read_bytes()
    uninst = run_cli("agent_kb", ["--json", "uninstall", "scratch/AGENTS.md", "--marker", "kb", "--apply"], cwd=out)
    runs.append(("uninstall --apply", uninst))
    after_uninstall = target.read_bytes()
    sha = lambda b: hashlib.sha256(b).hexdigest()  # noqa: E731

    ck = Checks()
    findings = lint.data["result"]["findings"]
    errors = [(f["note"], f["code"]) for f in findings if f["severity"] == "error"]
    ck.equal("lint: exit code (error findings present)", lint.exit_code, 3)
    ck.equal("lint: planted stale note found", (K.STALE_NOTE, "STALE") in errors, True)
    ck.equal("lint: planted broken link found", (K.BROKEN_LINK_NOTE, "BROKEN_LINK") in errors, True)
    ck.equal("lint: no other error findings", len(errors), 2)
    ck.equal("lint: notes seen (35 + START_HERE)", lint.data["result"]["notes"], len(K.NOTES) + 1)
    br = bench.data["result"]
    ck.equal("bench: queries scored", br["scored_queries"], len(K.QUERIES))
    sums = [0.0, 0.0, 0.0]
    for q in br["queries"]:
        mine = own_metrics(q["retrieved"], q["relevant"], KVAL)
        for i in range(3):
            sums[i] += mine[i]
        if not all(abs(a - b) <= TOL for a, b in zip(mine, (q["recall"], q["rr"], q["ndcg"]))):
            ck.equal(f"bench {q['id']}: metrics match the definitions", (q["recall"], q["rr"], q["ndcg"]), mine)
    n = len(br["queries"])
    ck.near("mean recall@k recomputed from the ranked lists", br["mean"]["recall_at_k"], sums[0] / n, TOL)
    ck.near("MRR recomputed from the ranked lists", br["mean"]["mrr"], sums[1] / n, TOL)
    ck.near("mean nDCG@k recomputed from the ranked lists", br["mean"]["ndcg_at_k"], sums[2] / n, TOL)
    ctrl = next(q for q in br["queries"] if q["id"] == K.CONTROL_QUERY)
    ck.equal(f"control query {K.CONTROL_QUERY}: right note ranked first", ctrl["retrieved"][:1], ctrl["relevant"][:1])
    ck.equal("install --preview wrote nothing", sha(after_preview), sha(AGENTS_BEFORE))
    ck.equal("install --apply: exit code", inst.exit_code, 0)
    ck.equal("install: original bytes kept as the file's prefix", after_install.startswith(AGENTS_BEFORE), True)
    ck.equal("install: block start marker present", b"<!-- tig-kb:kb:start -->" in after_install, True)
    ck.equal("install twice = install once (bytes)", sha(after_again), sha(after_install))
    ck.equal("uninstall: exit code", uninst.exit_code, 0)
    ck.equal("install + uninstall gives back the original bytes (sha256)", sha(after_uninstall), sha(AGENTS_BEFORE))

    qrows = [{"id": q["id"], "query": q["query"], "recall": q["recall"], "rr": q["rr"], "ndcg": q["ndcg"]}
             for q in br["queries"]]
    svg = chart(qrows, br["mean"])
    (out / "metrics-chart.svg").write_text(svg, encoding="utf-8")
    finding_rows = [[f["note"], f["code"], f["severity"], f.get("message", ""),
                     "planted" if (f["note"], f["code"]) in {(K.STALE_NOTE, "STALE"),
                                                             (K.BROKEN_LINK_NOTE, "BROKEN_LINK")} else "NOT planted"]
                    for f in findings]
    miss_rows = [[q["id"], q["query"], ", ".join(q["relevant"]), ", ".join(q["retrieved"][:3]) or "-",
                  f"{q['recall']:.2f}", f"{q['rr']:.2f}"] for q in br["queries"] if q["recall"] < 1 or q["rr"] < 1]
    diff = "".join(difflib.unified_diff(AGENTS_BEFORE.decode().splitlines(True),
                                        after_install.decode().splitlines(True), "AGENTS.md (before)",
                                        "AGENTS.md (after install)"))
    byte_rows = [["before", len(AGENTS_BEFORE), sha(AGENTS_BEFORE)],
                 ["after install --preview", len(after_preview), sha(after_preview)],
                 ["after install --apply", len(after_install), sha(after_install)],
                 ["after a second install --apply", len(after_again), sha(after_again)],
                 ["after uninstall --apply", len(after_uninstall), sha(after_uninstall)]]
    note_rows = [[p, t, s, e, r] for p, t, s, e, r, _tags, _b in K.NOTES]
    m = br["mean"]
    elapsed = time.perf_counter() - t0
    body = f"""
<div class="card"><b>What you are looking at.</b> A knowledge base of {len(K.NOTES)} short notes (plus a start page)
about making <i>Puddle Hop</i>, a made-up, calm game about a frog in a rainy garden. Two problems were planted: a
stale note and a broken link. {len(K.QUERIES)} questions are labelled with the notes that answer them.
<code>tig-kb</code> linted the notes, benchmarked its builtin BM25 baseline on the questions, and added then removed
its pointer block in a scratch <code>AGENTS.md</code>.
Result: recall@{KVAL} <b>{m['recall_at_k']:.3f}</b>, MRR <b>{m['mrr']:.3f}</b>, nDCG@{KVAL} <b>{m['ndcg_at_k']:.3f}</b>.</div>
{checks_section(ck)}
<h2>Retrieval metrics per question (builtin BM25, k = {KVAL})</h2>
<p><span style="color:#2563eb">■ recall@{KVAL}</span> &nbsp; <span style="color:#16a34a">■ reciprocal rank</span>
&nbsp; <span style="color:#d9480f">■ nDCG@{KVAL}</span></p>{svg}
<h3>Questions the baseline did not answer perfectly</h3>
{table(["id", "question", "relevant notes", "top 3 retrieved", "recall", "RR"], miss_rows, num_cols={4, 5})}
<p class="muted">Questions q21-q24 are paraphrases that share few words with their notes ("mystery loot" vs
"random prize boxes"). BM25 has no synonyms or stemming, so misses there are expected: this is a baseline,
to compare a real engine against with <code>--engine command</code>.</p>
<h2>Lint findings (today fixed at {K.TODAY})</h2>
{table(["note", "code", "severity", "message", "planted?"], finding_rows)}
<h2>Pointer block: install and uninstall on a scratch AGENTS.md</h2>
{table(["state", "bytes", "sha256"], byte_rows, num_cols={1})}
<h3>Diff after install</h3><pre>{esc(diff)}</pre>
<h3>Bytes before</h3><pre>{esc(hexdump(AGENTS_BEFORE))}</pre>
<h3>Bytes after uninstall</h3><pre>{esc(hexdump(after_uninstall))}</pre>
<h2>What this proves, and what it does not</h2>
<ul><li>Lint found exactly the two planted problems and nothing else; the benchmark's means agree with the
metric definitions recomputed from its own ranked lists; install is idempotent and install + uninstall restores
the file byte for byte.</li>
<li>It does not prove the notes are true (lint checks labels, dates and links only), and the metrics describe this
tiny, hand-labelled set and the BM25 baseline, not any real engine or a larger knowledge base. The labels are
the demo author's judgement.</li></ul>
<h2>The notes</h2>{table(["path", "title", "status", "evidence", "reviewed"], note_rows)}
<h2>Commands that ran</h2>{runs_section(runs, out)}
<p class="muted">Whole demo: {elapsed:.1f} s.</p>
{json_details('lint JSON', lint.data)}
{json_details('bench JSON', bench.data)}
"""
    write_page(out / "index.html", "Knowledge base: lint, retrieval benchmark, install",
               "Demo: tig-kb on 35 original notes about a fictional kid-friendly game.", body)
    write_json(out / "checks.json", {"ok": ck.ok, "checks": ck.rows, "seconds": elapsed})
    print(f"retrieval-benchmark: {'PASS' if ck.ok else 'FAIL'} in {elapsed:.1f} s")
    print(ck.report())
    print(f"report: {(out / 'index.html').relative_to(HERE.parents[2]).as_posix()}")
    return 0 if ck.ok else 1


if __name__ == "__main__":
    sys.exit(main())
