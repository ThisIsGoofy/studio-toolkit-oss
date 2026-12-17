"""A fake external retrieval engine for bench tests: `fake_engine.py RANKINGS_JSON QUERY K [MODE]`.

RANKINGS_JSON maps a query string to the ranked list of paths to return. MODE:
  json    print a JSON list (default)
  lines   print one path per line
  abs     one absolute path per line, under the folder given by FAKE_ENGINE_KB
  fail    exit 2 for any query containing "boom", else like json
Each call is appended to FAKE_ENGINE_LOG when set.
"""
from __future__ import annotations

import json
import os
import sys


def main() -> int:
    rankings_path, query, k = sys.argv[1], sys.argv[2], int(sys.argv[3])
    mode = sys.argv[4] if len(sys.argv) > 4 else "json"
    log = os.environ.get("FAKE_ENGINE_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"argv": sys.argv[1:]}, ensure_ascii=False) + "\n")
    sys.stdout.reconfigure(encoding="utf-8")
    with open(rankings_path, encoding="utf-8") as fh:
        rankings = json.load(fh)
    paths = rankings.get(query, [])[: k + 3]  # return more than k on purpose: the harness must cut at k
    if mode == "fail" and "boom" in query:
        print("engine failure", file=sys.stderr)
        return 2
    if mode == "lines":
        print("\n".join(paths))
    elif mode == "abs":
        base = os.environ["FAKE_ENGINE_KB"]
        print("\n".join(os.path.join(base, *p.split("/")) for p in paths))
    else:
        print(json.dumps(paths, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
