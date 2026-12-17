# Studio skills (v0, private pre-release)

Agent skills that turn game-development claims ("the panel opens smoothly", "the camera comes
back", "the trailer is ready") into **tool-backed evidence records**. Each skill calls this
repository's tools, says what counts as proof and what does not, names the evidence labels to use,
lists its failure modes and what it does not cover, and ends with a `tig-evidence new` record (or
says why one cannot be made). Spec: `specs/studio-skills.md`. Status: an internal stream report (not published).

## The six skills

| Skill | What it does | Use it when | Needs | Status |
|---|---|---|---|---|
| [`measure-ui-motion`](measure-ui-motion/SKILL.md) | Measures a UI motion against its motion spec with TweenTrace and `tig-motion conform`; reports numbers and the device class | a UI animation is called correct, smooth or fixed; a motion token changes | Lune, numpy; Roblox Studio for a real recording | dry run passes; Studio steps inherit TweenTrace (Experimental) |
| [`verify-camera-restoration`](verify-camera-restoration/SKILL.md) | Proves the camera comes back on every end path with the CameraLease offline suite and runtime kit matrix | camera code changes; a cutscene or boss intro is called done | Lune; Roblox Studio for the runtime kit | dry run passes; runtime kit Verified in Studio desktop (one run) |
| [`inspect-place-before-merge`](inspect-place-before-merge/SKILL.md) | Compares a base and head place or model with the Roblox Inspector; flags heavy content and unexpected asset ids | a branch changes a `.rbxl`/`.rbxm`; before accepting a saved place from another agent | Lune | dry run passes (offline by design) |
| [`media-qc-before-publish`](media-qc-before-publish/SKILL.md) | Technical QC of a trailer or clip: loudness, true peak, integrity, A/V offset, black, frozen and silent segments | a video is about to be uploaded or shared | ffmpeg and ffprobe, numpy | dry run passes |
| [`asset-import-preflight`](asset-import-preflight/SKILL.md) | Checks meshes and textures against documented Roblox import limits, with each limit's label (REPORTED, INFERRED) | a new or regenerated asset arrives; before a Studio import or upload | numpy only (runs through `tig.py`) | dry run passes; rules Experimental until import experiments run |
| [`independent-review`](independent-review/SKILL.md) | Builds a spec-and-diff packet for another reviewer, requires a reproduction per defect, reruns each under a receipt | before a merge; "can someone check this" | git | dry run passes |

Every skill ends with a `tig-evidence new` record, or says why one cannot be made. "Dry run
passes" means `examples/dry_run.py` ran the SKILL.md's bash blocks literally on generated fixtures
(2026-12-16, Windows 11, Git Bash): all six printed `RESULT: PASSED` with exit 0 from a folder
outside the checkout.

## Install a skill (one line each)

Run from **your project's root**, in bash, with `TIG_TOOLKIT` set to this checkout. Replace
`<skill>` with a name from the table. For Claude Code, the same folder can also go into your personal skills
folder instead of the project's.

| Agent | Install | Then |
|---|---|---|
| Claude Code | `mkdir -p .claude/skills && cp -r "$TIG_TOOLKIT/skills/<skill>" .claude/skills/` | Claude Code sets `CLAUDE_SKILL_DIR` itself; put `"env": {"TIG_TOOLKIT": "..."}` in `.claude/settings.json` |
| Codex | `mkdir -p .agents/skills && cp -r "$TIG_TOOLKIT/skills/<skill>" .agents/skills/` | add the `AGENTS.md` snippet below (Codex does not set `CLAUDE_SKILL_DIR`) |
| All six | `for s in "$TIG_TOOLKIT"/skills/*/; do [ -f "$s/SKILL.md" ] && cp -r "$s" .claude/skills/; done` | use `.agents/skills/` for Codex |

Check an install without an agent (the same commands the tests run):

```bash
python "$TIG_TOOLKIT/skills/asset-import-preflight/examples/dry_run.py"   # RESULT: PASSED, exit 0
python "$TIG_TOOLKIT/skills/tests/skillcheck.py"                          # every command reference resolved
```

A worked example (the skill's own steps on a real file in a project outside the checkout) is in
[docs/QUICKSTARTS.md](../docs/QUICKSTARTS.md#10-studio-skills).

Every folder holds `SKILL.md` (Agent Skills format: front matter `name` and `description` only,
at most 6 KB), `scripts/` (small standard-library helpers the steps call) and
`examples/dry_run.py` (an offline dry run on generated fixtures).

## Using them

Two variables make the commands work from any project, not only from this repository:

| Variable | What it names | Who sets it |
|---|---|---|
| `CLAUDE_SKILL_DIR` | the skill's own folder; its helpers are `"${CLAUDE_SKILL_DIR}/scripts/..."` | Claude Code, for the skill it runs |
| `TIG_TOOLKIT` | this toolkit checkout (the folder holding `tig.py`); toolkit files are `"$TIG_TOOLKIT/..."` | you, once: `export TIG_TOOLKIT=/path/to/toolkit` (bash), or `"env": {"TIG_TOOLKIT": "..."}` in the project's `.claude/settings.json` |

- **Claude Code:** copy (or link) a skill folder to the project's `.claude/skills/<name>/` or
  the personal skills folder. Commands run from **your project's root**: outputs go to its
  `out/<run>/`, scripts and toolkit files are found through the two variables above.
- **Codex:** copy the skill folder to the project's `.agents/skills/<name>/`. Codex reads the
  SKILL.md but does not set `CLAUDE_SKILL_DIR`, so tell it where the skills are in the project's
  `AGENTS.md`:

  ```text
  ## Studio skills
  Skills live in .agents/skills/<name>/SKILL.md; read the matching one before the task.
  Before running a skill's commands in bash: export CLAUDE_SKILL_DIR="$PWD/.agents/skills/<name>"
  and export TIG_TOOLKIT=/path/to/toolkit (the folder holding tig.py).
  ```
- **Nothing to install:** `python "$TIG_TOOLKIT/tig.py" <tool> ...` runs any toolkit command
  from source (tools: `media`, `evidence`, `kb`, `motion`, `asset`, `tweentrace`, `video-mcp`;
  `python tig.py --list`), with a Python that has numpy. `asset-import-preflight` is written that
  way and its dry run proves it: a copy in a throwaway project, no `tig-*` command installed.
- **Or install the tools** once, one `-e` per path (`pip install -e a b` installs only `a` as
  editable): `pip install -e "$TIG_TOOLKIT/python/evidence" -e "$TIG_TOOLKIT/python/motion-specs" -e "$TIG_TOOLKIT/python/media-core" -e "$TIG_TOOLKIT/python/asset-readiness"`.
  `tig-evidence new ...` and `python "$TIG_TOOLKIT/tig.py" evidence new ...` are the same command.
- Lune is called as `"${TIG_LUNE:-lune}"` (the `TIG_LUNE` binary, else `lune` on `PATH`): the
  Roblox Inspector and the Luau kits need it. ffmpeg and ffprobe (`TIG_FFMPEG`, `TIG_FFPROBE`
  or `PATH`) are needed for media.
- **Shell:** run the command sequences in bash (e.g. Git Bash on Windows, or bash/zsh on macOS
  and Linux). Windows PowerShell 5.1 is not a supported shell for them: its `>` writes UTF-16,
  and `$PWD`, `"${TIG_LUNE:-lune}"` and `( cd ... && ... )` subshells mean something else there.
- Every step that writes a file writes under `out/<run>/` of the folder you run from, and the
  step that first needs the folder makes it with `mkdir -p`. `<run>` is a name you choose per run.
- Placeholders like `<studio|emulator|device|offline>` list the allowed values: the operator
  picks one for each run. Labels and device classes are never fixed in a skill (an offline file
  check is always `SIMULATED`, and the skill says why).

## Honesty rules shared by every skill

- A hash proves which file it is, not that the claim is true: `tig-evidence verify` exits 3 with
  `claim_verified: null` unless a registered independent verifier re-measured the claim (none is
  registered for media, motion or camera results yet).
- Labels: `PLAYED` (Studio Play or a real device), `EMULATOR` (Studio device emulator, with
  `--device-class emulator`), `SIMULATED` (offline: fake engine, synthetic data, a file check),
  `NOT_TESTED` (with `--status experimental`). The evidence spec lists `FORCED` and `DEV_UNLOCK`
  without defining them; these skills read them (INFERRED) as a state reached through a forced
  test path or a developer unlock rather than normal play, and none of the steps here needs them.
  Nothing here makes a `production` record.
- `not_measured`, `NO_DATA`, `INCOMPLETE` and `not_inspected` are never reported as passes.
- Taste (feel, framing, fun) is left to a person.
- Kid-friendly examples: sound effects only, no music, no gambling, nothing occult.

## Tests

```bash
python -m pytest skills/tests -q                 # all, including the dry runs (marked slow)
python -m pytest skills/tests -q -m "not slow"   # front matter, sizes, commands, paths only
python skills/tests/skillcheck.py                # every command reference and how it resolved
```

Set `TIG_LUNE`, `TIG_FFMPEG` and `TIG_FFPROBE` (and `TIG_BASH` if bash is not on `PATH`) so the
dry runs run instead of skipping. Each dry run executes its SKILL.md's bash code blocks
**literally**, line by line with the placeholders filled and `CLAUDE_SKILL_DIR` / `TIG_TOOLKIT`
set (`tests/skillrun.py`), so a missing `mkdir -p`, a wrong path or a bad flag fails a test. The
`asset-import-preflight` dry run copies the skill into `.claude/skills/` of a throwaway project
outside the repository and runs it there with no `tig-*` command and nothing on `PYTHONPATH`.
`test_commands_exist` parses every code block and inline command: `tig-*` entry points (from the
packages' `pyproject.toml`), `python "$TIG_TOOLKIT/tig.py" <tool>` (checked as the entry point it
stands for), `python -m` modules, `python <script>.py` (`${CLAUDE_SKILL_DIR}` and `$TIG_TOOLKIT`
resolved) and `"${TIG_LUNE:-lune}" run` scripts must exist; flags are checked against the
`--help` of the subcommand used, and a flag whose help shows a value must get one. The Roblox
Inspector documents `--help --json`, so its subcommands and per-command options are checked
against that; other Lune scripts are checked against their sources (running them could do work).
A bare `lune` and a bare `cd` (outside a `( cd dir && ... )` subshell) are errors, and so is a
path that only works from this repository's root (`skills/...`, `python/...`, `luau/...`,
`lune/...` without one of the two variables) or a `pip install -e a b` line
(`test_dx_portable.py`).
