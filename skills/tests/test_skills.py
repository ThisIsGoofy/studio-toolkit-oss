"""Required tests for the studio skills (specs/studio-skills.md section 3) plus content checks."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import warnings

import pytest

import skillcheck as sc

SKILLS = sc.skill_dirs()
IDS = [s.name for s in SKILLS]
EXPECTED = {"measure-ui-motion", "verify-camera-restoration", "inspect-place-before-merge",
            "media-qc-before-publish", "asset-import-preflight", "independent-review"}
LABELS = {"PLAYED", "SIMULATED", "FORCED", "DEV_UNLOCK", "EMULATOR", "NOT_TESTED"}
CHOICES = {"--label": LABELS, "--device-class": {"desktop", "emulator", "physical", "ci", "none"},
           "--kind": {"measurement", "test-run", "observation", "decision", "tool-run"},
           "--status": {"experimental", "verified", "production", "outdated"}}


def test_all_six_skills_present():
    assert set(IDS) == EXPECTED


@pytest.mark.parametrize("skill", SKILLS, ids=IDS)
def test_frontmatter_valid(skill):
    assert sc.frontmatter_problems(skill) == []


@pytest.mark.parametrize("skill", SKILLS, ids=IDS)
def test_size_limits(skill):
    size = (skill / "SKILL.md").stat().st_size
    assert size <= sc.SIZE_LIMIT, f"{skill.name}/SKILL.md is {size} bytes (limit {sc.SIZE_LIMIT})"


@pytest.mark.parametrize("skill", SKILLS, ids=IDS)
def test_commands_exist(skill):
    refs = sc.check_skill(skill)
    assert refs, "no command references found: the parser or the skill is broken"
    errors = [f"{r.kind} {r.target}: {r.detail}  <- {r.line[:100]}" for r in refs if r.status == "error"]
    assert not errors, "\n".join(errors)
    kinds = {r.kind for r in refs}
    assert "entry-point" in kinds or "module" in kinds, "the skill calls none of this repository's tools"
    assert any(r.target == "tig-evidence" for r in refs), "the skill never shows how to record evidence"
    for r in refs:
        if r.status == "pending":
            warnings.warn(f"PENDING dependency in {skill.name}: {r.target} ({r.detail})")


def test_pending_dependencies_are_listed():
    """Pending references are reported, never skipped silently; strict mode makes them fail."""
    pending = [r for s in SKILLS for r in sc.check_skill(s) if r.status == "pending"]
    report = sorted({(r.skill, r.target) for r in pending})
    print("pending dependencies:", report)
    for r in pending:
        assert r.target.split(".")[0] in sc.PENDING
        assert sc.PENDING[r.target.split(".")[0]]["marker"] in r.context
    assert {t for _, t in report} <= set(sc.PENDING), "a pending reference is not in the PENDING list"
    if os.environ.get("TIG_SKILLS_STRICT_PENDING") == "1":
        assert not report, f"strict mode: pending dependencies are failures: {report}"


def test_pending_list_is_current():
    """When a pending package lands, its entry must be removed so the reference is checked hard."""
    landed = [m for m in sc.PENDING if sc.module_dir(m) is not None]
    assert not landed, f"{landed} now exist in the repository: delete them from skillcheck.PENDING"


def test_no_machine_paths_or_secrets():
    hits = []
    for p in sc.scannable_files():
        for h in sc.scan_text(p.read_text(encoding="utf-8", errors="replace")):
            hits.append(f"{p.relative_to(sc.SKILLS_DIR)}: {h}")
    assert not hits, "\n".join(hits)


@pytest.mark.slow
@pytest.mark.parametrize("skill", SKILLS, ids=IDS)
def test_examples_run(skill):
    script = skill / "examples" / "dry_run.py"
    assert script.is_file(), "each skill needs examples/dry_run.py"
    r = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=600, cwd=sc.ROOT)
    out = r.stdout + r.stderr
    if r.returncode == 77:
        pytest.skip(next((ln for ln in out.splitlines() if ln.startswith("SKIP")), "dependency missing"))
    assert r.returncode == 0 and "RESULT: PASSED" in out, out[-3000:]


@pytest.mark.parametrize("skill", SKILLS, ids=IDS)
def test_required_sections(skill):
    text = (skill / "SKILL.md").read_text(encoding="utf-8")
    heads = [h.lower() for h in re.findall(r"^#{2,3} (.+)$", text, re.M)]
    for want in ("what counts as proof", "steps", "failure modes", "out of scope"):
        assert any(h.startswith(want) for h in heads), f"missing section: {want}"
    assert "evidence label" in text.lower() or "--label" in text
    assert "Not proof" in text, "the proof table must say what does NOT count"
    assert "tig-evidence new" in text


@pytest.mark.parametrize("skill", SKILLS, ids=IDS)
def test_evidence_options_are_valid(skill):
    """Every concrete --label/--device-class/--kind/--status value is one the evidence tool accepts."""
    text = (skill / "SKILL.md").read_text(encoding="utf-8")
    bad = []
    for flag, allowed in CHOICES.items():
        for m in re.finditer(rf"{re.escape(flag)}[ =]([A-Za-z<][\w<>-]*)", text):
            v = m.group(1)
            if not v.startswith("<") and v not in allowed:
                bad.append(f"{flag} {v}")
    assert not bad, bad


@pytest.mark.parametrize("skill", SKILLS, ids=IDS)
def test_referenced_paths_exist(skill):
    """Repository files a skill points to (runbooks, specs, scripts) exist."""
    text = (skill / "SKILL.md").read_text(encoding="utf-8")
    missing = []
    for m in re.finditer(r"`([\w./-]+\.(?:md|py|luau|json))`", text):
        p = m.group(1)
        if p.startswith(("out/", "evidence/")):
            continue  # files the steps create
        if "/" in p and not (sc.ROOT / p).exists() and not (skill / p).exists():
            missing.append(p)
    for m in re.finditer(r"\((specs/[\w.-]+\.md)\)", text):
        if not (sc.ROOT / m.group(1)).exists():
            missing.append(m.group(1))
    assert not missing, missing


def test_independent_review_states_same_provider_rule():
    text = (sc.SKILLS_DIR / "independent-review" / "SKILL.md").read_text(encoding="utf-8")
    assert "A same-provider review is not a cross-provider review" in text


def test_media_qc_marks_video_mcp_as_pending_and_taste_human():
    text = (sc.SKILLS_DIR / "media-qc-before-publish" / "SKILL.md").read_text(encoding="utf-8")
    assert "when video-mcp is installed" in text
    assert "python -m media_core" in text
    assert re.search(r"[Tt]aste is never passed by a tool", text)


def test_content_rule_no_music_gambling_occult():
    """Kid-friendly examples: music only ever appears as something never used."""
    for p in sc.scannable_files():
        if p.parent.name == "tests":
            continue
        t = p.read_text(encoding="utf-8", errors="replace").lower()
        for pat in (r"\bcasino", r"(?<!no )\bgambl", r"\bloot ?box", r"(?<!nothing )\boccult", r"\bspells?\b", r"\bwitch"):
            assert not re.search(pat, t), f"{p.name}: {pat}"
        for m in re.finditer(r"music", t):
            window = t[max(0, m.start() - 60): m.end() + 20]
            assert re.search(r"no music|never used|music \(never|not music", window), f"{p.name}: {window!r}"


def test_readme_lists_every_skill():
    text = (sc.SKILLS_DIR / "README.md").read_text(encoding="utf-8")
    for name in IDS:
        assert f"{name}/" in text or f"`{name}`" in text, name
