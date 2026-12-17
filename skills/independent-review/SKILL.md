---
name: independent-review
description: Get an independent review of a change using only the spec and the diff - build a packet, send it to a reviewer (another model provider, or a person), require a reproduction for every defect, re-run each reproduction under a receipt, and record the outcome with the review kind stated. Use when a stream is about to be merged, when an author asks "can someone check this", and whenever a report says a change was "reviewed". A same-provider review is never called cross-provider.
---

# Independent review

A review is only as independent as what the reviewer saw and who the reviewer is: here the
reviewer sees the spec and the diff only, and the record says which kind of review it was.

## Review kinds (state one, always)

| Kind | When | What it is worth |
|---|---|---|
| `cross-provider` | reviewer's model provider differs from the author's (or a person reviews a model's work) | the strongest check here: different blind spots |
| `same-provider` | same provider, any other model, prompt or session | useful, but shares the author's blind spots. **A same-provider review is not a cross-provider review**, however it was prompted |
| `self-review` | same provider and same model | a re-read, not a review |

## What counts as proof

| Proof | Not proof |
|---|---|
| A defect whose repro command **we re-ran** under `tig-evidence run-receipt` and saw fail | A reviewer saying "looks good" or "this is wrong" |
| Findings tied to the packet by `packet_sha256` | Findings about another version of the change |
| A finding marked `unreproduced`, reported as a suspicion | A suspicion counted as a defect, or silently dropped |

No findings does not prove the change correct: this reviewer found nothing.

## Steps

Run in bash (e.g. Git Bash on Windows) from your project's root; Windows PowerShell 5.1 is not
supported for these command sequences. `${CLAUDE_SKILL_DIR}` is this skill's folder, `$TIG_TOOLKIT`
the toolkit checkout (see the toolkit's skills/README.md). `<run>` names this run's folder.
Quote every path placeholder you fill in (`"out/<run>/a b.json"`).

1. Mark new files (intent only, nothing is committed) so the diff holds them, then build the
   packet; it is refused when an untracked file under `<paths>` is missing from the diff:
   ```bash
   mkdir -p out/<run>
   git add -N -- <paths>
   git diff <base> -- <paths> > out/<run>/change.diff
   python "${CLAUDE_SKILL_DIR}/scripts/review_packet.py" --spec <spec.md> --diff out/<run>/change.diff --paths <paths> --out out/<run>/review-packet --author-provider <provider> --author-model <model>
   ```
   Do not add your summary, notes or test results to the packet.
2. **Owner approval (hard step):** show the owner what leaves this machine (`spec.md`,
   `change.diff`) and the reviewer's provider; send nothing before their explicit yes. Send it
   in a fresh session with no other context; ask for JSON in the template's shape with
   `"context": "packet-only"`. Save it as `out/<run>/review-packet/findings.json`.
3. List the repro commands: only pytest on a repo test id, or a repo .py script with simple
   arguments, is plain; all else is `REQUIRES_REVIEW`. `<reviewer-provider>` is who YOU sent it to:
   ```bash
   python "${CLAUDE_SKILL_DIR}/scripts/check_findings.py" out/<run>/review-packet/findings.json --packet out/<run>/review-packet --reviewer-provider <reviewer-provider>
   ```
   **Owner approval (hard step):** show the owner each command and its flags; run none before
   their explicit yes. Run approved ones only in a disposable worktree (`<base>` + this diff),
   each under a receipt in the packet folder, then remove that worktree:
   ```bash
   git worktree add --detach out/<run>/wt <base>
   git -C out/<run>/wt apply "$PWD/out/<run>/change.diff"
   ( cd out/<run>/wt && tig-evidence run-receipt --kind test-run --out "$OLDPWD/out/<run>/review-packet/receipt-F1.json" -- <repro command> )
   git worktree remove --force out/<run>/wt
   ```
   Then set the finding's `status`: `confirmed` with `"receipt": "receipt-F1.json"`,
   `rejected` with a `note`, or `unreproduced`.
4. Check the findings and the review kind (add `--claim-cross-provider` before calling it
   cross-provider):
   ```bash
   python "${CLAUDE_SKILL_DIR}/scripts/check_findings.py" out/<run>/review-packet/findings.json --packet out/<run>/review-packet --reviewer-provider <reviewer-provider> --json > out/<run>/review-check.json
   ```
   Providers go through an alias table (`claude` = anthropic, `gpt` = openai, ...); an unknown
   name or a disagreeing self-report: exit 2.
   `confirmed` holds only if the receipt's argv is the repro command and it failed; otherwise
   it is reported `unconfirmed`. Exit 7 = a confirmed high-severity defect: do not merge.
5. Record it (`<kind>` from step 4; a repro played in Studio is `PLAYED` on its device):
   ```bash
   tig-evidence new --claim "<kind> review of <change> against <spec>: <summary>" --kind test-run --status verified --label <SIMULATED|PLAYED> --device-class <desktop|ci|physical> --root . --artifact out/<run>/review-check.json --artifact out/<run>/review-packet/findings.json --artifact out/<run>/review-packet/packet.json --receipt out/<run>/review-packet/receipt-F1.json --out out/<run>/review-record.json
   ```

## Failure modes, reported honestly

- The reviewer saw more than the packet (an open chat, the author's notes): it is not
  `packet-only`; say so, or redo it in a fresh session.
- Provider not in the alias table: the kind is `unknown`, never cross-provider.
- A repro that cannot run offline (needs Studio or a device): `unreproduced` until someone
  plays it: a to-do, not a pass.
- `check_findings.py` exit 2: findings malformed, for another packet, a provider mismatch or
  a false cross-provider claim. Fix the file; do not edit the packet hash.
- Reviewer and author disagree on the spec: a question for the owner or Lead.

## Out of scope

Security audits, legal or licensing review, play-testing and taste. Merging is the Lead's
or owner's decision. Dry run: `python "$TIG_TOOLKIT/skills/independent-review/examples/dry_run.py"`.
