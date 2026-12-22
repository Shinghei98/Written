# Offline profile comparisons

Use the [internal worker](../semantic/docs/INTERNAL_RECALL_TESTFLIGHT.md) for new profiles.
It uses one [direct reader](../tools/direct_claims.py) for the initial and final decks.
The [ontology handbook](WRITTEN-ONTOLOGY.md) defines what counts as one term.

The historical comparison tools read already saved artifacts. They have no model
transport, extraction prompts or authority to publish cards. Keep the original
snapshot, evidence, reports, answers and hashes private. An archive that fails its
integrity checks must stay outside training and evaluation.

- `concept_replay.py` verifies the inventory against its freeze, applies evidence
  exclusions and reads earlier wording without copying answers.
- `card_learning_deck.py` checks sealed role and taxonomy decks. It reconstructs
  archived bindings from saved choices for [offline evaluation](card-learning.md).
- `align_concept_cards.py`, `compare_four_stage.py` and `compare_taxonomy.py`
  use normalized wording or names for exact alignment. Claim matching also
  requires the same relationship. An unmatched label may reflect a rewording
  and needs inspection before being counted as a loss.
- `evaluate_review.py` evaluates recorded outcomes without selecting another deck.

Run the synthetic comparison checks from the repository root.

```bash
PYTHONPATH=semantic/src:tools python3.12 -m unittest test_concept_replay test_align_concept_cards test_compare_taxonomy test_card_learning_deck test_evaluation_cases
```
