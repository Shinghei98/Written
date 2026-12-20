# Running Written Ontology v1.1 locally

The [handbook](../../../../docs/WRITTEN-ONTOLOGY.md) defines the design. This package implements its first stage. It accepts structured proposals, checks them and keeps an auditable history. It runs independently of the app, network, production database, worker and language models.

From the repository root with Python 3.11 or later, run the following commands. Only the standard library is required.

```sh
cd semantic
PYTHONPATH=src python3.12 -m written_ontology.v1 demo
PYTHONPATH=src python3.12 -m written_ontology.v1 registry
PYTHONPATH=src python3.12 -m unittest discover -s tests -p 'test_v1_*.py'
```

## What the demo proves

One booking and two photos support **one workshop**. A later save is a separate choice. Both claims explain the evidence, a competing interpretation and what the question adds. Confirming participation unlocks the enjoyment question. Declining enjoyment leaves a concrete experience someone could talk about. It establishes neither a shared hobby nor aversion.

The example supplies the proposed answers, wording and reasons. It checks the mechanics. It cannot measure whether a human would find the topic meaningful. To evaluate that later, keep the exact proposal, evidence and wording fixed when comparing feedback. Track false claims, neutral cards and user additions separately. A Yes confirms a proposition. It cannot establish emotional connection.

## Boundary for a future worker adapter

| Step | Interface and responsibility |
|---|---|
| Catalogue | `registry()` returns machine-readable structural rules. `Store.register` takes an immutable catalogue ID from trusted code. Register a reviewed seed explicitly. Leave newly discovered Concepts provisional. Use only public vocabulary for names and aliases. |
| Identity | `Store.candidates` returns exact reviewed aliases, including multilingual spellings. Empty means open discovery. Multiple matches need contextual verification. Do not guess, merge from text similarity, or let model output choose a persistent ID. |
| Facts | Use `links.link` within `with store.db:`. Verification is an explicit caller decision. Context is a public fact such as a membership period. Only verified links with shared endpoints affect traversal. Inverse lookup has its own weight key. `links.revoke` withdraws a verification. |
| Evidence | Build one `Packet` per exact model input after existing permissions, source exclusions, grouping and deduplication. The trusted caller supplies owner, current permitted sources and synthetic status. Preserve stable record IDs, source actions and episode IDs. Keep missing episode information unknown. |
| Claims | `Store.record` binds an already reviewed `Proposition` to its packet, citations, provenance, model, selection policy, evidence dimensions, wording and rationale. Omit the question and value for review-only entries. A card needs a stated conversational purpose. This checks structure and citation membership. Semantic support and utility still need independent assessment. |
| Identity across deliveries | Use the same proposition key for every batch and full review. Keep the receipt returned by `record` for that exact revision. `Store.inspect` shows what supported it. `Store.review` separates that revision’s citations from historical IDs and exposes eligibility through `ask`. Only reattach old answers when meaning is unambiguous. |
| Feedback | Use `Store.respond` in event order with one immutable event ID per action. Corrections supersede votes. Hide and restore control visibility. `Store.examples` returns one current label per proposition. For real inputs the default is empty. Only upstream training authorization can supply eligible packet fingerprints. |
| Support | `Store.interest_support` collects current, unqualified supporting evidence from verified categorical descendants. It creates no questions, claims or votes. A rejected or hidden parent stays suppressed. |

See [the runnable example](./__main__.py) and [synthetic cases](../../../tests/test_v1_store.py). The default database is in memory. Passing a path to `Store(path, synthetic=True)` allows local fixture persistence. Never mix datasets. SQLite is a trusted single-process prototype, with no authentication service, encryption or synchronization. Keep any private database outside Git.

## Before production

The existing worker and signed receipt formats remain untouched. Integration still needs a trusted mapping to existing IDs, semantic review of new proposals and aliases, source revocation handling and a comparison on held-out people. Learned weights, automated question selection, model calls and live user-facing changes are outside this package. A two-person admission is a vocabulary decision. It provides no statistical basis for predicting anyone else's preferences.
