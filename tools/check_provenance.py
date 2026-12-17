#!/usr/bin/env python3
"""Fail if any tracked or staged source file lacks a PROVENANCE.md entry.

PROVENANCE.md rows: | path or glob | origin | author (agent/session type) | source spec | reviewed by | date |
A glob ending in /** covers a directory. Standard library only.
"""
import fnmatch
import os
import re
import subprocess
import sys

# Every tracked file needs a row (fail closed): a file in a new folder is never skipped silently.
# Only git's own metadata files are exempt.
EXEMPT = frozenset({".gitignore", ".gitattributes"})


def git_z(*args: str) -> list:
    """Names from a `git ... -z` command, split on NUL: spaces and non-ASCII names are kept exactly (no quoting)."""
    # Network audit: in a partial clone, reading an object git does not have runs `git fetch origin` (a network
    # connection). GIT_NO_LAZY_FETCH=1 makes git report the object missing instead.
    out = subprocess.run(["git", *args], env=dict(os.environ, GIT_NO_LAZY_FETCH="1"), capture_output=True,
                         check=True).stdout
    return [n.decode("utf-8", "surrogateescape") for n in out.split(b"\0") if n]


def main() -> int:
    files = set(git_z("ls-files", "-z")) | set(git_z("diff", "--cached", "-z", "--name-only"))
    rows = []
    for line in open("PROVENANCE.md", encoding="utf-8"):
        m = re.match(r"\|\s*`([^`]+)`\s*\|", line)
        if m:
            rows.append(m.group(1))
    missing = []
    for f in sorted(files):
        if f in EXEMPT:
            continue
        ok = any(fnmatch.fnmatch(f, r) or (r.endswith("/**") and f.startswith(r[:-2])) for r in rows)
        if not ok:
            missing.append(f)
    for f in missing:
        print("no provenance entry:", f)
    print(f"{len(missing)} file(s) without provenance")
    return 1 if missing else 0


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    sys.exit(main())
