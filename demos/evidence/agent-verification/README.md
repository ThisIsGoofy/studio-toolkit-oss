# "An AI agent claims X": evidence records verified, tampered and forged (tig-evidence)

## What you are looking at
A pretend AI agent (`agent_task.py`) "tests" a jump pad and writes two artifacts: `artifacts/result.json`
(average bounce 600 ms) and `artifacts/report.txt`. It runs under `tig-evidence run-receipt`, which writes a
receipt (argv, exit code, start/end, stdout and result hashes). The agent then records its claim
("The jump pad's bounce animation lasts 600 ms") with `tig-evidence new`. The report (`out/index.html`) is a
table of what `tig-evidence verify --rerun` said, and why, in five scenarios:

| Scenario | Expected exit | Why |
|---|---|---|
| Honest record | 3 | Artifacts verified (`identity_verified: true`) and the claimed 600 matches the agent's file, but the only CLI number verifier (`json.metric`) re-reads the agent's own output: `INDEPENDENCE_LOW`, claim not independently verified |
| One byte changed in `report.txt` (size kept) | 7 | `EVIDENCE_TAMPERED` |
| Over-claim: a valid record saying 450 ms | 7 | `CLAIM_FAILED` (the agent's own file says 600) |
| Forged: the honest record edited by hand to 450 ms | 2 | `R5`: `record_id` no longer matches the content |
| Forged: an artifact path `../receipt.json` | 2 | `PATH_UNSAFE` |

It also checks that `validate` accepts the honest record and that the receipt's `result_sha256` equals the
record's SHA-256 of `result.json`.

## Command
From the repository root (Python 3.12+, no ffmpeg needed):

```
python demos/evidence/agent-verification/run.py      # exit 0 = every scenario gave the expected verdict
```

About 2-3 s. Open `demos/evidence/agent-verification/out/index.html` (works offline).

## What this proves
Any changed artifact byte, a claim contradicted by its own artifact, a hand-edited record and a path outside the
root are each caught with the contract's exit code and problem code.

## What it does not prove
- Who wrote a record (no signatures in v0), or that the agent's number is right: a hash proves identity, not truth.
  Rewriting an artifact *and* making a fresh record with `new` gives a valid record.
- A receipt is data: it can be written by hand and is never re-run.
- Exit 0 (fully verified) needs a verifier registered in code that measures independently; the CLI alone cannot
  reach it, and this demo uses the CLI only.
