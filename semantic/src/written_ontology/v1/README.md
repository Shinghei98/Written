# Running Written Ontology v1.1 locally

The [handbook](../../../../docs/WRITTEN-ONTOLOGY.md) defines term boundaries. The [catalogue](catalogue.py) lists the registry vocabulary. Stage 1 checks structured proposals and keeps an auditable history. Stage 2 adds ontology guidance to the worker's Sol evidence review. Stage 3 ranks evidence and fits candidate weights offline. Stage 4 selects questions and records feedback. All demos use synthetic data and make no model calls.

From the repository root with Python 3.11 or later, run the following commands. Only the standard library is required.

```sh
cd semantic
PYTHONPATH=src python3.12 -m written_ontology.v1 demo
PYTHONPATH=src python3.12 -m written_ontology.v1 extract-demo
PYTHONPATH=src python3.12 -m written_ontology.v1 score-demo
PYTHONPATH=src python3.12 -m written_ontology.v1 cards-demo
PYTHONPATH=src python3.12 -m written_ontology.v1 eval-demo
PYTHONPATH=src python3.12 -m written_ontology.v1 registry
PYTHONPATH=src python3.12 -m unittest discover -s tests -p 'test_v1_*.py'
```

## What the demo proves

One booking and two photos support **one workshop**. A later save is a separate choice. Both claims explain the evidence, a competing interpretation and what the question adds. Confirming participation unlocks the enjoyment question. Declining enjoyment leaves a concrete experience someone could talk about. It establishes neither a shared hobby nor aversion.

The example supplies the proposed answers, wording and reasons. It checks the mechanics. It cannot measure whether a human would find the topic meaningful. To evaluate that later, keep the exact proposal, evidence and wording fixed when comparing feedback. Track false claims, neutral cards and user additions separately. A Yes confirms a proposition. It cannot establish emotional connection.

## Stage 2 · Observation and global investigation

`extract-demo` shows a multilingual match and an unfamiliar subject supported by one save. The pilot uses `global-investigation-v4`. After Personality and all connected imports finish, the worker projects permitted structured records into observations. A lightweight reader transcribes visible image content and selects exact excerpts from unstructured reports. Only the global Sol request proposes subjects, relationships, evidence roles and reasons. It considers personal history, attachments, routines and intellectual pursuits, uses the handbook to name subjects, then orders findings by what each adds to the portrait. The handbook examples are illustrative. Prior profiles, swipe history and personal examples stay outside the request.

`fusion/observations.json` binds extracted observations to their model and request and response digests. Written uses the original records directly for structured observations. `fusion/extra.json` contains the global findings. `screen/ontology-v1.json` stores their annotations and `screen/eligibility.json` binds each to that same global response and its citations. Inspect `.sol-jobs/timing.json` for extraction, global investigation and local binding times.

Use [`extraction.resolve_bundle`](./extraction.py) with the current permitted evidence, proof digest, model, original candidates and replayed review. Only reviewed aliases can match. Unknown names and collisions remain proposals. A trusted caller can explicitly save a checked match with `record_checked`. The [worker tests](../../../../tools/test_ontology_extraction.py) demonstrate the handoff with fake replies.

## Stage 3 · Graph scoring

In `written-graph-5`, [diagnosticity](./diagnosticity.py) judges each cited action against its target and relationship. Pass `readings={evidence_id: role}` to `Store.record` or `record_checked` for an exact contextual review. Use `diagnostic` for a distinctive attributable action, `targeted` for a deliberate but ambiguous choice, `indirect` for a clue, `context` for a non-voting record and `against` for counterevidence. The scorer retains all IDs. Set `scope` to `detail` or `incidental` to keep the record available without votes, graph propagation, or a question. Only standalone claims can contribute. A single positive reading, even indirect or passive, warrants asking. Strength describes the support and never suppresses or confirms a claim. Context and counterevidence alone cannot establish support. Only historical evaluations may carry an `infer` route. A graph path can increase support without changing the direct evidence judgment.

Only the roles bound to the current finding may support a live question. Unlisted observations have no vote. A person's participation does not establish enjoyment. The live selector requires the current evidence and decision bindings.

1. `scoring.preview(store, packet, panel, as_of=day)` scores retained Stage 2 candidates directly, including unresolved ones. An unchecked annotation supplies no graph links. A trusted reviewer can pass the six evidence dimensions and alternative explanation to `record_checked`.
2. Call `scoring.rank(store, owner, as_of=day)` on the reviewed receipts. Use a Python date and supply `eligible_packets` for real inputs. Use `graph=False` for the direct comparison. Only plain interests travel up verified categories. Other facts can corroborate an existing interest in one step. A Character link needs a separate Work proposal to contribute support. Supply `contexts={receipt: {weight_key}}` only when a qualified fact applies. Derived rows have no card or vote.
3. Inspect `sources` for IDs and `contributions` for counted decisions, actions, strength and paths. Follow each contribution's receipt with `Store.inspect`. The strongest path counts once per episode. Unknown episodes can stand alone but cannot prove repetition. Within each source family the nth strongest decision starts at 1/n² credit. Recent evidence initially weighs more for interests. Past experiences keep their weight.
4. Support is a 0–100 index computed as 100 × (1 − exp(−total credit)). Importance combines 55% support with 45% strongest evidence, discounts albums and honors explicit favorites. Both are experimental rankings. Neither estimates conversation value or changes the reviewed confidence.
5. Use `freeze=True` on the chosen snapshot before feedback. This records immutable predictions for unanswered receipts. Use a new receipt policy for a changed prediction. `scoring.prediction(store, owner, receipt)` retrieves the original. `scoring.fit(store, {owner: eligible_training_packets})` requires current training eligibility for every contributing packet. For synthetic fixtures use `()` for each owner.

Each current True or False distributes one unit of signed credit among the original factors. Adjustments shrink towards the initial weights and are bounded. Each relationship and action has separate evidence features. Graph features distinguish direction, role and individual link. Rebuild from eligible answers after corrections, hiding or withdrawals. Neutral and unanswered rows supply no truth label. Fitting returns a versioned candidate for explicit offline comparison with `weights=candidate`. Nothing deploys automatically. Conversation value is deferred to future matching and engagement data.

## Stage 4 · One question at a time

[`cards.Deck`](./cards.py) uses reviewed questions with a purpose and direct evidence. Pass `question` and `value` to `extraction.record_checked` or `Store.record` after checking wording and meaning. Unmatched proposals stay in the Stage 3 preview. A graph suggestion alone cannot become a card.

```python
from written_ontology.v1.cards import Deck

deck = Deck(store, owner, as_of=day, eligible_packets=current_grants)
card = deck.next_card()  # Only id and question, or None
if card:
    deck.respond(card["id"], response, event_id=swipe_id)
review = deck.review()
```

Open one deck per app opening. Keep packet grants current. Ask about prerequisites and parents with the most pending checks first. A Yes can unlock a different question. A No on trying something leaves enjoyment unanswered. Each swipe rechecks authorization and prerequisites. A finished session stays closed.

Under `written-cards-15`, general interest and participation can each stand alone. Use an explicit `requires` link for enjoyment of doing the activity or liking a game after playing it. Only a reachable Yes opens the follow-up. Only the answer to that follow-up resolves enjoyment. A matching name creates no prerequisite.

The pilot queues each distinct eligible proposition, including direct reports. The default is `sample=False`. Representative sampling is available for explicit offline comparisons only. A True or False labels only the exact question. Neutral retires it without answering it. Skip leaves it unanswered for another opening.

Use `detail_of=parent_receipt` only for a reviewed city stop on the same trip, dish, group member or discipline topic with its own evidence. A reachable parent Yes can show `linked_tentative` context only. In `deck.review()`, inspect `decision`, `detail_of`, the current evidence IDs and the original `response_receipt`. Use `Store.respond` for corrections, withdrawals and visibility changes. `Store.inspect(owner, card["id"])` and `scoring.prediction(owner=owner, store=store, receipt=card["id"])` preserve the question, selection rule, exact evidence, model and pre-answer score. Use the deck's own presentation receipts without freezing the entire ranking.

### Live selection

Pool evidence for each reviewed proposition at its first appearance. Record evidence scores for feedback. `tools/ontology_deck.py` passes the global response order to `Deck.schedule()` and binds conditional follow-ups. Graph scores, unlock counts and music replay strategies do not reorder the live deck. A reachable Yes can unlock a dependent question already in the completed deck. Scheduling creates no answers.

Apply migrations through 0526 with the matching worker and app. `private.personality_card_selection()` and `cards.POLICY` must agree. A single transaction publishes the completed report, claims, evidence and questions. Earlier answers retain their original receipts. A restored report must match the authorized inputs, review and current policy before display.

## Evaluating one change

Use one participant per comparison. **Five displayed questions** is the primary budget. Read the zero and ten checkpoints from the same sequence. Data 1 and 2 remain development cases. Reserve untouched participants for validation. Keep reports, answers and review files outside Git.

### Frozen worker reviews

Use [evaluate_review.py](../../../../tools/evaluate_review.py) with `PYTHONPATH=tools:semantic/src` from the repository root. Supply the exact sealed prediction bytes, saved `reviewed-deck.json`, current exclusions and the operator's approved set of `(owner, digest(view))` pairs. The view must be independently authorized for this owner. Never grant access by deriving approval from the input being evaluated. Each version must be frozen before consulting labels.

```python
from evaluate_review import evaluate_review
from written_ontology.v1.evaluation import Fact, Review, compare

# Illustrative labels from three separate sources, keyed by the exact proposition.
labels = dict(reference={key: Fact(True, ("E1",))},
              reviews={key: Review(("E1",), allowed=("infer", "ask"),
                                   relevant=True, worth_asking=True)},
              responses={key: "true"})
common = dict(owner=owner, synthetic=False, eligible_reviews=approved, excluded=withdrawn, **labels)
old = evaluate_review(raw, old_view, version=old_release, **common)
new = evaluate_review(raw, new_view, version=new_release, **common)
comparison = compare(old, new)
```

The review records the actual decisions, proposition IDs, direct citations and final question order. Unmapped legacy decisions prevent a win. The replay models one fresh ordered round with no prior account history. A displayed question consumes one slot. Only a reachable Yes unlocks follow-ups. A city Yes leaves its stops tentative. No response becomes a vote on a linked claim. Both the phone timing check and this quality check accept short decks.

### How to read a result

- Keep owner truth (`Fact`), evidence review (`Review`) and scripted swipes separate. Accept more than one defensible route for borderline cases. Each review binds the complete direct citation set. Unanswered and unreviewed stay unknown. Neutral reflects relevance only. A No can answer a useful question.
- `recovered` tracks true assertions citing an accepted clue. `defensible_recovered` also requires an independent review accepting the route. `meaningful_recovered` further requires profile relevance. Record references for missed propositions too. Missing evidence is outside coverage. Missing review and wrong decisions are different outcomes.
- Inspect `paired` for changed decisions, gains, losses, single-event misses, errors and reviewer objections. `exercised` counts propositions with a different observed decision, evidence, position or assertion at that budget. A version or wording change alone exercises none. Zero makes a comparison inconclusive. Keep `sustained_quality_cost` as descriptive citation coverage. A saving requires complete reviews and no regression.
- Selection comparisons require the same candidate identities and citations. Use `compare(old, new, stage="discovery")` only when testing changed proposals on identical evidence. Different people, evidence, evaluation dates, scripts, labels and dataset splits cannot be paired. Changing citations requires a new matching review before claiming a win.
- To compare saved reports use `PYTHONPATH=semantic/src python3.12 -m written_ontology.v1.evaluation old.json new.json`. Historical v1 reports are archival. The current grader accepts v2 reports only.

### Synthetic checks

For Store fixtures, `evaluation.evaluate` takes an untouched Store and its complete approved packets. It calls `Deck.schedule()` once on a copy. Pass the model's explicit pre-answer propositions in `inferred`. The default is empty. `evaluation.blind_review` produces independent review packets with predictions sealed separately. The synthetic `eval-demo` compares two fictional nine-card drafts with two-card schedules. One shorter schedule leaves an error uncorrected.

```sh
PYTHONPATH=tools:semantic/src:semantic/tests python3.12 -m unittest test_v1_evaluation test_v1_evaluation_safety test_evaluation_cases test_evaluate_deck
```

The behavioral cases use synthetic, fixed reader outputs and block model calls. They cover completed delivery, evidence grouping, bilingual identity, subject scope and the participation/interest distinction. They cannot measure discovery from raw data, model cost or real device latency.

## Store interfaces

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

The worker uses an ephemeral per-owner catalogue for each authorized selection. The existing phone IDs and policy envelope remain stable. The private receipt now binds the ontology version, scoring version, selection version, proposition, weight digest, score and direct episode count. Older receipts remain verifiable. The delivery service applies current answers and deferrals. The catalogue never writes model-only proposals into the shared vocabulary. Changes to weights still require separate training eligibility, evaluation on held-out participants and an explicit release.
