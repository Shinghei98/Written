---
name: written-term-blacklist
description: Review or apply Written's manually approved term blacklist. Use for owner decisions about vague, overly specific or non-concept labels, alias changes and reversals across Sol, Memories, matching, profiles, icebreakers and stickers. Feedback alone never authorizes a change.
---

# Maintain Written's term exclusions

Work from the Written Git root. Read AGENTS.md and CURRENT-STATE.md. Use the [ontology handbook](../../../docs/WRITTEN-ONTOLOGY.md) and the [reviewed registry](../../../semantic/src/written_ontology/term_policy.json).

## Decide which mode applies

- **Review only.** A feedback export, “I don’t care” counts, a suggestion or a request for advice permits analysis only. Use authorized data. Summarize the finding, scope, reason and examples that would remain eligible. Where available, give the number of independent reviewers and exposures. Leave the registry and outputs unchanged. Never infer global approval from popularity or any number of swipes.
- **Apply.** An explicit owner decision to add, change or restore named terms authorizes that exact batch. Act on clear approvals immediately. If the meaning or scope is ambiguous, resolve it before changing that entry. A personal hide or correction stays personal. Keep user records, quotes and identifiers out of Git.
- **Already applied.** Report the matching scope and revision. Run the read-only checks. Do not create a duplicate revision.

## Apply one reviewed batch

1. Inspect the current working tree, registry, latest numbered SQL migrations and prior decisions. Resolve complete subjects by scope. Use `musicGenre`, `workGenre` or `concept`. For a different type, extend the typed consumers and tests before adding it.
2. Edit only the registry for the list itself. Each row has a canonical `label`, a `scope`, a list of equivalent `aliases` and one `reason` from `too_broad`, `too_specific` or `non_concept`. Include only unambiguous spellings or translations. Never use substring matching, ban descendants or reinterpret a work or artist as a genre. To restore a term, remove its entry. Increment `revision` once for the whole change.
3. Run `python3.12 -B tools/compile_term_policy.py --write` at the repo root. Inspect the generated Swift registry and the new, append-only SQL migration. Never edit an earlier migration. Keep the policy in the model instruction and the deterministic selection and display checks. Preserve source evidence, user edits and previous receipts. Filter before selecting visible winners and after allocating percentage weights. Never invent a replacement.
4. Add or update focused checks for the exact decision, a near miss, a namesake, a stale cache and an empty result. When restoring a term, check that it returns only where other eligibility rules permit. Keep tests pinned to historical migrations intact.
5. Use the worker's Python environment with jsonschema, Swift and Node. Run `tools/test_term_policy.sh` with an optional path to a local `@electric-sql/pglite/dist/index.js`. The script uses synthetic records and in-memory PostgreSQL. If a dependency is missing, run available checks independently. A registry check alone is `python3.12 -B tools/compile_term_policy.py --check`.
6. Review the diff, update CURRENT-STATE.md, and report scope, revision, checks, unresolved cases and release state. For a release, apply the generated database revision, reload the worker and distribute the matching iOS build through the authorized release process. Local review does not publish anything.

## Examples

“People dismissed Jazz 20 times” is review only. “Approve Jazz as too broad for music genres” permits one scoped addition. “Restore Jazz” removes the exclusion in a new revision. A Pop exclusion leaves K-pop, J-pop, Mandopop, Indie pop and a work titled Pop intact.
