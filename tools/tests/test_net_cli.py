"""Network audit: every path-taking CLI in the repository, run in-process on a UNC-looking input
(`\\\\192.0.2.10\\share\\x.ext`, TEST-NET), must refuse it quickly WITHOUT touching it.

The tools/tests/netguard.py guard is installed for these tests: a filesystem call on a network path, a
socket connection or DNS lookup to a non-loopback host, or a subprocess given a network path is blocked
before it reaches the OS and recorded. A case passes when the CLI exits non-zero, nothing was recorded
(no call even reached the guard), and it took under one second.
"""
from __future__ import annotations

import contextlib
import importlib
import importlib.util
import io
import os
import sys
import time
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
import netguard  # noqa: E402

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="UNC paths are network paths on Windows only")

for p in ("python/media-core/src", "python/evidence/src", "python/agent-kb/src", "python/asset-readiness/src",
          "python/motion-specs/src", "python/video-mcp/src", "luau/tweentrace/analyzer"):
    if str(ROOT / p) not in sys.path:
        sys.path.insert(0, str(ROOT / p))

UNC = "\\\\192.0.2.10\\share"


def _script(rel: str):
    path = ROOT / rel
    name = "netcli_" + path.stem
    if name in sys.modules:
        return sys.modules[name]
    sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _entry(target: str):
    if target.endswith(".py"):
        return _script(target).main
    mod, fn = target.split(":")
    return getattr(importlib.import_module(mod), fn)


def u(name: str) -> str:
    return UNC + "\\" + name


CASES: list[tuple[str, str, list[str]]] = []
_MEDIA_EXTRA = {"frames": ["--times", "0.5", "--out", "{tmp}/f"], "sheet": ["--out", "{tmp}/s"],
               "motion-events": ["--region", "0,0,1,1"], "av-offset": ["--visual-times", "1.0"]}
for c in ("probe", "scan", "frames", "sheet", "motion-events"):
    CASES.append((f"tig-media {c}", "media_core.cli:main", [c, u("x.mp4"), "--json", *_MEDIA_EXTRA.get(c, [])]))
for c in ("audio-info", "loudness", "true-peak", "first-sound", "onsets", "av-offset"):
    CASES.append((f"tig-media {c}", "media_core.cli:main", [c, u("x.wav"), "--json", *_MEDIA_EXTRA.get(c, [])]))
CASES.append(("tig-media frames (--out)", "media_core.cli:main",
              ["frames", "{tmp}/x.mp4", "--json", "--times", "0.5", "--out", u("frames")]))
CASES += [
    ("tig-evidence validate", "evidence_core.cli:main", ["--json", "validate", u("r.json")]),
    ("tig-evidence verify (record)", "evidence_core.cli:main", ["--json", "verify", "--root", "{tmp}", u("r.json")]),
    ("tig-evidence verify (root)", "evidence_core.cli:main", ["--json", "verify", "--root", UNC, "{tmp}/r.json"]),
    ("tig-evidence new (root)", "evidence_core.cli:main",
     ["--json", "new", "--claim", "c", "--root", UNC, "--artifact", "a.bin", "--no-git", "--out", "{tmp}/n.json",
      "--label", "NOT_TESTED"]),
    ("tig-kb lint", "agent_kb.cli:main", ["--json", "lint", u("kb")]),
    ("tig-kb install", "agent_kb.cli:main", ["--json", "install", "--kb", "{tmp}", u("AGENTS.md")]),
    ("tig-kb install (kb)", "agent_kb.cli:main", ["--json", "install", "--kb", u("kb"), "{tmp}/AGENTS.md"]),
    ("tig-kb uninstall", "agent_kb.cli:main", ["--json", "uninstall", "--marker", "m", u("AGENTS.md")]),
    ("tig-kb bench (queries)", "agent_kb.cli:main", ["--json", "bench", "--queries", u("q.json"), "{tmp}"]),
    ("tig-kb bench (kb)", "agent_kb.cli:main", ["--json", "bench", "--queries", "{tmp}/q.json", u("kb")]),
    ("tig-kb doctor", "agent_kb.cli:main", ["--json", "doctor", "--agent-cmd", "x", "--questions", "{tmp}/q.json", u("kb")]),
    ("tig-asset check", "asset_readiness.cli:main", ["check", "--json", u("m.glb")]),
    ("tig-asset check (rules)", "asset_readiness.cli:main", ["check", "--json", "--rules", u("r.json"), "{tmp}/m.glb"]),
    ("tig-motion validate", "motion_specs.cli:main", ["validate", "--json", u("a.motion.json")]),
    ("tig-motion compile", "motion_specs.cli:main", ["compile", "--json", "--out", "{tmp}/o", u("a.motion.json")]),
    ("tig-motion conform", "motion_specs.cli:main",
     ["conform", "--json", "--motion", u("a.motion.json"), "--dump", u("d.txt"), u("a.motion.json")]),
    ("tig-motion diff", "motion_specs.cli:main", ["diff", "--json", u("a.motion.json"), u("b.motion.json")]),
    ("tig-tweentrace analyze", "tweentrace_analyzer.cli:main", ["analyze", u("out.txt")]),
    ("tig-tweentrace collect", "tweentrace_analyzer.cli:main",
     ["collect", "--log", u("s.log"), "--out", "{tmp}/tt", "--timeout", "0.2"]),
    ("tig-tweentrace collect (dir)", "tweentrace_analyzer.cli:main",
     ["collect", "--log-dir", u("logs"), "--out", "{tmp}/tt", "--timeout", "0.2"]),
    ("clease-parse", "luau/camera-lease/parser/clease_parse.py", [u("out.txt"), "--json"]),
    ("parse_kit", "luau/motion-specs/kit/parse_kit.py", [u("out.log"), "--json"]),
    ("parse_kit (logs dir)", "luau/motion-specs/kit/parse_kit.py", ["--latest", "--logs-dir", u("logs"), "--json"]),
    ("preflight_summary", "skills/asset-import-preflight/scripts/preflight_summary.py", [u("check.json")]),
    ("check_findings", "skills/independent-review/scripts/check_findings.py",
     ["--packet", u("pk"), "--reviewer-provider", "openai", u("findings.md")]),
    ("review_packet", "skills/independent-review/scripts/review_packet.py",
     ["--spec", u("spec.md"), "--diff", u("x.diff"), "--out", "{tmp}/pk", "--paths", "a", "--author-provider", "openai"]),
    ("place_diff", "skills/inspect-place-before-merge/scripts/place_diff.py",
     ["--base-dir", u("base"), "--head-dir", u("head")]),
    ("motion_summary", "skills/measure-ui-motion/scripts/motion_summary.py",
     ["--dump", u("d.txt"), "--source", "offline", "--label", "SIMULATED", u("c.json")]),
    ("qc_media_core", "skills/media-qc-before-publish/scripts/qc_media_core.py", [u("clip.mp4"), "--out", "{tmp}/qc"]),
    ("matrix_check", "skills/verify-camera-restoration/scripts/matrix_check.py",
     ["--source", "offline", "--label", "SIMULATED", u("m.json")]),
    ("gen_dumps (demo)", "demos/roblox/motion-conformance/gen_dumps.py", [u("s.motion.json"), "--out", "{tmp}/g"]),
]


@pytest.fixture(scope="module", autouse=True)
def guard():
    was = netguard._INSTALLED
    netguard.install()
    yield
    if not was:
        netguard.uninstall()


@pytest.mark.parametrize("label,target,argv", CASES, ids=[c[0] for c in CASES])
def test_cli_refuses_unc_input_without_touching_it(tmp_path, monkeypatch, label, target, argv):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "q.json").write_text("[]", encoding="utf-8")
    (tmp_path / "r.json").write_text("{}", encoding="utf-8")
    (tmp_path / "m.glb").write_bytes(b"glTF")
    args = [a.replace("{tmp}", str(tmp_path)) for a in argv]
    main = _entry(target)
    out, err = io.StringIO(), io.StringIO()
    with netguard.expect() as ex:
        t0 = time.perf_counter()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = main(args)
        except SystemExit as e:
            rc = e.code
        elapsed = time.perf_counter() - t0
    assert ex.seen == [], f"{label} touched a network path: {ex.seen}\n{err.getvalue()[-800:]}"
    assert rc not in (0, None), f"{label} accepted a network path\n{out.getvalue()[-800:]}"
    assert elapsed < 1.0, f"{label} took {elapsed:.2f}s"
    said = (out.getvalue() + err.getvalue()).lower()
    assert "network path" in said, f"{label} failed for another reason:\n{said[-800:]}"
