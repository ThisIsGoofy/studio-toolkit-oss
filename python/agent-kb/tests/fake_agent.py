"""A fake agent CLI for doctor tests. It never calls any real agent or network.

Usage: fake_agent.py [PROMPT] [CWD]. Without PROMPT it reads the prompt from stdin.
The question text chooses the behaviour:

  [find:WORD]  read the instruction file in the working folder, find the knowledge base from its
               "Location:" line, pick the first note (sorted) whose text contains WORD, and cite it
  [say:TEXT]   answer with TEXT and no citation
  [rev:TEXT]   answer with TEXT reversed (so the expected text is not in the prompt)
  [echo]       print the prompt back
  [miss]       answer without finding anything
  [timeout]    sleep far longer than any test timeout
  [fail]       exit with code 3
  [show]       print the working folder listing and the instruction file

Every call is appended to the file named by FAKE_AGENT_LOG, when that variable is set.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time


def main() -> int:
    prompt = sys.argv[1] if len(sys.argv) > 1 else sys.stdin.read()
    cwd = sys.argv[2] if len(sys.argv) > 2 else os.getcwd()
    log = os.environ.get("FAKE_AGENT_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"argv_len": len(sys.argv), "cwd": cwd, "real_cwd": os.getcwd()}) + "\n")
    sys.stdout.reconfigure(encoding="utf-8")
    q = prompt.split("Question:", 1)[-1]
    if "[timeout]" in q:
        time.sleep(120)
        return 0
    if "[fail]" in q:
        print("something broke", file=sys.stderr)
        return 3
    if "[miss]" in q:
        print("I could not find anything about that.")
        return 0
    m = re.search(r"\[say:([^\]]*)\]", q)
    if m:
        print(m.group(1))
        return 0
    m = re.search(r"\[rev:([^\]]*)\]", q)
    if m:
        print("The answer is " + m.group(1)[::-1])
        print("SOURCE: none")
        return 0
    if "[echo]" in q:
        sys.stdout.write(prompt)
        return 0
    if "[show]" in q:
        print(json.dumps(sorted(os.listdir(os.getcwd()))))
        for name in sorted(os.listdir(os.getcwd())):
            with open(name, encoding="utf-8") as fh:
                print(fh.read())
        return 0
    m = re.search(r"\[find:([^\]]+)\]", q)
    if m:
        word = m.group(1)
        files = [f for f in os.listdir(os.getcwd()) if f.endswith(".md")]
        with open(files[0], encoding="utf-8") as fh:
            instr = fh.read()
        loc = re.search(r"Location: `([^`]+)/`", instr)
        if not loc:
            print("no knowledge base pointer found")
            return 0
        kb = loc.group(1)
        if not os.path.isabs(kb):
            kb = os.path.join(os.getcwd(), kb)
        for dirpath, dirnames, filenames in sorted(os.walk(kb)):
            dirnames.sort()
            for f in sorted(filenames):
                if not f.endswith(".md"):
                    continue
                p = os.path.join(dirpath, f)
                with open(p, encoding="utf-8", errors="replace") as fh:
                    if word in fh.read():
                        rel = os.path.relpath(p, kb).replace(os.sep, "/")
                        print(f"The answer is in the knowledge base.\nSOURCE: {rel}")
                        return 0
        print("not found")
        return 0
    print("unknown question")
    return 0


if __name__ == "__main__":
    sys.exit(main())
