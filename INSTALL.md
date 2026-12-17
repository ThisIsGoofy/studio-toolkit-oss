# Installing the toolkit (0.1.0-beta)

There are two different ways to run the tools. They are **not** the same thing:

| | A. Run from source (no install) | B. Real install (pip or uv) |
|---|---|---|
| What you run | `python tig.py <tool> ...` from the checkout | `tig-media`, `tig-evidence`, `tig-kb`, `tig-motion`, `tig-asset`, `tig-tweentrace`, `video-mcp` |
| Network | none, if the prerequisites below are already on the machine | **needed** (the build backend, setuptools >= 78.1.1, and numpy are downloaded unless already cached) |
| Dependency-free? | **No.** It installs nothing, but it needs Python >= 3.12, numpy (for media, asset, tweentrace and motion `conform`), and ffmpeg/ffprobe or Lune for the tools that use them, **already present** | No: it downloads what is missing |
| Checked | 2026-12-16, fresh clone, Windows 11: all 7 launcher targets `--help` exit 0; a missing input exits 2 | 2026-12-16, fresh clone and fresh venv (uv 0.13.7, Python 3.12.16), Windows 11: install exit 0, console scripts created, real commands on real inputs, uninstall removed every script |

**Offline installation is not supported.** Without network access, `pip install` cannot fetch the
build backend unless it is already in your pip/uv cache.

Only Windows 11 has been tested. The macOS and Linux commands below are written from the same
steps and are **untested**.

## Prerequisites

| Need | For | How to check |
|---|---|---|
| Python >= 3.12 (3.12.16 tested) | every Python tool | `python --version` (Windows) / `python3 --version` |
| numpy (2.5.5 tested) | media, asset, tweentrace, motion `conform`, video-mcp's media child | `python -c "import numpy; print(numpy.__version__)"` |
| ffmpeg + ffprobe (9.0.2 tested; not bundled) | media, video-mcp, media demos | `ffmpeg -version` |
| Lune 0.10.5 (not bundled) | Roblox Inspector, Luau tests, place builders | `lune --version` |
| git | evidence build identity (optional), development | `git --version` |
| bash | Studio Skills commands and dry runs (Git Bash on Windows) | `bash --version` |
| Roblox Studio | only the attended Studio kits | - |

Tools that are not on `PATH` can be named with environment variables (`TIG_FFMPEG`, `TIG_FFPROBE`,
`TIG_LUNE`, ...; table in [Environment variables](#environment-variables) below).

## A. Run from source with preinstalled dependencies (no install)

Windows PowerShell:

```powershell
git clone <repository-url> studio-toolkit
cd studio-toolkit
python --version                                  # 3.12 or newer
python -c "import numpy"                          # must succeed for media/asset/tweentrace
$env:TIG_FFMPEG  = "C:\tools\ffmpeg\bin\ffmpeg.exe"     # only if not on PATH
$env:TIG_FFPROBE = "C:\tools\ffmpeg\bin\ffprobe.exe"
$env:TIG_LUNE    = "C:\tools\lune.exe"
python tig.py --list
python tig.py media probe C:\path\to\clip.mp4
```

macOS / Linux (bash or zsh; untested):

```bash
git clone <repository-url> studio-toolkit
cd studio-toolkit
python3 --version && python3 -c "import numpy"
export TIG_FFMPEG=/usr/local/bin/ffmpeg TIG_FFPROBE=/usr/local/bin/ffprobe TIG_LUNE=$HOME/.rokit/bin/lune
python3 tig.py --list
python3 tig.py media probe /path/to/clip.mp4
```

`tig.py` uses only the standard library, puts the tool's source folders on `sys.path`, and passes
arguments and exit codes through unchanged. Lune tools are run directly:
`lune run lune/roblox-inspector/inspect.luau stats place.rbxl`.

## B. Real install (network needed)

Use a virtual environment. One `-e` per package (`pip install -e a b` would install only `a` as
editable).

Windows PowerShell:

```powershell
cd studio-toolkit
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e python/media-core -e python/evidence -e python/agent-kb `
  -e python/motion-specs -e python/asset-readiness -e python/video-mcp `
  -e luau/tweentrace/analyzer
tig-media --help
```

macOS / Linux (untested):

```bash
cd studio-toolkit
python3 -m venv .venv && . .venv/bin/activate
python -m pip install -e python/media-core -e python/evidence -e python/agent-kb \
  -e python/motion-specs -e python/asset-readiness -e python/video-mcp \
  -e luau/tweentrace/analyzer
tig-media --help
```

With uv (the tested route; uv itself must already be installed): `uv venv` then
`uv pip install -e python/media-core -e python/evidence ...` with the same package list, plus
`pytest` if you want to run the tests. The real install test installed the six `python/*` packages
(the TweenTrace analyzer was not part of it).

## Environment variables

Every variable below was checked against the code on 2026-12-16.

| Variable | Used by | Meaning |
|---|---|---|
| `TIG_FFMPEG`, `TIG_FFPROBE` | media-core, video-mcp, media demos and tests | ffmpeg / ffprobe executables (after `--ffmpeg` / `--ffprobe`, before `PATH`) |
| `TIG_LUNE` | Luau test suites, place builders, inspector tests, skills (`"${TIG_LUNE:-lune}"`), Roblox demos, TweenTrace launchers | the Lune executable; Lune tests that need it skip with a reason when unset |
| `TIG_PYTHON` | TweenTrace launchers (`launch.ps1`, `launch.sh`) | the Python (with numpy) that runs the analyzer |
| `TIG_STUDIO` | `luau/tweentrace/launch.ps1` | `RobloxStudioBeta.exe`; otherwise the newest installed version is used |
| `TIG_GIT` | evidence | the git executable (after `--git`, before `PATH`) |
| `TIG_TWEENTRACE_ANALYZER` | motion-specs `conform` | folder holding the TweenTrace analyzer, if it is not installed |
| `VIDEO_MCP_MEDIA_CORE_PATH` | video-mcp (set by `tig.py` when unset) | folder put first on the Media Core child's `PYTHONPATH` |
| `TIG_TOOLKIT` | skills, the quick starts | this checkout (the folder holding `tig.py`) |
| `TIG_BASH` | skills dry runs and tests | bash executable when not on `PATH` |
| `TIG_DENYLIST` | `tools/scan_staged.py` | the private denylist file (kept outside the repository) |
| `TIG_MEDIA_TEST_DIR` | media-core tests and measurement scripts | keep generated test media in this folder (not removed) |
| `TIG_KEEP_TEST_FILES` | agent-kb and video-mcp tests | `1` keeps their temporary test folders |
| `TIG_SKILLS_STRICT_PENDING` | `skills/tests/test_skills.py` | `1` turns pending skill dependencies into failures |
| `VIDEO_MCP_PERF_DIR` | video-mcp performance measurement | output folder for `tests/perf/measure_qc.py` |

`CLAUDE_SKILL_DIR` is set by Claude Code for the skill it runs (see [skills/README.md](skills/README.md)).

## Uninstall and cleanup

1. **Packages:** `python -m pip uninstall tig-media-core tig-evidence tig-kb tig-motion-specs
   tig-asset-readiness tig-video-mcp tweentrace-analyzer` (or `uv pip uninstall ...`), or simply
   delete the virtual environment folder.
2. **Generated test and demo output** inside the checkout is git-ignored (`out/`,
   `tests/**/_generated/`, `demos/**/out/`). Preview, then remove **every ignored file**:

   ```bash
   git clean -ndX      # dry run: lists what would be deleted
   git clean -fdX      # deletes ignored files and folders
   ```

   Warning: `-X` also deletes ignored things you may want, such as a virtual environment created
   inside the checkout (`.venv*/` is ignored). Check the dry run first.
3. **Test temp folders:** test runs use `tig-agent-kb-tests-*`, `tig-video-mcp-tests-*` and
   `tig-media-core-tests-*` folders in the system temp directory and remove them at the end. They
   are left behind only with `TIG_KEEP_TEST_FILES=1` (agent-kb, video-mcp) or when
   `TIG_MEDIA_TEST_DIR` names your own folder (media-core); delete those by hand.
4. **video-mcp output:** by default it writes to `<first --root>/.video-mcp-out/` **inside your
   media folder**: per-call folders, `describe-ledger.jsonl` and its `.lock`. With `--approvals`
   it also writes `<approvals>.spent.jsonl` and `<approvals>.lock` next to the approvals file.
   Stop the server, then delete the folder (`rm -rf <MEDIA_DIR>/.video-mcp-out`; PowerShell:
   `Remove-Item -Recurse -Force <MEDIA_DIR>\.video-mcp-out`). Delete the ledger, the spend record
   and the approvals file **together** or not at all: a ledger deleted while the spend record still
   names it makes every later describe run fail with `EVIDENCE_TAMPERED` (on purpose).
5. **agent-kb backups:** every `install --apply` / `uninstall --apply` that changes a file keeps
   `<target>.tig-kb-backup-<UTC time>` next to it. `tig-kb uninstall <target> --apply
   --clean-backups` removes the block and this tool's own backups of that target; by hand:
   `rm <target>.tig-kb-backup-*`.
6. **Studio kits:** place files are written under each kit's `out/` folder (ignored); TweenTrace
   `collect` writes its reports where `--out` says. The kits never modify existing games.

Apart from the files described above and short-lived temporary folders (for example evidence
verify's artifact snapshots and `tig-kb doctor`'s empty run folders, removed after use), the tools
write only where you point them (`--out`, the `tig-kb install` target).

Licence: MIT (see `LICENSE` at the repository root) and `THIRD_PARTY_NOTICES.md`.
