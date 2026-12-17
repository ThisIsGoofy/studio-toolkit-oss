# Release checklist (0.1.0-beta)

Tick every item on the exact commit that becomes the release candidate. Commands run from the
repository root of a **fresh clone** unless stated. Set the tools first:

```bash
export TIG_FFMPEG=/path/to/ffmpeg TIG_FFPROBE=/path/to/ffprobe TIG_LUNE=/path/to/lune
# PowerShell: $env:TIG_FFMPEG = "C:\tools\ffmpeg\bin\ffmpeg.exe"   (and the others)
```

## 1. Clean checkout

- [ ] `git clone --branch <rc-branch> <private-repo> rc && cd rc && git status --porcelain --ignored`
      prints nothing.
- [ ] `python --version` (>= 3.12), `python -c "import numpy, pytest"`, `"$TIG_LUNE" --version`
      (0.10.x), `"$TIG_FFMPEG" -version`.

## 2. Test suites (none may fail; record the counts in the release notes)

```bash
for d in python/media-core python/evidence python/agent-kb python/motion-specs python/asset-readiness \
         python/video-mcp luau/tweentrace/analyzer luau/camera-lease/parser luau/motion-specs/kit; do
  (cd "$d" && echo "$d: $(python -m pytest -q -p no:cacheprovider | tail -1)")
done
python -m pytest skills/tests tools/tests demos/tests -q -p no:cacheprovider
for d in luau/tweentrace luau/camera-lease luau/motion-specs lune/roblox-inspector; do
  (cd "$d" && "$TIG_LUNE" run tests/run_all.luau | tail -1)
done
(cd luau/motion-specs && "$TIG_LUNE" run tests/test_kit.luau | tail -1)
```

- [ ] No test skipped for a missing ffmpeg or Lune.
- [ ] The counts match [TEST_RESULTS.md](TEST_RESULTS.md) (12 pytest suites, 5 Lune runs), or that
      page and every page quoting its totals (README, release notes) are updated.
- [ ] `git status --porcelain` is still empty afterwards (tests leave no tracked changes) and
      `git status --porcelain --ignored` lists only expected ignored output (`out/`, `_generated/`).

## 3. Launcher and install

- [ ] `python tig.py --list` and `python tig.py <tool> --help` exit 0 for all seven tools.
- [ ] In a fresh virtual environment **with network**: install the seven packages as in
      [INSTALL.md](../../INSTALL.md) section B; each console script's `--help` exits 0; uninstall
      leaves no `tig-*` / `video-mcp` script.
- [ ] Every quick start in `docs/products/*.md` reproduced on the RC commit.

## 4. Hygiene, provenance and secrets

- [ ] `git add -A && TIG_DENYLIST=<private denylist> python tools/scan_staged.py --all` reports
      0 findings (and the staged mode on the release diff).
- [ ] `python tools/check_provenance.py` reports 0 files without provenance.
- [ ] `grep -rIn -e 'C:\\Users' -e '/Users/' -e '/home/' -e '@gmail' .` over the tree finds only
      documented placeholders; no owner, user or studio-host names, no machine paths.
- [x] No source note or comment names a private, untracked folder.
- [x] LICENSE (MIT) and THIRD_PARTY_NOTICES.md present; licence wording updated on every page.

## 5. Public snapshot (prepare only; publishing is the owner's decision)

The private history is kept as it is (no rewrite). A public snapshot, if approved, is a **new root
commit** built from an allowlisted tree, so it contains none of the private history (the personal
author address of the first commit, the planning files committed by mistake and later untracked,
the earlier recalled audio constants).

- [ ] Write the allowlist: top-level README, CHANGELOG, SECURITY, CONTRIBUTING, INSTALL,
      DEPENDENCIES, PROVENANCE; `docs/` without `docs/streams/` and without internal review notes
      that quote private paths; `python/`, `luau/`, `lune/`, `skills/`, `demos/`, `schemas/`,
      `specs/`, `tools/`, `tig.py`, `.github/`, `.gitattributes`, `.gitignore`. Exclude `RESUME.md`,
      `planning/`, `docs/streams/STATUS-*.md`.
- [ ] In a separate worktree: `git checkout --orphan <publish-branch>`, `git rm -rf --cached .`,
      add only the allowlist, commit once with the repository-local project identity.
- [ ] On that tree: rerun sections 2 and 4 from a fresh clone of the orphan branch; check
      `git log --format='%an <%ae>'` shows only the project identity.

## 6. Documentation truth check

- [ ] README product table matches each product page's status line and the evidence files.
- [ ] Runtime numbers quoted (TweenTrace final run 32/10/1/1 of 44, CameraLease kit 0.3.0 18/18,
      Motion Specs 6/6) match the latest Studio runs; if another run happens, update every page
      that quotes them.
- [ ] No page calls TweenTrace frame-accurate while any scenario fails the pixel criterion; the
      owner's decision on an integer-aware criterion at rounding boundaries is recorded first.
- [ ] No page calls a Claude-only review "cross-provider"; the Codex column still says PENDING
      unless a Codex review was actually run and its findings re-reproduced.

## Owner-only gates (an agent never does these)

- [x] **Licence:** MIT, decided by the owner's delegation (Directive 005).
- [ ] **Push:** pushing any branch (needed to run CI on Windows, macOS and Linux).
- [ ] **Public repository:** whether to create one (recommended: a new repository holding only the
      orphan snapshot, so the private branches and the first commit never become public).
- [ ] **Publication** of the snapshot, packages or any announcement.
- [ ] **Physical-device pass** (and the emulator pass) for the Roblox kits (all Studio results so
      far are desktop only); a phone pass may need a published test place, which needs the owner's
      explicit yes.
- [ ] **TweenTrace pixel criterion:** decide whether `value_error_px` / `layout_error_px` should be
      integer-aware at a .5 rounding boundary (10 scenarios fail by one pixel today); the rule stays
      unchanged until then.
- [ ] **Asset import experiments** in Studio (postponed by the owner).
- [ ] **Codex review:** wait for the usage limit to reset or approve paid credits.
- [ ] Merge into `main`.
- [x] Private security reporting: GitHub private vulnerability reporting (repository setting), named in SECURITY.md.
