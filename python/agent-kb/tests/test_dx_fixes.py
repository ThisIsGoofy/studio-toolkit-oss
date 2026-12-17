"""DX items 9 and 10: uninstall defaults to marker `kb` like install; a file install --create made
is deleted again when uninstall leaves it empty; --clean-backups removes only this tool's own
`<target>.tig-kb-backup-*` files; generated test files live outside the repository."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

from agent_kb import install
from conftest import can_symlink_files, clean_kb, make_junction, write

REPO = Path(__file__).resolve().parents[3]


def proj(tmp_path: Path) -> Path:
    root = tmp_path / "proj"
    clean_kb(root / "kb")
    return root


def backups(target: Path) -> list[str]:
    return sorted(p.name for p in target.parent.iterdir() if ".tig-kb-backup-" in p.name)


# ------------------------------------------------------------------ 9a. default marker

def test_uninstall_needs_no_marker(tmp_path, run_cli):
    root = proj(tmp_path)
    target = write(root / "CLAUDE.md", "# Rules\n")
    assert run_cli("install", target, "--kb", root / "kb", "--root", root, "--apply").code == 0
    r = run_cli("uninstall", target, "--root", root, "--apply", "--json")
    assert r.code == 0, r.err
    assert r.obj["result"]["marker"] == "kb" and r.obj["result"]["action"] == "removed"
    assert target.read_text(encoding="utf-8") == "# Rules\n"


# ------------------------------------------------------------------ 9b. --create then uninstall

def test_created_file_is_deleted_when_uninstall_empties_it(tmp_path, run_cli):
    root = proj(tmp_path)
    target = root / "AGENTS.md"
    assert run_cli("install", target, "--kb", root / "kb", "--root", root, "--create", "--apply").code == 0
    assert target.is_file() and "created=1" in target.read_text(encoding="utf-8")
    r = run_cli("uninstall", target, "--root", root, "--json")                       # preview: says so, keeps it
    assert r.code == 0 and r.obj["result"]["file_deleted"] is True and target.is_file()
    r = run_cli("uninstall", target, "--root", root, "--apply", "--json")
    assert r.code == 0 and r.obj["result"]["file_deleted"] is True
    assert not target.exists()
    assert backups(target) == []                                                     # nothing of the user's to back up


def test_created_file_with_user_text_is_kept(tmp_path, run_cli):
    root = proj(tmp_path)
    target = root / "AGENTS.md"
    assert run_cli("install", target, "--kb", root / "kb", "--root", root, "--create", "--apply").code == 0
    with open(target, "a", encoding="utf-8", newline="") as fh:
        fh.write("\n# My own rules\n")
    r = run_cli("uninstall", target, "--root", root, "--apply", "--json")
    assert r.code == 0 and r.obj["result"]["file_deleted"] is False
    assert target.read_text(encoding="utf-8").strip() == "# My own rules"


def test_existing_empty_file_is_never_deleted(tmp_path, run_cli):
    """created=1 is only written when install made the file; an empty file of the user's stays."""
    root = proj(tmp_path)
    target = write(root / "CLAUDE.md", b"")
    assert run_cli("install", target, "--kb", root / "kb", "--root", root, "--apply").code == 0
    assert "created=1" not in target.read_text(encoding="utf-8")
    r = run_cli("uninstall", target, "--root", root, "--apply", "--json")
    assert r.code == 0 and r.obj["result"]["file_deleted"] is False
    assert target.is_file() and target.read_bytes() == b""


def test_reinstall_keeps_the_created_mark(tmp_path, run_cli):
    root = proj(tmp_path)
    target = root / "AGENTS.md"
    assert run_cli("install", target, "--kb", root / "kb", "--root", root, "--create", "--apply").code == 0
    write(root / "kb" / "START_HERE.md", (root / "kb" / "START_HERE.md").read_text(encoding="utf-8") + "\nmore\n")
    assert run_cli("install", target, "--kb", root / "kb", "--root", root, "--apply").code == 0
    assert "created=1" in target.read_text(encoding="utf-8")
    assert run_cli("uninstall", target, "--root", root, "--apply").code == 0
    assert not target.exists()


# ------------------------------------------------------------------ 9c. --clean-backups

def _with_backups(tmp_path: Path, run_cli) -> tuple[Path, Path]:
    root = proj(tmp_path)
    target = write(root / "CLAUDE.md", "# Rules\n")
    assert run_cli("install", target, "--kb", root / "kb", "--root", root, "--apply").code == 0
    write(root / "kb" / "START_HERE.md", (root / "kb" / "START_HERE.md").read_text(encoding="utf-8") + "\nx\n")
    assert run_cli("install", target, "--kb", root / "kb", "--root", root, "--apply").code == 0
    assert len(backups(target)) >= 1
    return root, target


def test_uninstall_keeps_backups_by_default(tmp_path, run_cli):
    root, target = _with_backups(tmp_path, run_cli)
    before = backups(target)
    assert run_cli("uninstall", target, "--root", root, "--apply").code == 0
    assert set(before) <= set(backups(target))


def test_clean_backups_preview_lists_and_apply_removes_only_own(tmp_path, run_cli):
    root, target = _with_backups(tmp_path, run_cli)
    own = backups(target)
    # look-alikes that are NOT this tool's backups of THIS target
    others = [
        write(root / "CLAUDE.md.tig-kb-backup-notes.txt", "mine"),
        write(root / "CLAUDE.md.tig-kb-backup-20261216T000000.000000Z.bak", "mine"),
        write(root / "AGENTS.md.tig-kb-backup-20261216T000000.000000Z", "another target's"),
        write(root / "XCLAUDE.md.tig-kb-backup-20261216T000000.000000Z", "another target's"),
        write(root / "sub" / "CLAUDE.md.tig-kb-backup-20261216T000000.000000Z", "another folder"),
    ]
    folder = root / "CLAUDE.md.tig-kb-backup-20261216T000001.000000Z"
    folder.mkdir()
    r = run_cli("uninstall", target, "--root", root, "--clean-backups", "--json")
    assert r.code == 0
    assert sorted(r.obj["result"]["backups_to_remove"]) == own
    assert backups(target) == sorted(own + [folder.name] + [p.name for p in others if p.parent == root])
    r = run_cli("uninstall", target, "--root", root, "--clean-backups", "--apply", "--json")
    assert r.code == 0 and r.obj["result"]["action"] == "removed"
    removed = r.obj["result"]["backups_removed"]
    assert set(own) <= set(removed)                       # the one this uninstall made goes too
    assert all(install.BACKUP_SUFFIX_RE.fullmatch(n[len("CLAUDE.md"):]) for n in removed)
    assert all(p.is_file() and p.read_text(encoding="utf-8") for p in others)
    assert folder.is_dir()
    assert target.read_text(encoding="utf-8") == "# Rules\n"


def test_clean_backups_never_follows_links(tmp_path, run_cli):
    root, target = _with_backups(tmp_path, run_cli)
    outside = write(tmp_path / "outside" / "keep.txt", "keep")
    link_dir = root / "CLAUDE.md.tig-kb-backup-20261216T000002.000000Z"
    if not make_junction(link_dir, outside.parent):
        pytest.skip("no directory links here")
    file_link = root / "CLAUDE.md.tig-kb-backup-20261216T000003.000000Z"
    have_file_link = can_symlink_files(tmp_path)
    if have_file_link:
        os.symlink(str(outside), str(file_link))
    r = run_cli("uninstall", target, "--root", root, "--clean-backups", "--apply", "--json")
    assert r.code == 0
    assert link_dir.name not in r.obj["result"]["backups_removed"]
    assert file_link.name not in r.obj["result"]["backups_removed"]
    assert outside.read_text(encoding="utf-8") == "keep"
    assert os.path.lexists(link_dir) and (not have_file_link or os.path.lexists(file_link))
    os.rmdir(link_dir) if os.name == "nt" else os.unlink(link_dir)


# ------------------------------------------------------------------ 10. generated files stay out of the repo

def test_generated_files_are_outside_the_repository(tmp_path):
    for p in (tmp_path, Path(tempfile.gettempdir())):
        resolved = p.resolve()
        assert REPO != resolved and REPO not in resolved.parents, f"{p} is inside the repository"
