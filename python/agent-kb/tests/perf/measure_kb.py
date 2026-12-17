"""Generate a 5,000-note knowledge base and time `tig-kb lint` and `tig-kb bench` end to end.

Run from python/agent-kb:  <python> tests/perf/measure_kb.py [--notes 5000] [--queries 200] [--runs 3]
Writes tests/_generated/perf/measure_kb.json and prints a Markdown table.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import random
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PKG = HERE.parents[1]
OUT = PKG / "tests" / "_generated" / "perf"
WORDS = ("dragon fire breath save rejoin shop pet egg hatch trade quest boss arena camera mobile button "
         "lobby portal coin gem upgrade rebirth zone map tween sound effect particle script server client "
         "remote datastore leaderboard badge pass reward daily streak tutorial onboarding retention").split()


def generate(root: Path, n: int, n_queries: int, seed: int = 1216) -> tuple[Path, Path]:
    if root.exists():
        shutil.rmtree(root)
    kb = root / "kb"
    rnd = random.Random(seed)
    (kb / "notes").mkdir(parents=True)
    names = [f"notes/d{i // 100:02d}/n{i:05d}.md" for i in range(n)]
    for i, rel in enumerate(names):
        words = " ".join(rnd.choice(WORDS) for _ in range(rnd.randint(80, 220)))
        children = [names[c] for c in (2 * i + 1, 2 * i + 2) if c < n]
        links = " ".join(f"[c]({os.path.relpath(c, os.path.dirname(rel)).replace(os.sep, '/')})" for c in children)
        if i % 97 == 0:
            links += " [gone](missing.md)"
        reviewed = "2026-01-01" if i % 50 == 0 else "2026-11-01"
        status = rnd.choice(["experimental", "verified", "production"])
        text = (f"---\ntitle: Note {i} {rnd.choice(WORDS)}\nstatus: {status}\nevidence: PLAYED\n"
                f"reviewed: {reviewed}\ntags: [{rnd.choice(WORDS)}, {rnd.choice(WORDS)}]\n---\n"
                f"# Note {i}\n\n{words}\n\n## Links\n{links}\n")
        p = kb / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    (kb / "START_HERE.md").write_text(f"---\ntitle: Start\nstatus: verified\nreviewed: 2026-12-01\n---\n"
                                      f"[root]({names[0]})\n", encoding="utf-8")
    (kb / "kb.json").write_text(json.dumps({"name": "perf", "entry": "START_HERE.md", "stale_after_days": 90}))
    queries = []
    for j in range(n_queries):
        target = rnd.randrange(n)
        queries.append({"id": j, "query": f"note {target} " + " ".join(rnd.choice(WORDS) for _ in range(3)),
                        "relevant": [names[target]]})
    qf = root / "queries.json"
    qf.write_text(json.dumps(queries))
    return kb, qf


def timed(cmd: list[str], env: dict) -> tuple[float, int, dict]:
    t0 = time.perf_counter()
    p = subprocess.run(cmd, capture_output=True, env=env, cwd=str(PKG))
    dt = time.perf_counter() - t0
    try:
        obj = json.loads(p.stdout.decode("utf-8"))
    except ValueError:
        obj = {"stderr": p.stderr.decode("utf-8", "replace")[-2000:]}
    return dt, p.returncode, obj


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--notes", type=int, default=5000)
    ap.add_argument("--queries", type=int, default=200)
    ap.add_argument("--runs", type=int, default=3)
    a = ap.parse_args()
    t0 = time.perf_counter()
    kb, qf = generate(OUT / "kb5000", a.notes, a.queries)
    gen_s = time.perf_counter() - t0
    size = sum(p.stat().st_size for p in kb.rglob("*.md"))
    env = dict(os.environ, PYTHONPATH=str(PKG / "src"))
    base = [sys.executable, "-m", "agent_kb"]
    rows = {}
    for name, cmd in (("lint", base + ["lint", str(kb), "--today", "2026-12-16", "--json"]),
                      ("bench (builtin BM25, k=5)", base + ["bench", str(kb), "--queries", str(qf), "--k", "5",
                                                            "--json"])):
        times, last = [], None
        for _ in range(a.runs):
            dt, code, obj = timed(cmd, env)
            times.append(dt)
            last = (code, obj)
        rows[name] = {"runs_s": times, "median_s": statistics.median(times), "exit": last[0],
                      "status": last[1].get("status"),
                      "summary": (last[1].get("result", {}).get("counts") if name == "lint"
                                  else last[1].get("result", {}).get("mean"))}
    report = {"date": time.strftime("%Y-%m-%d"), "platform": platform.platform(), "python": platform.python_version(),
              "cpu_count": os.cpu_count(), "notes": a.notes + 1, "queries": a.queries, "kb_bytes": size,
              "generate_s": gen_s, "results": rows}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "measure_kb.json").write_text(json.dumps(report, indent=2))
    print(f"| command | runs (s) | median (s) | exit | status |\n|---|---|---|---|---|")
    for name, r in rows.items():
        print(f"| {name} | {', '.join(f'{t:.2f}' for t in r['runs_s'])} | {r['median_s']:.2f} | {r['exit']} | {r['status']} |")
    print(json.dumps({k: v["summary"] for k, v in rows.items()}, indent=1))
    print(f"notes {a.notes + 1}, {size} bytes of Markdown, generated in {gen_s:.1f} s; {platform.platform()}, "
          f"Python {platform.python_version()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
