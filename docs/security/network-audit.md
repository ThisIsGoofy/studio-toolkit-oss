# Network audit: do the offline tools ever reach the network?

Stream `net-audit`, 2026-12-16. Scope: `python/media-core`, `python/evidence`, `python/agent-kb`,
`python/motion-specs`, `python/asset-readiness`, `python/video-mcp`, `luau/tweentrace/analyzer`,
`luau/camera-lease/parser`, `luau/motion-specs/kit/parse_kit.py`, `skills/**/scripts`, `tools/`, `demos/`.

Rule for every test in this audit: no real host is contacted. Network targets are the TEST-NET address
`192.0.2.10` (never routed) or loopback, and every test that could reach the network either blocks the
call before the OS sees it (and fails if it is reached) or uses local files only.

## How it was checked

1. **Static.** Grep of every package for `socket`, `urllib`, `http.client`, `requests`, `httpx`, `ftplib`,
   `smtplib`, `webbrowser`, `ssl`, `asyncio.open_connection`; every `subprocess`/`Popen` call and what it runs
   (`git`, `ffmpeg`/`ffprobe`, `lune`, `taskkill`, the user's own command in `run-receipt` / `doctor`);
   how media inputs are handed to ffmpeg; how every path-taking CLI handles `\\host\share`, `//host/share`,
   `\\?\UNC\...` and mapped network drives; how links (symlinks, junctions) are resolved.
2. **ffmpeg behaviour, measured** (ffmpeg 9.0.2 essentials, local files and loopback only):
   - an input given as `file:<path>` gets ffmpeg's default nested-protocol whitelist `file,crypto,data`:
     an HLS playlist entry `http://127.0.0.1:9/seg.ts` is refused (`Protocol 'http' not on whitelist`,
     0.2 s, no connection);
   - but an HLS playlist entry that is a **path** (absolute, anywhere on the disk) is opened as given
     (`Opening 'C:\...\outside\seg.ts' for reading`, the probe reports `hls`). A UNC entry
     `\\host\share\seg.ts` is opened the same way, through the `file` protocol, which on Windows is an SMB
     connection. The demuxers that read a list of other files are present in this build: `hls`, `dash`, `imf`,
     `concat` (probed from `ffconcat version 1.0`), `sdp` (its rtp/udp opens are stopped by the whitelist),
     `avisynth`. `mov` external data references are off by default (`enable_drefs=0`).
3. **Dynamic, every test suite under a network guard.** `tools/tests/netguard.py` is a pytest plugin
   (tests-only, used with `PYTHONPATH=tools/tests python -m pytest -p netguard`). It blocks and records
   socket `connect`/`connect_ex`/`sendto` and DNS lookups (`getaddrinfo`, `gethostbyname*`) to anything that
   is not loopback (AF_UNIX and the loopback socket pair Windows uses are allowed); filesystem calls
   (`open`, `os.open/stat/lstat/access/listdir/scandir/readlink/...`, `os.path.realpath/exists/isfile/...`,
   `ntpath._getfinalpathname`, `shutil` copies) on network paths; and subprocesses whose command line carries
   a non-loopback URL or a network path. Child Python processes are guarded too
   (`tools/tests/netguard_site/sitecustomize.py`, active only when the plugin sets `NETGUARD_LOG`), and report
   into the same log. The run fails if anything was recorded (`NETGUARD_STRICT=0` to only report). Its own
   tests: `tools/tests/test_netguard.py` (a connect to `192.0.2.10:445` with a 5 s timeout is refused in
   under 1 s with the guard's error, i.e. before the OS call).
4. **Every CLI on a UNC input.** `tools/tests/test_net_cli.py` runs 43 command lines in-process (all
   subcommands of `tig-media`, `tig-evidence`, `tig-kb`, `tig-asset`, `tig-motion`, `tig-tweentrace`,
   `clease-parse`, `parse_kit.py`, the seven skills scripts and the `gen_dumps.py` demo generator) with
   `\\192.0.2.10\share\x.ext` as an input, a root, a rules/queries file, a log folder or an output folder,
   under the guard. A case passes when the CLI exits non-zero saying the network path is refused, nothing
   was recorded (no call reached the guard), and it took under 1 s.

## Findings (all reproduced on HEAD `aeabecb`, then fixed)

| # | Where | Finding | Reproduction on HEAD |
|---|---|---|---|
| N1 | `video-mcp` `paths.Sandbox.input_file` | A symlink or junction **inside** a root pointing at `\\host\share` was resolved by `os.path.realpath` (one SMB attempt, possibly NTLM credentials) before the outside-roots refusal. Mapped network drives (`Z:\...`) were not recognised at all. | `test_net_audit.py::test_link_inside_root_to_unc_is_refused_before_realpath` fails on HEAD: realpath is called on the path through the link. |
| N2 | `media-core` (all commands), `video-mcp` (all tools) | An HLS playlist (also DASH manifest, IMF composition, ffconcat, SDP, AviSynth/VapourSynth script) inside an allowed folder makes ffmpeg/ffprobe open the files it lists, anywhere: a UNC entry is an SMB connection, a local absolute entry escapes video-mcp's roots. | HEAD `tig-media probe in\abs.m3u8 --json`: `status: ok`, format `hls`, the segment outside the folder was read; HEAD video-mcp `open_input('abs.m3u8')` accepted it. |
| N3 | Every path-taking CLI except video-mcp | A UNC (or mapped-drive) input/root/rules/queries/log/output path was `stat`ed or opened directly, which on Windows contacts the host. | `test_net_cli.py` on HEAD: 37 of 42 cases (the original set) touched `\\192.0.2.10\share\...` (blocked by the guard); the other 5 failed earlier for unrelated reasons (missing arguments in the HEAD form, a non-argv `main`). |
| N4 | `evidence` `paths.resolve_root/resolve_under_root`; `asset-readiness` `safepath.resolve_inside` | Same as N1 for the evidence root / record artifacts and for file references inside an asset (glTF `uri`, OBJ `mtllib`, MTL maps): a link under the folder to a share was followed by `realpath`. | New `test_net_audit.py` in both packages fail on HEAD (realpath through the fake link). |
| N5 | `tools/scan_staged.py` (`--all` and staged mode) | In a partial clone, `git cat-file --batch` on an index blob git does not have runs `git fetch origin` (network when origin is remote). | `tools/tests/test_net_git.py::test_scan_staged_all_never_lazy_fetches` fails on HEAD: GIT_TRACE shows `git fetch origin --filter=blob:none --stdin` (origin pointed at a missing local folder, so nothing left the machine). |

No other network initiation was found. Static results per package:

- **media-core:** no network modules; ffmpeg/ffprobe get `file:<path>` (default whitelist `file,crypto,data`)
  plus N2/N3 fixes. Writes PNG/JSON locally.
- **evidence:** no network modules. `git` only `rev-parse`, `describe`, `status` with `core.fsmonitor=false`
  (now also `GIT_NO_LAZY_FETCH=1`). `run-receipt` runs the user's own command (by design, documented).
- **agent-kb:** no network modules (`urllib.parse.unquote` only). Link targets in notes are never opened; the
  KB walk does not follow links. `doctor`/`bench --engine command` run the user's agent command (by design).
- **motion-specs, tweentrace analyzer, camera-lease parser, parse_kit:** no network modules, no subprocess
  except the Lune test harness. Only local files (plus N3).
- **asset-readiness:** no network modules; `data:` URIs decoded in memory; references with a scheme,
  absolute, UNC or `..` were already refused before any filesystem call (plus N4).
- **video-mcp:** the one network feature, `describe_frames`, is **opt-in** (disabled unless both
  `--model-url` and `--model-name` are given) and **loopback-only**: the URL host must be an IP literal that
  is loopback, or `localhost` resolving only to loopback (`getaddrinfo` on `localhost`, never on another
  name); it is checked at start-up and again before each call, the connection goes to the checked IP literal
  with `http.client` (no proxy, no redirects), credentials in the URL are refused. Its tests run with a local
  fake model on `127.0.0.1`; under the guard, `http://example.com/v1` is refused without a DNS lookup.
- **skills scripts, demos:** no network modules; `git status` (review_packet, now `GIT_NO_LAZY_FETCH=1`),
  `lune`, `ffmpeg -f lavfi` (synthetic sources), `python -m <package>`. `check_findings.py` flags network
  commands (`curl`, `wget`, `Invoke-WebRequest`...) in review text; it does not run them.
- **tools/:** `git` only (N5).

Dynamic results (every suite under `-p netguard`, before and after the fixes): **0 network attempts**
in every suite. The only records in the first run were the guard's own false positives (a loopback model URL
on a child's command line, `os.symlink`'s stored target, and a test that deliberately starts video-mcp with
`--model-url http://example.com`, `file:///C:/...` clone URLs): the guard was corrected (loopback and local `file://` URLs allowed, only the link's own path
checked for `symlink`, Python children checked inside the child). The per-suite numbers are in
an internal stream report (not published).

## Fixes

- **N1 (video-mcp `paths.py`).** `check_links(candidate, allowed)` walks the path one component at a time
  with `os.lstat` (never following a link); for each symlink or name-surrogate reparse point (junction,
  `st_reparse_tag & 0x20000000`) it reads the stored target with `os.readlink` (substitute name:
  `\\?\UNC\h\s` -> `\\h\s`, `\??\UNC\...`, `\\?\C:\...` -> `C:\...`), refuses it when it is on a network
  location not configured as a root (`reason: network_link`), refuses other device forms
  (`\\?\Volume{...}`, `\\?\GLOBALROOT\Device\Mup\...`: `device_link`), unreadable links and loops (40 hops),
  and otherwise follows the target as a string (relative targets lexically, as Windows does). Only then is
  `realpath` called. `network_key()` also recognises mapped network drives (`GetDriveTypeW == DRIVE_REMOTE`),
  both for direct inputs and link targets; a root on such a drive or share keeps that location allowed.
- **N2.** Before ffmpeg runs, the input's first 5,000,000 bytes (ffmpeg's default probesize) and its
  extension are checked; an HLS/DASH/IMF/concat/SDP/AviSynth/VapourSynth input is refused with
  `INPUT_UNSUPPORTED` (`reason: reference_format`, `format`): media-core `_contracts.check_input_file`
  (all commands), video-mcp `Sandbox.open_input` (all tools; read through the held descriptor, then rewound).
- **N3.** Every CLI checks all parsed command-line values before any filesystem call and refuses a network
  path with its existing `ARGUMENT_INVALID` code and exit 2 (video-mcp keeps its `OUTPUT_UNSAFE` refusal):
  `<package>/_netpath.py` (`network_arg`) in media-core, evidence, agent-kb, asset-readiness, motion-specs,
  the tweentrace analyzer; an inline `_network_arg` in `clease_parse.py`, `parse_kit.py`, the seven skills
  scripts and `gen_dumps.py`. media-core's `check_input_file` also refuses one directly.
- **N4.** `link_problem()` (same walk, no network location allowed) in `evidence_core/_netpath.py` and
  `asset_readiness/_netpath.py`, called before `realpath` in `resolve_root`, `resolve_under_root` and
  `resolve_inside`.
- **N5.** `GIT_NO_LAZY_FETCH=1` in the environment of every git call in `tools/scan_staged.py`,
  `tools/check_provenance.py`, `evidence_core/buildinfo.py` and `skills/independent-review/scripts/review_packet.py`.
  A missing blob is now reported by scan_staged as `unreadable` (never skipped), not fetched.

CI: `.github/workflows/ci.yml` step "network guard (opt-in)" reruns every suite with `-p netguard`
(repository variable `NETGUARD=1`, or a manual `workflow_dispatch` run). It is opt-in because it doubles the
test time.

## Remaining limitations (honest)

- **Race between the walk and `realpath`.** A link swapped in after `check_links`/`link_problem` and before
  `realpath` is followed (one SMB attempt). video-mcp still checks the opened handle's final path afterwards,
  so the file is refused, but the attempt has happened. Closing this fully needs opening each component with
  `FILE_FLAG_OPEN_REPARSE_POINT` handle by handle, which the tools do not do.
- **No real UNC symlink in the tests on this PC.** Creating a symlink needs the symlink privilege or
  Developer Mode, which this account does not have (`WinError 1314`); junctions cannot target UNC paths. The
  walk is therefore tested with a fake `lstat`/`readlink` (symlink and junction shapes, all target forms), with
  a real local junction (still works / still outside-roots), and `test_real_symlink_to_unc_if_the_os_allows_creating_it`
  runs only where the privilege exists (skipped here).
- **Links in a path given directly on the command line** to media-core, agent-kb, motion-specs, the tweentrace
  analyzer, the parsers and the skills scripts are not walked: only the string is checked (N3). The user (or
  agent) chose that path; video-mcp, evidence roots/artifacts and asset references, where the folder content
  is untrusted, are walked.
- **Mapped network drives** are recognised by `GetDriveTypeW`; a `subst` drive or a DOS device name mapped
  to `\Device\Mup` by other means, a volume mount point onto a network volume, and cloud-sync
  placeholders (whose provider downloads the file when it is opened) are not detected.
- **POSIX:** a leading `//` is a local path and NFS/SMB mounts look like local folders; nothing is refused
  there, and the guard's path checks are Windows-only (its socket and DNS checks work everywhere).
- **The guard sees Python only.** ffmpeg, Lune and git are checked by their command line (and git by
  `GIT_TRACE` in `test_net_git.py`); a child started with an explicit `env=` that drops `PYTHONPATH` is not
  guarded inside (its command line still is); C extensions that open sockets themselves are not seen.
- **ffmpeg reference detection** covers the reference demuxers present in ffmpeg 9.0.2 essentials and its
  default probesize; a future demuxer that reads other files, or a run with a larger `-probesize`, would need
  the list updated. The default `file,crypto,data` nested whitelist is relied on for URLs.
- **Not checked as network:** `PATH` entries on a share (program lookup in `run-receipt`, `doctor`, `bench
  --engine command`, `find_tool`) and the user's own commands run by `run-receipt`/`doctor`/`bench`; the
  operator-chosen video-mcp `--root`/`--out`/`--approvals`/`--ledger` (a root on a share is allowed by design);
  `TIG_FFMPEG`/`TIG_LUNE` pointing at a share.
- **git:** `GIT_NO_LAZY_FETCH` needs git 2.45 or newer (tested with 2.56); older git ignores it. Hooks and
  `core.fsmonitor` in an untrusted repository's config could run programs (evidence already disables
  fsmonitor; scan_staged and check_provenance run in this repository only).
