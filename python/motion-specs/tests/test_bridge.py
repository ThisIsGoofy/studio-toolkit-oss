from __future__ import annotations

import sys

import pytest

from conftest import EXAMPLE


def test_analyzer_found_in_repo(tmp_path):
    from motion_specs.analyzer_bridge import candidate_folders

    found = candidate_folders(env={})
    assert found and (found[0] / "tweentrace_analyzer").is_dir()
    assert candidate_folders(env={}, here=tmp_path / "x" / "y.py") == []
    assert candidate_folders(env={"TIG_TWEENTRACE_ANALYZER": str(tmp_path)}, here=tmp_path / "y.py") == [tmp_path]


def test_conform_dependency_missing(cli, tmp_path, monkeypatch):
    import importlib

    import motion_specs.analyzer_bridge as bridge

    monkeypatch.delitem(sys.modules, "tweentrace_analyzer", raising=False)
    real = importlib.import_module

    def fake_import(name, *a, **k):
        if name == "tweentrace_analyzer":
            raise ImportError("not installed")
        return real(name, *a, **k)

    monkeypatch.setattr(bridge.importlib, "import_module", fake_import)
    monkeypatch.setattr(bridge, "candidate_folders", lambda *a, **k: [])
    dump = tmp_path / "d.json"
    dump.write_text("{}", encoding="utf-8")
    r = cli("conform", EXAMPLE, "--motion", "panel.open", "--dump", dump, "--json")
    assert r.code == 4 and r.json["code"] == "DEPENDENCY_MISSING"


def test_internal_error_reported(cli, monkeypatch):
    import motion_specs.cli as c

    def boom(args):
        raise RuntimeError("synthetic bug")

    monkeypatch.setitem(c.COMMANDS, "validate", boom)
    r = cli("validate", EXAMPLE, "--json")
    assert r.code == 1 and r.json["code"] == "INTERNAL"
    assert "Traceback" in r.err
