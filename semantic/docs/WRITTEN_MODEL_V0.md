# Written Model v0

Written ranks private interests and experiences proposed by a contextual reader. It preserves the reader’s original order, evidence, and wording alongside the new ranking. The first version uses fixed weights. It makes no network calls and trains no shared model.

## Release history

| Git tag | Ranking weights | Method |
| --- | --- | --- |
| `written-model-v0.1` | [weights-v0.1.json](../src/written_ontology/model_v0/weights-v0.1.json) | Initial hand-set ranking, including action weights, fusion, recency, tentative support, importance and display diversity |

The tag identifies the scoring code and its dependencies. The [release module](../src/written_ontology/model_v0/release.py) verifies the SHA-256 digest of the exact weight file before scoring. New cases record the digest in the private database and benchmark. Older cases without this field retain unknown provenance. The ranking weights contain no participant examples or foundation model parameters.

To reproduce a released version, use its tag in a separate worktree and run the example below. For a new scoring version, choose a new tag and weight filename, update the release module and package data, then record the change here. Verify the expected synthetic predictions and the private replay separately. Keep the previous tags intact. Publish only general scoring parameters and synthetic fixtures. Keep exports, participant results, feedback and any personalized parameters outside Git.

## Run the synthetic example

Use Python 3.11 or newer from the repository root. The example uses only the standard library and the checked-in ontology.

```sh
export PYTHONPATH=semantic/src
python3.12 -m written_ontology.model_v0 version
work="$(mktemp -d)"
python3.12 -m written_ontology.model_v0 freeze semantic/fixtures/model_v0/reader-feed.json "$work/frozen"
python3.12 -m written_ontology.model_v0 prepare "$work/frozen" "$work/results/P00" --participant P00
python3.12 -m written_ontology.model_v0 overview "$work/results"
python3.12 -m written_ontology.model_v0 find "$work/results/P00" linocut
python3.12 -m written_ontology.model_v0 find "$work/results/P00" C0002
python3.12 -m written_ontology.model_v0 context "$work/P03-context.html" --participant P03
printf '%s\n' "$work/results/index.html"
python3.12 -m unittest discover -s semantic/tests -p 'test_model_v0*.py'
```

Open the printed file in a browser. A booking and two camera frames count as one workshop. A video and a saved diagram support a separate interest across two events. A screenshot paired with a declined invitation stays tentative. This small example exercises the same path as a new reader export.

## Collect one person’s feedback

1. Assign an opaque participant ID. Generate a blank `context` file before import if helpful. The form saves the unprompted description separately from optional reflections. Ask the person to record whether they have seen a draft. **Download answers** saves a JSON file. Keep it outside the reader’s input.
2. Freeze reader responses and run `prepare` once in a new directory. Give the person only their own `review.html` after their description. The research index, database and other people’s files stay with the operator. The files are plaintext. Use a private local folder outside source control.
3. In the review, swipe right for true or left for false, or skip. The sample includes the first ten ranked claims, up to five other single-event claims, and up to five other tentative claims. The groups do not overlap. The sample starts with the least ambiguous items. Every claim remains accessible in the full list.
4. Use the list to correct wording or kind, add missing items, and change visibility. Star up to ten affirmed items to express personal importance. **Why Written asked** shows the original reason, action, date, context, event grouping, evidence ID and what contributed to the score.
5. Use **Download feedback** before closing the browser, even if the browser remembers progress. Continue in the same browser and tab when possible. Local storage for standalone HTML varies by browser. Exports carry the entire response history. Import each returned file into its participant’s case.

```sh
case_dir="$work/results/P00"
python3.12 -m written_ontology.model_v0 import "$case_dir" /path/to/answers.json
python3.12 -m written_ontology.model_v0 import "$case_dir" /path/to/feedback.json
python3.12 -m written_ontology.model_v0 report "$case_dir"
```

Use the real download paths. Importing the same history twice is safe. A different participant, different prediction packet or divergent history fails validation. An overview refreshes automatically after import if it has already been created. Reload the browser to see the new figures. The original review stays frozen. The current private result is in `private-draft.json`.

## What to preserve for the next participant

Use the structure in [reader-feed.json](../fixtures/model_v0/reader-feed.json) for fresh runs. Keep the fixture separate from real participants. Prepare each feed from exactly one person’s eligible connections. The caller is responsible for checking ownership and permissions before inference. The file is an offline handoff and cannot check a live account.

- Record the model, snapshot date, versions of prompts and preparers, and coverage gaps. Each included connection must be active. Marked synthetic, excluded and revoked observations or connections are rejected.
- Supply a unique evidence ID, stable source ID, source, action and permitted context for each observation. Keep dates at their actual precision. Use one event ID across all records from a single outing, mirrored entries and shared actions. Leave unknown event IDs empty or null. Grouping happens upstream.
- Preserve each reader call’s packet ID, assigned evidence IDs and returned claims. Every evidence card must have been assigned. Each claim must cite at least one ID from its own call. The validator checks membership and structure. It cannot establish that a citation actually entails the reader’s interpretation.
- Keep descriptions, past corrections and the answer key separate until scoring is frozen. Never use them as discovery prompts for a blind test. A historical `freeze.json` with its matching predictions and audit, or a sealed final report, can also be passed to `prepare`. The benchmark records how much of the trail was available. A historical final report alone cannot prove per-call membership.
- If the older run has a matching graded comparison, use `python3.12 -m written_ontology.model_v0 grades CASE COMPARISON_JSON REFERENCE_JSON` after scoring. This checks the snapshot and reference digests. It records historical links separately from participant judgments.

## How v0 ranks claims

**Support** measures evidence strength. Only the strongest action for an event contributes independently. Unknown events get at most one fallback per otherwise unrepresented source family. The shared fusion engine limits repetition within each family. For dated evidence the provisional recency multiplier falls from 1 toward 0.6, with half the extra weight gone after 36 months. Missing or future dates receive 0.8. Tentative interpretations receive 72% of the underlying support. Missing sources supply no negative labels.

**Importance** starts with 55% of the support score, up to 30 points for the strongest action, ten points for an experience and up to five for an uncommon action within the person’s own source family. This last feature measures action frequency, not the global rarity of a topic. A separate display adjustment discounts repeated source families by up to 40%. The scores are provisional ranking features. Neither is a calibrated probability.

The local catalog links unambiguous shared aliases and retains private provisional terms. A partial phrase match helps search without creating a new claim. A shared source pair can suggest a question for a future study. It cannot establish a motive or a connection across people.

## What the operator gets

| File or database view | Purpose |
| --- | --- |
| `index.html` | Private comparison of original and Written order at 10, 25 and 100 claims for each case |
| `case.sqlite3` | Original candidates, available proposal traces, citations, counted actions, terms, scores, model and data hashes, sample probabilities, review events, and separate references |
| `private-draft.json` | Current visible claims, including unanswered suggestions. False and hidden items stay out. Edits and additions carry user authorship without inheriting model evidence |
| `benchmark.json` | Source coverage, event counts, rank comparisons, historical links, sample groups, first responses and current decisions |
| `judged_examples` | Original unedited claims with explicit yes or no answers, features, priority and visibility. A skip, correction or missing reference supplies no negative example |

## Evaluate the next version

Freeze weights and the review procedure before seeing another person’s answers. Compare ranks on the same claim inventory. Count discovery misses separately from low placement. Reference links include partial and tentative matches. Omission from a description does not make a prediction false. Report the number answered alongside each confirmation rate, and compare top-ranked, single-event and tentative samples separately. The sample deliberately includes more rare evidence than a random draw.

Keep the first two people as development cases. Test any proposed change on new people whose answers did not inform that change. Split by person when evaluating learned weights. Use participant corrections immediately for that private draft. Do not turn them into a global rule from one example. A fresh inference run is required to test discovery, including any interest absent from the original candidate list.
