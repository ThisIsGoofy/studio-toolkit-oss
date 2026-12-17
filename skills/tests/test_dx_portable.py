"""DX item 4: skills work when their folder is copied into another project's .claude/skills (or a
Codex project's .agents/skills): their own scripts through ${CLAUDE_SKILL_DIR}, the toolkit through
$TIG_TOOLKIT, one -e per pip path, and the no-install launcher `python "$TIG_TOOLKIT/tig.py" <tool>`
checked like the entry point it stands for."""
from __future__ import annotations

import re

import pytest

import skillcheck as sc

SKILLS = sc.skill_dirs()
IDS = [s.name for s in SKILLS]
MOTION = sc.SKILLS_DIR / "measure-ui-motion"
ASSET = sc.SKILLS_DIR / "asset-import-preflight"


def doc(body: str, inline: str = "") -> str:
    return "---\nname: x\ndescription: y\n---\n\n" + inline + "\n\n```bash\n" + body + "\n```\n"


def errs(body: str, skill=MOTION) -> list[str]:
    return [r.detail for r in sc.check_skill(skill, doc(body)) if r.status == "error"]


@pytest.mark.parametrize("skill", SKILLS, ids=IDS)
def test_skill_commands_are_portable(skill):
    assert sc.portability_problems(skill) == []


@pytest.mark.parametrize("body", [
    "python skills/measure-ui-motion/scripts/motion_summary.py c.json",              # repo-root script path
    '"${TIG_LUNE:-lune}" run lune/roblox-inspector/inspect.luau stats x --json',      # repo-root Lune script
    '( cd luau/camera-lease && "${TIG_LUNE:-lune}" run tests/run_all.luau )',         # repo-root cd
    'pip install -e "$TIG_TOOLKIT/python/evidence" "$TIG_TOOLKIT/python/media-core"',  # second path not editable
    "pip install -e python/evidence",                                                 # repo-root package path
    'python "${CLAUDE_SKILL_DIR}/../independent-review/scripts/check_findings.py" f',  # another skill's file
])
def test_non_portable_commands_are_caught(body):
    assert sc.portability_problems(MOTION, doc(body)), body


@pytest.mark.parametrize("body", [
    'python "${CLAUDE_SKILL_DIR}/scripts/motion_summary.py" c.json',
    '"${TIG_LUNE:-lune}" run "$TIG_TOOLKIT/lune/roblox-inspector/inspect.luau" stats x --json',
    '( cd "$TIG_TOOLKIT/luau/camera-lease" && "${TIG_LUNE:-lune}" run tests/run_all.luau ) > out/r/s.txt',
    'pip install -e "$TIG_TOOLKIT/python/evidence" -e "$TIG_TOOLKIT/python/media-core"',
    "tig-evidence verify out/r/x.json --root . --json",
    "python -m media_core loudness <clip.mp4> --json",
    "( cd out/<run>/wt && tig-evidence run-receipt --out r.json -- tig-asset check m.glb --json )",
])
def test_portable_commands_pass(body):
    assert sc.portability_problems(MOTION, doc(body)) == []
    assert not errs(body), errs(body)


def test_variables_resolve_to_the_skill_and_the_toolkit():
    assert sc.expand("${CLAUDE_SKILL_DIR}/scripts/a.py", MOTION) == str(MOTION) + "/scripts/a.py"
    assert sc.expand("$TIG_TOOLKIT/tig.py", MOTION) == str(sc.ROOT) + "/tig.py"
    assert sc.expand("${TIG_TOOLKIT}/x", MOTION) == str(sc.ROOT) + "/x"
    assert sc.expand("out/<run>/x", MOTION) == "out/<run>/x"
    assert errs('python "${CLAUDE_SKILL_DIR}/scripts/no_such.py" x --json'), "a missing skill script is still caught"


# ------------------------------------------------------------------ the tig.py launcher form

def test_launcher_form_is_checked_like_its_entry_point():
    refs = sc.check_skill(MOTION, doc('python "$TIG_TOOLKIT/tig.py" asset check m.glb --json'))
    assert [(r.kind, r.target, r.status) for r in refs] == [("toolkit", "tig-asset", "ok")]
    assert errs('python "$TIG_TOOLKIT/tig.py" asset check m.glb --no-such-flag')
    assert errs('python "$TIG_TOOLKIT/tig.py" evidence frobnicate r.json')
    assert any("no tool" in d for d in errs('python "$TIG_TOOLKIT/tig.py" nope run x'))
    assert errs('python "$TIG_TOOLKIT/tig.py" evidence run-receipt --out r.json -- python "$TIG_TOOLKIT/tig.py" asset check m.glb --nope')


def test_one_skill_runs_without_any_installed_command():
    """asset-import-preflight is the skill whose dry run runs with no tig-* shims and nothing on
    PYTHONPATH (examples/dry_run.py): every toolkit command in it goes through tig.py."""
    text = (ASSET / "SKILL.md").read_text(encoding="utf-8")
    code_lines = [ln for lang, body, _ in sc.code_blocks(text) if lang not in sc.SKIP_LANGS
                  for ln in sc.logical_lines(body) if ln.strip()]
    assert code_lines
    assert not [ln for ln in code_lines if re.search(r"(^|[\s;&|(])tig-[a-z]", ln)], "a tig-* command needs an install"
    assert not [ln for ln in code_lines if "python -m " in ln], "python -m needs an install"
    assert sum('"$TIG_TOOLKIT/tig.py"' in ln for ln in code_lines) >= 4
    dry = (ASSET / "examples" / "dry_run.py").read_text(encoding="utf-8")
    assert "make_env(tmp, shims=False)" in dry and ".claude" in dry
