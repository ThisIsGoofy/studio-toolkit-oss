"""Measure `tig-evidence verify` on a record with N small artifacts and one large artifact.

Usage (from python/evidence):  python tests/perf/measure_verify.py [--small 1000] [--big-mb 200]
Everything is generated in a new temporary directory and deleted afterwards. Prints a JSON report.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.normpath(os.path.join(HERE, "..", "..", "src"))
CHILD = os.path.join(HERE, "_child.py")


def _child(args: list[str], tracemalloc: bool = False) -> dict:
    cmd = [sys.executable, CHILD] + (["--tracemalloc"] if tracemalloc else []) + args
    t0 = time.perf_counter()
    cp = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=3600)
    total = time.perf_counter() - t0
    line = [ln for ln in cp.stderr.splitlines() if ln.startswith("MEASURE ")]
    if not line:
        raise RuntimeError(f"child failed: {cp.returncode}\n{cp.stderr[-2000:]}")
    info = json.loads(line[-1][len("MEASURE "):])
    info["process_wall_s"] = total
    try:
        out = json.loads(cp.stdout)
        info["status"] = out.get("status")
        info["result"] = {k: out.get("result", {}).get(k) for k in
                          ("identity_verified", "claim_verified", "artifacts_checked", "bytes_hashed")}
    except ValueError:
        pass
    return info


def generate(base: str, small: int, big_mb: int) -> tuple[str, list[str]]:
    root = os.path.join(base, "root")
    os.makedirs(root)
    rels = []
    for i in range(small):
        rel = f"small/{i // 100:02d}/f{i:05d}.bin"
        p = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as fh:
            fh.write(os.urandom(1024))
        rels.append(rel)
    block = os.urandom(1024 * 1024)
    big = os.path.join(root, "big.bin")
    with open(big, "wb") as fh:
        for i in range(big_mb):
            fh.write(block[i % 7:] + block[:i % 7])
    rels.append("big.bin")
    return root, rels


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--small", type=int, default=1000)
    ap.add_argument("--big-mb", type=int, default=200)
    ap.add_argument("--repeat", type=int, default=3)
    ns = ap.parse_args()
    base = tempfile.mkdtemp(prefix="tig-evidence-perf-")
    try:
        t0 = time.perf_counter()
        root, rels = generate(base, ns.small, ns.big_mb)
        gen_s = time.perf_counter() - t0
        rec = os.path.join(base, "rec.json")
        # The record is built through the library (a 1,001-path `new` command line would exceed
        # the Windows command-line limit); its time is reported, not its memory.
        sys.path.insert(0, SRC)
        from evidence_core import build_record, hash_artifacts
        t0 = time.perf_counter()
        arts = hash_artifacts(root, rels)
        record = build_record(statement="perf", kind="observation", artifacts=arts)
        with open(rec, "w", encoding="utf-8") as fh:
            json.dump(record, fh)
        new_info = {"library_hash_and_build_s": time.perf_counter() - t0}
        baseline = _child(["--version"])
        runs = [_child(["verify", "--json", rec, "--root", root]) for _ in range(ns.repeat)]
        tm = _child(["verify", "--json", rec, "--root", root], tracemalloc=True)
        report = {
            "platform": f"{platform.system()} {platform.release()} {platform.machine()}",
            "python": platform.python_version(),
            "small_artifacts": ns.small, "big_artifact_mb": ns.big_mb, "generate_s": gen_s,
            "record_bytes": os.path.getsize(rec),
            "new": new_info, "baseline_interpreter": baseline, "verify_runs": runs,
            "verify_tracemalloc": tm,
            "peak_rss_method": "GetProcessMemoryInfo.PeakWorkingSetSize" if sys.platform == "win32" else "ru_maxrss",
        }
        print(json.dumps(report, indent=2))
        return 0
    finally:
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
