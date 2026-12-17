"""Build a review packet that holds only the spec and the diff, with their hashes.

The reviewer gets exactly these files and the request text. Nothing else from the author: no
summary, no "what I changed and why", no test results, so the review is not anchored on the
author's view. packet.json records the hashes and the author's provider and model, so a later
findings file can be tied to this packet and its review kind (cross- or same-provider) stated.

Untracked files: `git diff` leaves out files git does not track yet, so a new file could slip
past the review. With --paths (the reviewed paths), `git status --porcelain --untracked-files=all`
is run on them and the packet is refused when an untracked file there is missing from the diff
(mark new files first with `git add -N -- <paths>`, which records the intent only).

The author's provider goes through the alias table in providers.py; an unknown name is refused.

Exit codes: 0 packet written; 2 bad input (missing or empty file, output folder not empty, an
unknown provider, untracked files missing from the diff, --paths outside a git work tree);
4 git not found.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from providers import canonical, table_text  # noqa: E402

REQUEST = """# Review request

You are reviewing a change using ONLY the two files in this folder:
- `spec.md`: what the change must do;
- `change.diff`: the change.

Do not ask for, or use, the author's explanation. Report defects against the spec.

For every finding give: an id, a title, a severity (high / medium / low), where (spec section
or diff file and line), and a reproduction: a command or exact steps, what you expected and
what actually happened. A finding without a reproduction is reported as a suspicion, not a
defect. Do not report style preferences as defects.

Answer as JSON matching `findings.template.json`.
"""


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def diff_paths(diff_text: str) -> set[str]:
    out = set()
    for line in diff_text.splitlines():
        if line.startswith("+++ b/") or line.startswith("--- a/"):
            out.add(line[6:].split("\t")[0].strip().strip('"'))
    return out


def untracked_missing(paths: list[str], diff_text: str) -> tuple[int, list[str]]:
    """(exit code, untracked files under paths that the diff does not contain)."""
    git = shutil.which("git")
    if not git:
        return 4, ["git not found"]
    # GIT_NO_LAZY_FETCH: in a partial clone git would otherwise fetch missing objects over the network
    r = subprocess.run([git, "status", "--porcelain", "--untracked-files=all", "--", *paths],
                       env=dict(os.environ, GIT_NO_LAZY_FETCH="1"), capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        return 2, [r.stderr.strip()[:200] or "git status failed (not a git work tree?)"]
    in_diff = diff_paths(diff_text)
    missing = [ln[3:].strip().strip('"') for ln in r.stdout.splitlines()
               if ln.startswith("?? ") and ln[3:].strip().strip('"') not in in_diff]
    return 0, missing


def _network_arg(ns):
    """Network audit (docs/security/network-audit.md): a `\\\\host\\share`, `//host/share`, `\\\\?\\UNC` path or
    a mapped network drive is refused before any filesystem call; on Windows touching it makes the OS
    contact the host (SMB, then WebDAV) and can send the user's credentials hash. Pure string work."""
    if sys.platform != "win32":
        return None
    import ctypes
    for k, v in sorted(vars(ns).items()):
        for x in (v if isinstance(v, (list, tuple)) else [v]):
            s = x.replace("/", "\\") if isinstance(x, str) else ""
            if s.startswith("\\\\") or s.upper().startswith("\\??\\") or (
                    len(s) >= 2 and s[1] == ":" and s[0].isalpha()
                    and ctypes.windll.kernel32.GetDriveTypeW(s[0] + ":\\") == 4):  # DRIVE_REMOTE
                return k, x
    return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build a spec-and-diff-only review packet.")
    ap.add_argument("--spec", required=True, help="the spec the change must meet")
    ap.add_argument("--diff", required=True, help="the change as a unified diff (e.g. from git diff)")
    ap.add_argument("--out", required=True, help="new or empty folder for the packet")
    ap.add_argument("--paths", nargs="+", required=True,
                    help="the reviewed paths (as given to git diff); untracked files there must be in the diff")
    ap.add_argument("--author-provider", required=True, help="who made the change; aliases: " + table_text())
    ap.add_argument("--author-model", default=None, help="the author's model name, if a model")
    a = ap.parse_args(argv)
    bad = _network_arg(a)
    if bad:
        print(f"error: {bad[0]}: network paths are not accepted (offline tool; copy the file to a local folder): {bad[1]}", file=sys.stderr)
        return 2
    spec, diff, out = Path(a.spec), Path(a.diff), Path(a.out)
    for p in (spec, diff):
        if not p.is_file() or p.stat().st_size == 0:
            print(f"error: {p} is missing or empty", file=sys.stderr)
            return 2
    author = canonical(a.author_provider)
    if author is None:
        print(f"error: unknown provider {a.author_provider!r}; known: {table_text()}", file=sys.stderr)
        return 2
    code, missing = untracked_missing(a.paths, diff.read_text(encoding="utf-8", errors="replace"))
    if code or missing:
        print("error: " + ("; ".join(missing) if code else
              "untracked files are not in the diff (run `git add -N -- <paths>`, then git diff again): "
              + ", ".join(missing)), file=sys.stderr)
        return code or 2
    if out.exists() and any(out.iterdir()):
        print(f"error: {out} is not empty", file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(spec, out / "spec.md")
    shutil.copyfile(diff, out / "change.diff")
    (out / "REVIEW_REQUEST.md").write_text(REQUEST, encoding="utf-8")
    packet = {"schema": "skills.review-packet/v0", "files": {"spec.md": sha256(out / "spec.md"),
              "change.diff": sha256(out / "change.diff"), "REVIEW_REQUEST.md": sha256(out / "REVIEW_REQUEST.md")},
              "author": {"provider": author, "provider_given": a.author_provider, "model": a.author_model},
              "paths": a.paths}
    (out / "packet.json").write_text(json.dumps(packet, indent=1, sort_keys=True), encoding="utf-8")
    template = {"schema": "skills.review-findings/v0", "packet_sha256": sha256(out / "packet.json"),
                "reviewer": {"provider": "<provider>", "model": "<model>", "context": "packet-only"},
                "findings": [{"id": "F1", "title": "", "severity": "high", "where": "",
                              "repro": {"command": "", "expected": "", "actual": ""},
                              "status": "unreproduced", "receipt": None}]}
    (out / "findings.template.json").write_text(json.dumps(template, indent=1), encoding="utf-8")
    print(f"packet written: {out} (packet_sha256 {template['packet_sha256']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
