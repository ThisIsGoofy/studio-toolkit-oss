"""Regression tests for tools/scan_staged.py and tools/check_provenance.py (security review sec-a, defect 1).

Every secret-like fixture is assembled at run time from harmless pieces, so this file itself holds no
token, credential or private path that the scanner would (rightly) flag.
"""
from __future__ import annotations

import base64
import os
import shutil
import subprocess
import sys
import urllib.parse
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1]
SCAN = TOOLS / "scan_staged.py"
PROV = TOOLS / "check_provenance.py"

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not on PATH")

FAKE = "Zq81" + "LmPx0wQ7" * 3  # obviously fake 28-char value
GH = "gh" + "p_" + "A" * 36  # fake GitHub-token shape


def _git(repo: Path, *args: str, data: bytes | None = None) -> str:
    return subprocess.run(["git", *args], cwd=repo, input=data, capture_output=True, check=True).stdout.decode()


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "r"
    r.mkdir()
    _git(r, "init", "-q")
    _git(r, "config", "user.email", "t@example.invalid")
    _git(r, "config", "user.name", "t")
    _git(r, "config", "core.autocrlf", "false")
    return r


def _write(repo: Path, rel: str, text: str) -> None:
    p = repo / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(text.encode("utf-8"))


def _scan(repo: Path, *args: str) -> tuple[int, str]:
    env = {k: v for k, v in os.environ.items() if k != "TIG_DENYLIST"}
    p = subprocess.run([sys.executable, str(SCAN), "--no-denylist", *args], cwd=repo, capture_output=True,
                       env=env, timeout=60)
    return p.returncode, p.stdout.decode("utf-8", "replace")


def test_scans_staged_blob_not_working_tree(repo: Path):
    _write(repo, "a.py", f'TOKEN = "{GH}"\n')
    _git(repo, "add", "a.py")
    _write(repo, "a.py", "TOKEN = None\n")  # working tree cleaned after staging
    rc, out = _scan(repo)
    assert rc == 1, out
    assert "secret:github-token: a.py:1" in out
    assert GH not in out and GH[4:16] not in out, out  # the value itself is never printed


def test_staged_file_deleted_from_working_tree_is_still_scanned(repo: Path):
    _write(repo, "b.py", f'TOKEN = "{GH}"\n')
    _git(repo, "add", "b.py")
    (repo / "b.py").unlink()
    rc, out = _scan(repo)
    assert rc == 1 and "secret:github-token: b.py:1" in out, out


def test_all_mode_scans_index_content(repo: Path):
    _write(repo, "c.py", f'TOKEN = "{GH}"\n')
    _git(repo, "add", "c.py")
    _git(repo, "commit", "-q", "-m", "x")
    _write(repo, "c.py", "TOKEN = None\n")
    rc, out = _scan(repo, "--all")
    assert rc == 1 and "secret:github-token: c.py:1" in out, out


def test_unreadable_staged_name_is_a_finding(repo: Path):
    missing = "0123456789abcdef0123456789abcdef01234567"  # no such object
    _git(repo, "update-index", "--add", "--cacheinfo", f"100644,{missing},ghost.py")
    rc, out = _scan(repo)
    assert rc == 1, out
    assert "unreadable: ghost.py:0" in out


def test_non_ascii_and_space_names(repo: Path):
    name_ar = "ملف_سر.py"
    _write(repo, name_ar, f'TOKEN = "{GH}"\n')
    _write(repo, "a b.py", f'TOKEN = "{GH}"\n')
    _git(repo, "add", "-A")
    rc, out = _scan(repo)
    assert rc == 1
    assert f"secret:github-token: {name_ar}:1" in out, out
    assert "secret:github-token: a b.py:1" in out, out


@pytest.mark.parametrize("line, kind", [
    ("ROBLOX_" + "API_KEY = " + repr(FAKE), "secret:assignment"),
    ("client_" + "secret = " + repr(FAKE), "secret:assignment"),
    ('{"api' + '_key": "' + FAKE + '"}', "secret:assignment"),
    ('DB = "https://admin:' + FAKE + '@db.example.invalid/x"', "secret:url-credentials"),
    ('HOOK = "https://hooks.example.invalid/api?to' + 'ken=' + FAKE + '"', "secret:url-query-secret"),
    ('B64 = "' + base64.b64encode(GH.encode()).decode() + '"', "base64-decoded secret:github-token"),
    ('P = "' + urllib.parse.quote("C:" + "\\" + "Users" + "\\" + "someone" + "\\" + "x", safe="") + '"',
     "url-decoded private-path"),
])
def test_widened_patterns(repo: Path, line: str, kind: str):
    _write(repo, "w.py", line + "\n")
    _git(repo, "add", "w.py")
    rc, out = _scan(repo)
    assert rc == 1 and f"{kind}: w.py:1" in out, out
    assert FAKE not in out and FAKE[:8] not in out, out


def test_split_literal_token_is_joined(repo: Path):
    _write(repo, "s.py", 'T = ("' + GH[:22] + '"\n     "' + GH[22:] + '")\n')
    _git(repo, "add", "s.py")
    rc, out = _scan(repo)
    assert rc == 1 and "joined-literal secret:github-token" in out, out
    assert GH[:12] not in out, out


@pytest.mark.parametrize("line", [
    'TOKENS_SCHEMA = "tig.motion-tokens/v0"',
    'NAMES = {"token": "длительность.base"}',
    "TOKEN = None",
    'password = "<your password>"',
    'url = "https://example.invalid/page?key=1"',
    'sha = "' + "0123456789abcdef" * 4 + '"',
])
def test_no_false_positive(repo: Path, line: str):
    _write(repo, "ok.py", line + "\n")
    _git(repo, "add", "ok.py")
    rc, out = _scan(repo)
    assert rc == 0, out


def test_check_provenance_handles_space_and_non_ascii_names(repo: Path):
    # PROVENANCE.md itself needs a row since check_provenance covers every tracked file (Directive 005).
    _write(repo, "PROVENANCE.md", "| `PROVENANCE.md` | x | x | x | x | x |\n| `tools/**` | x | x | x | x | x |\n")
    for rel in ("python/a b.py", "python/plain.py", "python/ملف.py", "tools/ok.py"):
        _write(repo, rel, "X = 1\n")
    _git(repo, "add", "-A")
    p = subprocess.run([sys.executable, str(PROV)], cwd=repo, capture_output=True, timeout=60)
    out = p.stdout.decode("utf-8", "replace")
    assert p.returncode == 1
    assert "no provenance entry: python/a b.py" in out
    assert "no provenance entry: python/ملف.py" in out
    assert "no provenance entry: python/plain.py" in out
    assert "tools/ok.py" not in out
    assert "3 file(s) without provenance" in out


# Directive 005 (CI): SVG and LICENSE are scanned as text; a binary passes only when pinned by sha256 in
# tools/reviewed_binaries.txt, read from the index, and a changed pinned binary is flagged again.
def test_svg_is_scanned_as_text(repo: Path):
    _write(repo, "a.svg", '<svg><desc>token ghp_' + "A1b2C3d4" * 5 + '</desc></svg>\n')
    _git(repo, "add", "a.svg")
    rc, out = _scan(repo)
    assert rc == 1 and "binary-or-unknown" not in out and "a.svg:1" in out, out


def test_license_is_text(repo: Path):
    _write(repo, "LICENSE", "MIT License\n")
    _git(repo, "add", "LICENSE")
    rc, out = _scan(repo)
    assert rc == 0, out


def _png(repo: Path, payload: bytes) -> str:
    import hashlib
    data = b"\x89PNG\r\n\x1a\n\x00\x00" + payload
    (repo / "p.png").write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def test_unlisted_binary_is_flagged(repo: Path):
    _png(repo, b"one")
    _git(repo, "add", "p.png")
    rc, out = _scan(repo)
    assert rc == 1 and "binary-or-unknown: p.png" in out, out


def test_pinned_binary_passes_and_changed_one_is_flagged(repo: Path):
    h = _png(repo, b"one")
    _write(repo, "tools/reviewed_binaries.txt", f"# reviewed\n{h}  p.png\n")
    _git(repo, "add", "-A")
    rc, out = _scan(repo, "--all")
    assert rc == 0, out
    _png(repo, b"two")
    _git(repo, "add", "p.png")
    rc, out = _scan(repo, "--all")
    assert rc == 1 and "binary-or-unknown: p.png" in out, out


def test_pin_only_in_working_tree_does_not_count(repo: Path):
    h = _png(repo, b"one")
    _git(repo, "add", "p.png")
    _write(repo, "tools/reviewed_binaries.txt", f"{h}  p.png\n")  # not staged
    rc, out = _scan(repo)
    assert rc == 1 and "binary-or-unknown: p.png" in out, out
