"""Build identity from git (spec sections 3.1 and 3.3).

git is found by: an explicit path, then TIG_GIT, then PATH. It is run with a fixed argument list
(no shell), no pager, no terminal prompts, no optional locks and the fsmonitor hook disabled.

Command execution through repository config: a repository's own `.git/config` can name programs
that git runs, notably clean/smudge filter drivers (`filter.<x>.clean` with `filter=x` in
`.gitattributes`) and the fsmonitor hook. `git status` and `git describe --dirty` refresh the
index and can run clean filters. Therefore:
- `verify --check-build` (which may point at an untrusted evidence bundle) only runs
  `git rev-parse`, which reads refs and objects and never runs filters or hooks. It compares commit
  and tree only and does NOT compute `dirty`.
- `new` (run by the user in their own repository) also runs `git status --porcelain` to compute
  `dirty`, as the spec requires. Do not run `new` with `--root` in a repository you do not trust;
  use `--no-git` there.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from typing import Any

_OID = re.compile(r"[0-9a-f]{40}\Z")
GIT_TIMEOUT = 60


class GitUnavailable(Exception):
    pass


def find_git(explicit: str | None = None) -> str | None:
    if explicit:
        return explicit
    env = os.environ.get("TIG_GIT")
    if env:
        return env
    return shutil.which("git")


def _run(git: str, root: str, *args: str) -> subprocess.CompletedProcess[bytes]:
    env = dict(os.environ)
    env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C",
                "GIT_NO_LAZY_FETCH": "1"})  # partial clone: never fetch missing objects over the network
    cmd = [git, "--no-pager", "--no-optional-locks", "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false",
           "-C", root, *args]
    try:
        return subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, env=env, timeout=GIT_TIMEOUT, shell=False)
    except FileNotFoundError:
        raise GitUnavailable(f"git not found: {git}") from None
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GitUnavailable(f"git failed: {exc}") from None


def capture_build(root: str, git: str | None = None, *, include_dirty: bool = True) -> dict[str, Any]:
    """Return a record `build` object for the repository containing `root` (or vcs none).

    With include_dirty=False only `git rev-parse` runs (no filters, no hooks): see the module
    docstring.
    """
    exe = find_git(git)
    if not exe:
        return {"vcs": "none"}
    try:
        inside = _run(exe, root, "rev-parse", "--is-inside-work-tree")
    except GitUnavailable:
        return {"vcs": "none"}
    if inside.returncode != 0 or inside.stdout.strip() != b"true":
        return {"vcs": "none"}
    build: dict[str, Any] = {"vcs": "git"}
    head = _run(exe, root, "rev-parse", "--verify", "--quiet", "HEAD")
    if head.returncode == 0:
        commit = head.stdout.decode("ascii", "replace").strip()
        if not _OID.match(commit):
            raise GitUnavailable(f"unsupported object id (SHA-256 repositories are not supported in v0): {commit!r}")
        build["commit"] = commit
        tree = _run(exe, root, "rev-parse", "--verify", "--quiet", "HEAD^{tree}")
        t = tree.stdout.decode("ascii", "replace").strip()
        if tree.returncode == 0 and _OID.match(t):
            build["tree"] = t
        if include_dirty:
            # No --dirty here: describe would refresh the index (and could run filters); the
            # dirty state comes from the status call below.
            desc = _run(exe, root, "describe", "--tags", "--always")
            if desc.returncode == 0:
                d = desc.stdout.decode("utf-8", "replace").strip()
                if d:
                    build["describe"] = d
    if not include_dirty:
        return build
    status = _run(exe, root, "status", "--porcelain")
    if status.returncode != 0:
        raise GitUnavailable("git status failed: " + status.stderr.decode("utf-8", "replace").strip()[:300])
    build["dirty"] = bool(status.stdout.strip())
    return build


def compare_build(recorded: dict[str, Any], root: str, git: str | None = None
                  ) -> tuple[bool | None, list[dict[str, Any]], dict[str, Any] | None]:
    """Compare recorded commit/tree with the repository at `root`.

    Returns (build_matches, issues, current). build_matches is None when it cannot be judged.
    Each issue is {code, message}; codes: BUILD_MISMATCH, BUILD_UNAVAILABLE. Only `git rev-parse` runs.
    """
    issues: list[dict[str, Any]] = []
    if recorded.get("vcs") != "git" or ("commit" not in recorded and "tree" not in recorded):
        issues.append({"code": "BUILD_UNAVAILABLE",
                       "message": "the record carries no git commit or tree to compare"})
        return None, issues, None
    try:
        current = capture_build(root, git, include_dirty=False)
    except GitUnavailable as exc:
        issues.append({"code": "BUILD_UNAVAILABLE", "message": str(exc)})
        return None, issues, None
    if current.get("vcs") != "git":
        issues.append({"code": "BUILD_UNAVAILABLE", "message": "no git repository (or no git) at the root"})
        return None, issues, current
    matches = True
    for f in ("commit", "tree"):
        if f in recorded and recorded[f] != current.get(f):
            matches = False
            issues.append({"code": "BUILD_MISMATCH",
                           "message": f"recorded {f} {recorded[f]} differs from the repository's {current.get(f)}"})
    # The worktree's dirty state is deliberately not computed here (it would need `git status`,
    # which can run repository-configured filters): commit and tree say nothing about
    # uncommitted changes.
    return matches, issues, current
