# Studio skills: dry runs, commands and evidence

**Command:** `python demos/roblox/studio-skills/run.py` (needs `TIG_LUNE`, bash, `TIG_FFMPEG`,
`TIG_FFPROBE`; about a minute). Report: `out/index.html`.

## What you see

A summary board (dry run result, commands run, records written, identity check, claim check) and,
per skill: the commands its `SKILL.md` made the agent run, in order, with their exit codes; the
evidence records written (claim, label, status, device class); and the `tig-evidence verify`
result for each.

## How it is made

For each `skills/*/examples/dry_run.py` the demo runs it with `--keep` (each dry run executes its
SKILL.md's bash lines literally on generated fixtures, in the repository's git-ignored `out/`,
and cleans up), lays the kept files out under this demo's `out/` as the records expect, finds the
`tig.evidence-record/v0` files and runs `tig-evidence verify <record> --root . --json` on each.

## What it proves, and what not

- Proves: every skill's documented command sequence runs end to end offline, and each record names
  exactly the files produced (identity verified: size and SHA-256 match). The measure-ui-motion
  dry run changes one byte of its own artifact on purpose as its last step, so its kept record
  shows `EVIDENCE_TAMPERED` (exit 7): the demo expects that and labels it "tamper caught".
- Does not prove: the claims. No independent verifier is registered for these claims, so
  `claim_verified` stays null (exit 3, "claim not re-measured"). Every dry run is offline
  (SIMULATED or NOT_TESTED labels): **not Roblox engine measurements**, no Studio, no device.
