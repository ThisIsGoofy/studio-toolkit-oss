#!/usr/bin/env python3
"""Pre-commit scan of STAGED content: secrets, private paths, denylisted terms, unexpected dependencies.

    python tools/scan_staged.py [--all] [--denylist PATH]

- What is scanned is the content in the git INDEX (the bytes that would be committed), never the working
  tree: staged mode scans the staged added/copied/modified/renamed paths, --all scans every index entry.
  A staged name whose content cannot be read from the index is itself a finding, never skipped.
- Names are read with `-z`, so paths with spaces or non-ASCII characters are handled exactly.
- Secrets: common key/token formats, key=value / "key": "value" assignments (prefix-tolerant key names such
  as ROBLOX_API_KEY or client_secret), credentials in URLs (scheme://user:pass@), secret query parameters,
  and the same checks on URL-decoded and base64-decoded candidates and on adjacent string literals joined.
- Private paths: user-home paths (Windows and POSIX), also URL-encoded (C%3A%5CUsers...).
- Denylist: one regex per line from a file kept OUTSIDE the repository (TIG_DENYLIST env var or --denylist),
  so private names are never committed. If no denylist is configured the scan says so and fails, unless
  --no-denylist is given explicitly.
- Dependencies: Python imports outside the stdlib + an allowlist; flags new third-party imports.
- Binary files and files > 2 MB are reported for manual review.
Exit 1 on any finding. Standard library only.
"""
from __future__ import annotations

import argparse
import hashlib
import base64
import binascii
import os
import re
import subprocess
import sys
import urllib.parse

# Network audit: in a partial clone, reading an object git does not have runs `git fetch origin` (a network
# connection). GIT_NO_LAZY_FETCH=1 makes git report the object missing instead.
_GIT_ENV = dict(os.environ, GIT_NO_LAZY_FETCH="1")

_KEY_WORDS = r"(?:api[_-]?key|access[_-]?key|secret|password|passwd|pwd|token|credential|private[_-]?key)"
SECRET_PATTERNS = {
    "github-token": r"gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}",
    "openai/anthropic-key": r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}",
    "google-key": r"AIza[0-9A-Za-z_-]{30,}",
    "aws-key": r"\bAKIA[0-9A-Z]{16}\b",
    "slack-token": r"xox[baprs]-[A-Za-z0-9-]{10,}",
    "private-key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "roblox-cookie": r"_\|WARNING:-DO-NOT-SHARE",
    # Key name may carry a prefix/suffix (ROBLOX_API_KEY, client_secret, tokenValue); an optional closing quote
    # before ':' or '=' covers JSON/YAML/dict keys ("api_key": "..."). Names that describe metadata about a
    # secret (TOKENS_SCHEMA, SECRET_NAME, token_type) are not secrets; a secret value is printable ASCII.
    "assignment": r"(?i)(?<![A-Za-z0-9])[A-Za-z0-9_.-]*" + _KEY_WORDS +
                  r"(?![A-Za-z0-9_.-]*(?:schema|name|type|kind|file|path|count|len|length|ttl|header|field|env|var)"
                  r"(?![A-Za-z0-9]))[A-Za-z0-9_.-]*['\"]?\s*[:=]\s*"
                  r"[rbuf]?['\"](?![<{$%])[\x21\x23-\x26\x28-\x7e]{8,}['\"]",
    "bearer": r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]{20,}",
    "url-credentials": r"(?i)\b[a-z][a-z0-9+.-]*://[^/\s:@'\"<>{}]+:[^/\s@'\"<>{}]{3,}@[^\s/'\"]+",
    "url-query-secret": r"(?i)[?&](?:[a-z0-9_]*[_-])?(?:token|key|secret|sig|signature|password|passwd)="
                        r"(?![<{$%])[^&\s'\"#]{8,}",
}
PRIVATE_PATH = r"(?i)[a-z]:[\\/]+users[\\/]+(?!<|\{|%|public\b|runneradmin\b)[^\\/\s'\"`]+|/home/(?!runner\b|<)[^/\s'\"`]+|/Users/(?!runner\b|<|Shared\b)[^/\s'\"`]+"
ALLOWED_IMPORTS = {"numpy", "pytest", "media_core", "evidence_core", "tweentrace_kit", "common", "conftest",
                   "scipy",  # scipy: optional accelerator only; anything new needs a DEPENDENCIES.md entry
                   "demos"}  # first-party package demos/** (imports demos.common)
STDLIB = set(getattr(sys, "stdlib_module_names", ())) | {"__future__"}
TEXT_EXT = {".py", ".md", ".json", ".toml", ".yml", ".yaml", ".txt", ".luau", ".lua", ".cfg", ".ini", ".gitignore",
            ".gitattributes", ".ps1", ".sh", ".csv", ".svg", "LICENSE"}
# Binary files a person reviewed, pinned by sha256 ("<sha256>  <path>" per line). A pinned file that changes
# is flagged again; an unlisted binary is always flagged (fail closed).
REVIEWED_BINARIES = "tools/reviewed_binaries.txt"
SELF = "tools/scan_staged.py"
MAX_SIZE = 2_000_000
_B64_RUN = re.compile(r"[A-Za-z0-9+/_-]{24,}={0,2}")
_PCT = re.compile(r"%[0-9A-Fa-f]{2}")
_SECRET_RX = {k: re.compile(v) for k, v in SECRET_PATTERNS.items()}
_PRIVATE_RX = re.compile(PRIVATE_PATH)
# Adjacent string literals split over lines ("abc"\n    "def") are joined, so a token split in two is seen.
_SPLIT_LITERAL = re.compile(r"(['\"])\s*\\?\r?\n\s*\1")


def git(*a: str) -> str:
    return subprocess.run(["git", *a], env=_GIT_ENV, capture_output=True, text=True, encoding="utf-8", check=True).stdout


def git_z(*a: str) -> list[str]:
    """Run a git command with -z output and return the NUL-separated names exactly (no quoting)."""
    out = subprocess.run(["git", *a], env=_GIT_ENV, capture_output=True, check=True).stdout
    return [n.decode("utf-8", "surrogateescape") for n in out.split(b"\0") if n]


def index_entries() -> dict[str, tuple[str, str]]:
    """path -> (mode, blob sha) for every index entry (a conflicted path maps to its first stage)."""
    entries: dict[str, tuple[str, str]] = {}
    for rec in git_z("ls-files", "-s", "-z"):
        meta, _, path = rec.partition("\t")
        parts = meta.split()
        if len(parts) == 3 and path not in entries:
            entries[path] = (parts[0], parts[1])
    return entries


def read_blobs(shas: list[str]) -> dict[str, bytes | None]:
    """Read blobs from the object store with one `git cat-file --batch`; a missing object maps to None."""
    out: dict[str, bytes | None] = {}
    if not shas:
        return out
    uniq = list(dict.fromkeys(shas))
    proc = subprocess.run(["git", "cat-file", "--batch"], env=_GIT_ENV, input=("\n".join(uniq) + "\n").encode("ascii"),
                          capture_output=True, check=False)
    buf = proc.stdout
    pos = 0
    for sha in uniq:
        nl = buf.find(b"\n", pos)
        if nl < 0:
            out[sha] = None
            continue
        header = buf[pos:nl].decode("ascii", "replace").split()
        pos = nl + 1
        if len(header) != 3 or header[1] == "missing":
            out[sha] = None
            continue
        size = int(header[2])
        out[sha] = buf[pos:pos + size]
        pos += size + 1  # trailing LF after the content
    return out


def _b64_candidates(line: str):
    for m in _B64_RUN.finditer(line):
        s = m.group(0).rstrip("=")
        if len(set(s)) < 6:
            continue
        for alt in (s, s.replace("-", "+").replace("_", "/")):
            try:
                raw = base64.b64decode(alt + "=" * (-len(alt) % 4), validate=True)
            except (binascii.Error, ValueError):
                continue
            if len(raw) < 12:
                continue
            printable = sum(32 <= c < 127 or c in (9, 10, 13) for c in raw)
            if printable / len(raw) >= 0.95:
                yield raw.decode("ascii", "replace")
                break


def candidates(line: str):
    """The line itself, then decoded forms of it ('url-decoded', 'base64-decoded')."""
    yield "", line
    if _PCT.search(line):
        dec = urllib.parse.unquote(line)
        if dec != line:
            yield "url-decoded ", dec
    for dec in _b64_candidates(line):
        yield "base64-decoded ", dec


def scan_text(f: str, text: str, deny: list[re.Pattern], local_modules: set[str]) -> list[tuple]:
    findings = []
    ext = os.path.splitext(f)[1].lower() or os.path.basename(f)
    is_self = f == SELF
    for i, line in enumerate(text.splitlines(), 1):
        seen = set()
        for how, cand in candidates(line):
            for name, rx in _SECRET_RX.items():
                if not is_self and ("secret", name) not in seen and rx.search(cand):
                    seen.add(("secret", name))
                    findings.append((f, i, how + "secret:" + name, "value not shown"))  # never echo a secret into logs
            if not is_self and "private-path" not in seen:
                m = _PRIVATE_RX.search(cand)
                if m:
                    seen.add("private-path")
                    findings.append((f, i, how + "private-path", m.group(0)))
            for rx in deny:
                if ("deny", rx.pattern) in seen:
                    continue
                m = rx.search(cand)
                if m:
                    seen.add(("deny", rx.pattern))
                    findings.append((f, i, how + "denylist", m.group(0)))
        if ext == ".py":
            m = re.match(r"\s*(?:import\s+([A-Za-z_]\w*)\s*(?:$|[,#]|as\s)|from\s+([A-Za-z_]\w*)(?:\.\w+)*\s+import\s)", line)
            mod = m and (m.group(1) or m.group(2))
            if mod and mod not in STDLIB | ALLOWED_IMPORTS | local_modules:
                findings.append((f, i, "unexpected-dependency", mod))
    if not is_self and _SPLIT_LITERAL.search(text):
        joined = _SPLIT_LITERAL.sub("", text)
        already = {k for (_, _, k, _) in findings}
        for name, rx in _SECRET_RX.items():
            if name == "assignment" or ("secret:" + name) in already:
                continue
            m = rx.search(joined)
            if m:
                line_no = joined.count("\n", 0, m.start()) + 1
                findings.append((f, line_no, "joined-literal secret:" + name, "value not shown"))
    return findings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true", help="scan all tracked (index) content instead of staged changes")
    ap.add_argument("--denylist", default=os.environ.get("TIG_DENYLIST"))
    ap.add_argument("--no-denylist", action="store_true")
    a = ap.parse_args(argv)
    deny = []
    if a.denylist:
        with open(a.denylist, encoding="utf-8") as fh:
            deny = [re.compile(l.strip(), re.I) for l in fh if l.strip() and not l.startswith("#")]
    elif not a.no_denylist:
        print("FAIL: no denylist configured (set TIG_DENYLIST to a file outside the repo, or pass --no-denylist)")
        return 1
    index = index_entries()
    files = sorted(index) if a.all else git_z("diff", "--cached", "-z", "--name-only", "--diff-filter=ACMR")
    findings = []
    reviewed = {}
    if REVIEWED_BINARIES in index:  # read from the index, like every scanned file, so an unstaged edit cannot pass
        for line in read_blobs([index[REVIEWED_BINARIES][1]]).get(index[REVIEWED_BINARIES][1], b"").decode("utf-8", "replace").splitlines():
            parts = line.split(None, 1)
            if len(parts) == 2 and not line.startswith("#"):
                reviewed[parts[1].strip()] = parts[0].lower()
    tracked = set(index) | set(files)
    local_modules = {os.path.splitext(os.path.basename(t))[0] for t in tracked if t.endswith(".py")}
    local_modules |= {os.path.basename(os.path.dirname(t)) for t in tracked if t.endswith("__init__.py")}
    blobs = read_blobs([index[f][1] for f in files if f in index and index[f][0] != "160000"])
    for f in files:
        for rx in deny:  # a deny-listed term in the NAME itself counts too
            m = rx.search(f)
            if m:
                findings.append((f, 0, "denylist-name", m.group(0)))
        entry = index.get(f)
        if entry is None:
            findings.append((f, 0, "unreadable", "staged name not found in the index; review manually"))
            continue
        mode, sha = entry
        if mode == "160000":
            findings.append((f, 0, "submodule", "review manually"))
            continue
        raw = blobs.get(sha)
        if raw is None:
            findings.append((f, 0, "unreadable", f"staged blob {sha[:12]} cannot be read; review manually"))
            continue
        ext = os.path.splitext(f)[1].lower() or os.path.basename(f)
        if len(raw) > MAX_SIZE:
            findings.append((f, 0, "large-file", f"{len(raw)} bytes"))
        if ext not in TEXT_EXT or b"\x00" in raw[:8192]:
            if reviewed.get(f) != hashlib.sha256(raw).hexdigest():
                findings.append((f, 0, "binary-or-unknown", "review manually"))
            continue
        findings.extend(scan_text(f, raw.decode("utf-8", "replace"), deny, local_modules))
    for f, i, kind, what in findings:
        print(f"{kind}: {f}:{i}: {what}")
    print(f"scanned {len(files)} file(s): {len(findings)} finding(s)")
    return 1 if findings else 0


if __name__ == "__main__":
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    sys.exit(main())
