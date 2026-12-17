# Demos

Reproducible, visual demonstrations of the toolkit, built from original synthetic inputs. Each demo is **one
command** that regenerates everything into its own `out/` folder (git-ignored), checks its own ground truth, and
exits non-zero when a measurement is off by more than a stated tolerance. Each writes an `out/index.html` that opens
offline (no scripts, no network, system fonts only) and is built from the tools' JSON output at run time.
The packages are used only through their public CLIs (`python -m media_core`, `python -m evidence_core`,
`python -m agent_kb`) and video-mcp's MCP stdio interface; the demos put the package sources on `PYTHONPATH`
themselves.

Requirements: Python 3.10+ with numpy; ffmpeg and ffprobe for the media demos (`TIG_FFMPEG` / `TIG_FFPROBE`,
else `PATH`).

## Media, evidence and knowledge demos

| Demo | Command (from the repository root) | Shows |
|---|---|---|
| [Reference vs candidate UI animation](media/reference-animation/README.md) | `python demos/media/reference-animation/run.py` | media-core `motion-events` measures a planted 40 ms late start; contact sheets side by side and a timing chart |
| [Trailer clip: video and audio analysis](media/video-audio-analysis/README.md) | `python demos/media/video-audio-analysis/run.py` | cut, black gap, freeze, flashes, beep onsets, +60 ms A/V offset, quiet vs loud sections, true peak, on a ground-truth timeline |
| [An AI agent claims X](evidence/agent-verification/README.md) | `python demos/evidence/agent-verification/run.py` | tig-evidence: honest record, a 1-byte change (exit 7), an over-claim (exit 7), forged records refused (exit 2), a run-receipt |
| [Knowledge base benchmark](knowledge/retrieval-benchmark/README.md) | `python demos/knowledge/retrieval-benchmark/run.py` | tig-kb lint (planted stale note and broken link), bench recall@k / MRR / nDCG, install/uninstall byte round trip |

Tests: `python -m pytest demos/tests/test_demos_media.py -q` runs every demo and asserts exit 0 (the two media
demos are marked `slow` and skip when ffmpeg is missing). Shared helpers: `demos/common/`.

## Roblox demos

Five offline Roblox demos (inspection, camera conflict, motion conformance, asset validation, studio skills):
see [roblox/README.md](roblox/README.md). They need Lune (`TIG_LUNE`); none opens Roblox Studio, and their results
are offline results, not engine measurements.
