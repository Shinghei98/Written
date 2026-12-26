# Written

## Start and finish a session

Read [CURRENT-STATE.md](CURRENT-STATE.md) before working on Written. Check
the active branch, working tree and recent commits for changes since the
snapshot. Verify the relevant code or deployment records before relying on it.

After every significant development session, update that file **before the
final reply**, even when work is partial or blocked. A session is significant
if it changes product behavior, architecture, data or model contracts, release
status, experiment findings, accepted decisions, priorities or blockers.
Routine questions and cosmetic edits with no change to project state can skip it.

- Refresh the date and branch. Identify the code revision covered or mark
  uncommitted work explicitly. Include the handoff in the same change when committing.
- Replace stale details in place. Keep one short snapshot of what works,
  what was tested, what remains uncertain and the next concrete steps.
  Link to durable evidence and keep history in Git.
- Distinguish local implementation, test results, deployment and release.
  Label proposals and unknowns. Exclude credentials, private records and tester data.
- Review the diff and check links. If the update is blocked, say what remains
  missing in the final reply.

## Written ontology

For ontology design questions, use [Written Ontology](docs/WRITTEN-ONTOLOGY.md)
as the single current reference. Earlier drafts and experiment logs are historical.
Keep accepted design changes in that handbook. For implementation or deployment
questions, check the relevant code, grammarbook and migrations separately.

## Reviewed terms

Use [$written-term-blacklist](.agents/skills/written-term-blacklist/SKILL.md)
for global term reviews and approved additions or reversals. Feedback alone
never changes eligibility. Keep the [registry](semantic/src/written_ontology/term_policy.json)
as the sole list. Run `python3.12 -B tools/compile_term_policy.py --check`
after changing any consumer. Use the shared policy for new term surfaces.

## Fresh phone trials

Before each fresh ambiguity-card phone trial, isolate the test account, stop
the previous test worker and run tools/phone_trial_gate.py's before_start
against an empty trial cache. Preserve answer history. Check for zero pending
and staged cards, including unreachable rows. Use that same cold cache for
the run. Before asking the user to swipe, call before_handoff with fresh_reviews
from that session and the current and previous imports. Require at least 30 simultaneously playable cards with distinct concepts,
no prior receipts, and matching versions. If a check fails, report the blocker
before inviting a test. A frozen deck review is not a fresh phone trial.
