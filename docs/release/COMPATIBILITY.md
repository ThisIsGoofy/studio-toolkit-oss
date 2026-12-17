# Compatibility (0.1.0-beta)

"Tested" means we ran it on 2026-12-16. "Declared" means the package metadata allows it but we did
not run it. Everything else is untested.

| Item | Tested | Declared / expected | Not tested |
|---|---|---|---|
| Operating system | Windows 11 (10.0.26300, x64), one machine | Windows (GitHub Actions `windows-latest`, every push) | macOS, Linux: not supported; CI runs them on manual dispatch and found failures (KNOWN_LIMITATIONS) |
| Python | 3.12.16 (local); 3.13 (GitHub Actions, Windows) | `>= 3.12` in every `pyproject.toml` | 3.10 and 3.11 are not supported: CI on 3.10 found 3.12-only syntax and a crash on exit |
| numpy | 2.5.5 | `>= 1.24` (media-core, asset-readiness); unpinned (tweentrace analyzer) | numpy 1.x |
| pytest | 9.2.0 | `>= 8` (test extras) | - |
| setuptools (build only) | fetched by the real install test | `>= 78.1.1` | offline builds |
| ffmpeg / ffprobe | 9.0.2 "essentials" Windows build | ffmpeg 6 or newer INFERRED (needs `-fps_mode`, `setts`, `showinfo=checksum=0`) | other versions and builds |
| Lune | 0.10.5 (reflection database 0.728.0.7280895) | 0.10.x | other versions |
| Roblox Studio | 0.751.0.7511587 (desktop, Windows 11): TweenTrace, CameraLease, Motion Specs kits | - | Studio on macOS; the device emulator; any physical phone or tablet; the Roblox client outside Studio |
| bash (skills) | Git Bash on Windows | bash/zsh on macOS and Linux | Windows PowerShell 5.1 is **not supported** for skill command sequences |
| MCP clients (video-mcp) | the repository's own test client and a scratch client over stdio | Claude Code (`.mcp.json`, `claude mcp add`), Codex (`config.toml`): set-up documented from their docs | a full session inside Claude Code or Codex was not recorded as evidence |
| Install tools | pip (editable) in the dev venv; uv 0.13.7 in the real install test | pip >= 21.3 for editable PEP 660 installs (INFERRED) | conda, pipx |

## Runtime passes per Roblox kit

| Kit | Offline (Lune fake engine) | Desktop Studio 0.751 | Emulator | Physical device |
|---|---|---|---|---|
| TweenTrace | passes | final (third) run: 32 PASS / 10 FAIL / 1 INCOMPLETE / 1 NO_DATA of 44, criteria unchanged; the 10 FAILs are one-pixel misses against the 0.5 px rule (owner decision pending); runs 1 and 2: 3 and 5 PASS | not run | not run |
| CameraLease | passes | kit 0.3.0: 18 / 18 (parser `partial`: log file unauthenticated by design); kit 0.2.0: 10 / 11 (respawn defect, fixed) | not run | not run |
| Motion Specs check kit | passes | 6 / 6 after the chain fix (first run 4 / 6 found the defect) | not run | not run |
| Asset Readiness import experiments | (16 boundary assets + manifest generated) | not run (postponed by the owner) | - | - |

Licence: MIT (see `LICENSE` at the repository root) and `THIRD_PARTY_NOTICES.md`.
