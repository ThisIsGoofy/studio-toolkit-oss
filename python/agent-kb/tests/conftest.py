"""Shared helpers. Every fixture is generated in temporary folders by the code here."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

SESSION_TMP: Path | None = None  # set in pytest_configure: this run's folder in the system temp dir
FAKE_AGENT = HERE / "fake_agent.py"
FAKE_ENGINE = HERE / "fake_engine.py"

from agent_kb import cli  # noqa: E402


def pytest_configure(config: pytest.Config) -> None:
    # Every generated file (the tmp_path folders, and the temporary folders that `doctor` makes with
    # tempfile) goes to ONE fresh folder in the system temp directory, outside the repository, which
    # is removed when the run ends. The tests make CLAUDE.md / AGENTS.md files and directory-link
    # loops: inside the repository those would be read by an agent working there and trip
    # `git status` ("Filename too long"). TIG_KEEP_TEST_FILES=1 keeps the folder for debugging;
    # --basetemp still wins for the tmp_path folders.
    global SESSION_TMP
    SESSION_TMP = Path(tempfile.mkdtemp(prefix="tig-agent-kb-tests-", dir=tempfile.gettempdir()))
    if not config.option.basetemp:
        config.option.basetemp = str(SESSION_TMP / "pytest")
    work = SESSION_TMP / "tempfile"
    work.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(work)


def pytest_unconfigure(config: pytest.Config) -> None:
    tempfile.tempdir = None
    if SESSION_TMP is not None and not os.environ.get("TIG_KEEP_TEST_FILES"):
        # rmtree removes a directory link (symlink or junction) without entering it, so the
        # link loops some tests make cannot send it outside this folder
        shutil.rmtree(SESSION_TMP, ignore_errors=True)


class CliResult:
    def __init__(self, code: int, out: str, err: str) -> None:
        self.code, self.out, self.err = code, out, err

    @property
    def obj(self) -> Any:
        return json.loads(self.out)


@pytest.fixture
def run_cli(capsys):
    def _run(*args: str) -> CliResult:
        capsys.readouterr()
        code = cli.main([str(a) for a in args])
        cap = capsys.readouterr()
        return CliResult(code, cap.out, cap.err)

    return _run


def write(path: Path, text: str | bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_bytes(text.encode("utf-8"))
    return path


def note(title: str, body: str = "", **fm: Any) -> str:
    lines = ["---", f"title: {title}"]
    for k, v in fm.items():
        if isinstance(v, list):
            lines.append(f"{k}: [{', '.join(v)}]")
        else:
            lines.append(f"{k}: {v}")
    lines.append("---")
    return "\n".join(lines) + "\n" + body


def clean_kb(root: Path, reviewed: str = "2026-12-01") -> Path:
    """A knowledge base with no lint findings on 2026-12-16."""
    write(root / "kb.json", json.dumps({"name": "Test KB", "entry": "START_HERE.md", "stale_after_days": 90,
                                        "search_command": None}))
    write(root / "START_HERE.md", note("Start", "# Start\n\n- [Alpha](topics/alpha.md)\n- [Beta](topics/beta.md)\n",
                                       status="verified", evidence="PLAYED", reviewed=reviewed))
    write(root / "topics" / "alpha.md", note("Alpha", "Alpha covers dragons and fire breath.\nBack: [home](../START_HERE.md)\n",
                                             status="production", evidence="SIMULATED", reviewed=reviewed,
                                             tags=["dragon", "fire"]))
    write(root / "topics" / "beta.md", note("Beta", "Beta covers saving and rejoin.\n", status="experimental",
                                            evidence="NOT_TESTED", reviewed=reviewed, review_every_days="30"))
    return root


def make_junction(link: Path, target: Path) -> bool:
    """A directory link: a symlink where allowed, else a Windows junction. False when neither works."""
    try:
        os.symlink(str(target), str(link), target_is_directory=True)
        return True
    except (OSError, NotImplementedError, AttributeError):
        pass
    if os.name == "nt":
        try:
            import _winapi

            _winapi.CreateJunction(str(target), str(link))
            return True
        except (OSError, AttributeError, ImportError):
            return False
    return False


def can_symlink_files(tmp: Path) -> bool:
    a = tmp / "_probe_target"
    a.write_text("x")
    try:
        os.symlink(str(a), str(tmp / "_probe_link"))
        os.unlink(tmp / "_probe_link")
        return True
    except (OSError, NotImplementedError):
        return False
    finally:
        a.unlink()
