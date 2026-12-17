"""Shared fixtures. Every fixture is generated here, in temporary directories, with its ground truth."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from evidence_core import cli, verifiers  # noqa: E402
from evidence_core.canonical import with_record_id  # noqa: E402

from evidence_core.verifiers import Registry, VerifierError  # noqa: E402

CREATED = "2026-12-16T10:00:00Z"


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def base_record(**overrides: Any) -> dict[str, Any]:
    rec: dict[str, Any] = {
        "schema": "tig.evidence-record/v0",
        "created_at": CREATED,
        "claim": {"statement": "the file has 42 bytes", "kind": "measurement"},
        "status": "experimental",
        "evidence_label": "NOT_TESTED",
        "device": {"class": "none"},
        "build": {"vcs": "none"},
    }
    for k, v in overrides.items():
        if v is None:
            rec.pop(k, None)
        else:
            rec[k] = copy.deepcopy(v)
    return with_record_id(rec)


def write_artifact(root: Path, rel: str, data: bytes) -> dict[str, Any]:
    p = root.joinpath(*rel.split("/"))
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    return {"path": rel, "sha256": sha256_bytes(data), "size": len(data)}


def write_record(path: Path, rec: Any) -> Path:
    path.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


class CliResult:
    def __init__(self, code: int, out: str, err: str) -> None:
        self.code = code
        self.out = out
        self.err = err

    @property
    def obj(self) -> Any:
        return json.loads(self.out)

    def problem_codes(self) -> set[str]:
        o = self.obj
        if o["schema"] == "tig.error/v0":
            return {p["code"] for p in o["details"].get("problems", [])}
        return {p["code"] for p in o["result"].get("problems", [])}


@pytest.fixture
def run_cli(capsys):
    def _run(*args: str) -> CliResult:
        code = cli.main([str(a) for a in args])
        captured = capsys.readouterr()
        return CliResult(code, captured.out, captured.err)
    return _run


def run_subprocess(*args: str, cwd: str | None = None, timeout: int = 120) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run([sys.executable, "-m", "evidence_core", *[str(a) for a in args]],
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          env=env, cwd=cwd, timeout=timeout)


@pytest.fixture
def fake_measure():
    """Register test.fake_measure (tests only; never registered by default)."""
    register_fake(verifiers.default_registry)
    yield FAKE_NAME
    verifiers.default_registry.unregister(FAKE_NAME)


@pytest.fixture
def git_exe():
    exe = shutil.which("git")
    if not exe:
        pytest.skip("git is not installed")
    return exe


def git(exe: str, cwd: Path, *args: str) -> str:
    cmd = [exe, "-c", "user.name=test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false",
           "-c", "init.defaultBranch=main", "-c", "core.autocrlf=false", *args]
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def make_escape_link(root: Path, outside: Path) -> str | None:
    """Create a link inside `root` that resolves into `outside` (which gets a file `x` of b"outside").

    Returns the artifact path that escapes, or None when no kind of link can be made here.
    """
    outside.mkdir(exist_ok=True)
    (outside / "x").write_bytes(b"outside")
    try:
        os.symlink(outside / "x", root / "link.bin")
        return "link.bin"
    except (OSError, NotImplementedError, AttributeError):
        pass
    try:
        os.symlink(outside, root / "linkdir", target_is_directory=True)
        return "linkdir/x"
    except (OSError, NotImplementedError, AttributeError):
        pass
    if sys.platform == "win32":
        try:
            import _winapi
            _winapi.CreateJunction(str(outside), str(root / "junction"))
            return "junction/x"
        except (ImportError, AttributeError, OSError):
            pass
    return None


# -- test.fake_measure: an independent verifier for tests only (spec section 3.4) ------------------
# It recomputes a metric from the artifact's bytes: the byte count, or the mean of the numbers in a
# CSV file.

FAKE_NAME = "test.fake_measure"

FAKE_PARAMS = {
    "type": "object",
    "additionalProperties": False,
    "required": ["artifact", "measure", "metric"],
    "properties": {
        "artifact": {"type": "string", "format": "tig-relpath"},
        "measure": {"enum": ["byte_count", "csv_mean"]},
        "metric": {"type": "string", "minLength": 1},
    },
}


def fake_measure_fn(params: Mapping[str, Any], resolve_artifact) -> dict[str, Any]:
    path = resolve_artifact(params["artifact"])
    with open(path, "rb") as fh:
        data = fh.read()
    if params["measure"] == "byte_count":
        return {params["metric"]: len(data)}
    values = []
    for line in data.decode("utf-8").splitlines():
        for cell in line.split(","):
            cell = cell.strip()
            if cell:
                try:
                    values.append(float(cell))
                except ValueError:
                    raise VerifierError(f"not a number in CSV: {cell!r}") from None
    if not values:
        raise VerifierError("CSV has no numbers")
    return {params["metric"]: sum(values) / len(values)}


def register_fake(registry: Registry) -> None:
    """Register test.fake_measure (tests only; never registered by the package)."""
    registry.register(FAKE_NAME, FAKE_PARAMS, fake_measure_fn, independence="independent", replace=True)


# Records that each violate exactly one of rules R1-R4 (used by the acceptance and schema tests).
RULE_CASES = {
    "R1_live_missing": ({"status": "production", "evidence_label": "PLAYED", "device": {"class": "physical"},
                         "artifacts": None}, {"R1"}),
    "R1_label": ({"status": "production", "evidence_label": "FORCED", "device": {"class": "physical"},
                  "live": {"build_id": "b1", "source": "analytics", "window_start": "2026-12-01T00:00:00Z",
                           "window_end": "2026-12-02T00:00:00Z"}}, {"R1"}),
    "R1_device": ({"status": "production", "evidence_label": "PLAYED", "device": {"class": "ci"},
                   "live": {"build_id": "b1", "source": "analytics", "window_start": "2026-12-01T00:00:00Z",
                            "window_end": "2026-12-02T00:00:00Z"}}, {"R1"}),
    "R2": ({"status": "verified", "evidence_label": "PLAYED", "device": {"class": "physical"}}, {"R2"}),
    "R3_label": ({"evidence_label": "EMULATOR", "device": {"class": "physical"}}, {"R3"}),
    "R3_device": ({"evidence_label": "SIMULATED", "device": {"class": "emulator"}}, {"R3"}),
    "R4": ({"status": "verified", "evidence_label": "NOT_TESTED",
            "receipts": [{"kind": "test-run", "tool": "pytest", "argv": ["pytest"], "exit_code": 0,
                          "started": "2026-12-16T10:00:00Z", "ended": "2026-12-16T10:00:05Z"}]}, {"R4"}),
}
