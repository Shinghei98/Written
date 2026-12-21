# Written ontology

For ontology design questions, use [Written Ontology](docs/WRITTEN-ONTOLOGY.md)
as the single current reference. Earlier drafts and experiment logs are historical.
Keep accepted design changes in that handbook. For implementation or deployment
questions, check the relevant code, grammarbook and migrations separately.

## Fresh phone trials

Before each fresh ambiguity-card phone trial, isolate the test account, stop
the previous test worker and run tools/phone_trial_gate.py's before_start
against an empty trial cache. Preserve answer history. Check for zero pending
and staged cards, including unreachable rows. Use that same cold cache for
the run. Before asking the user to swipe, call before_handoff with fresh_reviews
from that session and the current and previous imports. Require at least 30 simultaneously playable cards with distinct concepts,
no prior receipts, and matching versions. If a check fails, report the blocker
before inviting a test. A frozen deck review is not a fresh phone trial.
