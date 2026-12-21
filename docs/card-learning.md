# Learning from ambiguity cards

## Choosing music questions within one session

Use `music_questions.prepare` once for one verified inventory, one set of
proposals, the reviewed subjects, the saved work links and one scoring date.
Both ranking modes use that same projection. Never supply previous scores,
round order, user priors or answers. Start a fresh `Session` per comparison.
For an offline replay, supply `replay` with an answer lookup that reveals
only the selected ID. Compare prefixes of a single run at each swipe budget.

* **Active** updates interest and question validity after each swipe using
  role, action, independent release count (one or multiple) and linked styles.
  A non-card updates validity alone.
* **Overlap** also discounts the closest match to a confirmed subject in the
  same known role. Divide priority by one plus half the fraction of shared
  releases in their combined releases. Disjoint or empty release sets incur
  no discount. A shared genre alone never reduces priority. Older receipts
  marked `diverse` use the same calculation.

Count each confirmed subject toward at most one style, using the most
independent releases and breaking ties by term ID. Unlinked subjects contribute
no style. An artist confirmation never confirms a genre. Report style coverage
separately from the number of confirmed subjects.

When a caller supplies a comparable priority from another domain,
`Session.next_card(alternative=...)` yields if that priority is higher.
The deferred card remains unanswered. Music-only replays cannot calibrate
cross-domain priorities. On the phone, music candidates compete within their
existing slots. Other domains keep their original positions.

The sealed deck uses `music_questions.arrange`. The phone uses
overlap reduction by default. Genre is classification evidence. A negative
genre answer cannot block an artist supported by its own evidence. Each
receipt includes a fixed-point score, the ranking strategy, and the features
needed to reconstruct the order. The signed-in deck RPC introduced in 0523
returns opaque release IDs and the visible, unedited live answers for this
account, import, implementation and ranking session. The app recalculates on
each swipe before the network round trip. Duplicate prevention uses prior
answers separately from learning. The latter starts empty for each import.


Run `PYTHONPATH=tools:semantic/src python3 -B -m unittest test_music_questions`
from the repository root to check these properties with synthetic data.

## Testing whether a recording explains a choice

Run `PYTHONPATH=tools:semantic/src python3 -B -m unittest test_music_motivation`
from the repository root for synthetic cases. The alternative attribution settings are offline controls.

For each frozen catalogue projection, call `music_motivation.rank` with the
verified observations for one account, a mapping of proposal IDs to
`(kind, evidence_ids)` for people, groups and genres, the saved recording-keyed
affiliation decisions, and the original scoring date. Use all eligible credits
before restricting evaluation to the reviewed cards. Use the same evidence IDs
as on the receipts. Pass `controls=True` for the comparison.

The assignment uses existing targeted and indirect weights for the recording
or album and its linked terms, respectively. Action strength is applied separately.
One release is a proxy for one independent choice. The comparison holds it out
when computing corroboration for each candidate. A share expresses how the
evidence is allocated. It does not estimate whether someone likes a song.
Direct scores omit borrowed graph support in all three arms.

Freeze the resulting scores and budgets before joining effective responses.
Call `music_motivation.compare(scores, answers, budgets, arm=...)` for each arm.
`full_credit` awards the action to each term. `shared_only` allocates it among
the linked terms. `song_first` adds the recording or album as a possible
explanation. Compare the latter two at the same budget to isolate the effect
of the added explanation. Count non-cards separately. Previously exposed
answers are retrospective evidence even if the ranking never reads them.

## Comparing repeat credit on frozen music cards

Use `tools/music_independence.py` for a private, single-account ranking comparison.
Keep the candidate set, original evidence, graph paths, role weights, action weights
and scoring date fixed. Run the offline checks with
`PYTHONPATH=tools:semantic/src python3 -B -m unittest test_music_independence`.

1. Derive `release_keys` from the verified music records in one snapshot. Keep
   the original event IDs for interpretation and citations. A release is a proxy
   for one choice. Different plays of the same album may represent separate
   decisions that this experiment cannot observe.
2. Compare the unchanged graph score with `rescore` on the very same positive
   votes, including indirect paths. Only the repeat unit changes. Keep the
   baseline peak action fixed so a library summary cannot raise the score when
   several tracks become one choice.
3. Exclude answered concepts and aliases before either ranking. Freeze the same
   representative per identical artist evidence set, ranking tie break, per-group
   quota, model versions and seed. Use `draft` to alternate picks within each
   group, sample additional unseen candidates uniformly from the remaining pool,
   then shuffle. Keep the two full orders and assignments private. Record the
   manifest digest on each delivery receipt.
4. After all answers are in, call `evaluate` in `tools/evaluate_music_independence.py`.
   Compare True per equal-sized top list. Shared picks contribute one answer to
   each list. Report the exclusive picks, additional picks, exploration sample
   and non-card rate separately. The acquisition slot alone cannot identify
   which ranking did better.

This exercise does not update production weights or authorize automatic answers.

Written keeps a person's explicit choice for their own reviewed concept. Across participants the offline learner estimates how often a swipe expresses a position and how often people confirm a proposed interest or experience. It cannot determine whether a subject is a universally valid interest.

This is a private, offline candidate for the [sealed taxonomy and role decks](four-stage-replay.md). The trainer never calls Sol, changes a frozen run, sends a message, updates Supabase or changes the iPhone queue.

## Reproduce the loop

From the repository root with Python 3.11+ and the existing replay dependencies installed, run the following commands.

```sh
export PYTHONPATH=tools:semantic/src
work="$(mktemp -d)"
python3 -B tools/learn_cards.py demo "$work"
python3 -B -m unittest test_card_learning test_card_learning_deck
```

Five fictional participants receive five cards each. Four contribute to fitting. Each supplies three answers. One corrects an earlier answer. The correction changes the model digest and leaves the number of votes unchanged. The fifth person's answers enter only the evaluation. The fixture checks the machinery. Its scores give no estimate of quality for real people.

## How a response counts

| Accepted response | Personal meaning | What the learner measures |
|---|---|---|
| True on a preference | Confirms this exact preference | Positive interest and a non-neutral response |
| False on a preference | Rejects this exact preference | Negative interest and a non-neutral response |
| True or False on an experience | Confirms or rejects the event | Positive or negative experience and a non-neutral response |
| I don't care | Retires this question for this person | A neutral response only |
| No response, skip, inherited detail, automatic verification or display change | No new judgment | No vote |

A neutral response could reflect timing, fatigue, phrasing or subject matter. A False can correct a useful question. Neither justifies a global ban. A later explicit edit replaces the vote for that person's exact proposition across imports. A withdrawal removes it. Conflicting edits at the same time leave the proposition unresolved. A follow-up needs a matching earlier explicit Yes, and its prerequisite must still hold after corrections.

## Connect a local research study

Use a separate private directory outside the checkout. The `roster.card-learning.json` file is a trusted operator input. Use a stable pseudonym per person across visits and give all their records the same split. For the existing 30-person study reserve slots 21–30 for evaluation. Keep those answers sealed while designing the next candidate.

The operator must verify current collaborator membership, a separate agreement covering swipe learning, and a complete eligible upstream inventory. Record the authorized input digest from the frozen evidence and **all** its sources, including sources absent from selected cards. This local prototype trusts the operator for that mapping. A digest checks consistency and cannot attest to consent. Never derive the roster from client flags or pilot enrollment. Existing internal recall runs are excluded under [the pilot protocol](../semantic/docs/INTERNAL_RECALL_TESTFLIGHT.md). The corpus excludes YouTube, Spotify and Google Calendar, including selections that used one of these alongside eligible sources. Unknown or unapproved sources also block training on the selection. The user's own answers stay effective independently of study eligibility.

```json
{
  "participant-01": {
    "split": "development",
    "collaborator": true,
    "card_training": true,
    "inputs": {
      "<authorized input digest>": {"purpose": "training", "sources": ["apple_music"]}
    }
  }
}
```

Use the same frozen directory and snapshot as the existing replay. Omit the snapshot argument if the original run had none. Save the resulting receipt with the delivery **before** showing the questions. It binds the person, import, split, original seal, exact wording, claim and evidence identifiers, six dimensions, event count and question dependencies. The compact file omits the original text. Treat hashes and receipts as private, too.

```sh
python3 -B tools/learn_cards.py freeze "$study" participant-01 visit-1 "$frozen" "$deck" --snapshot "$snapshot"
python3 -B tools/learn_cards.py receive "$study" "$accepted_swipes"
python3 -B tools/learn_cards.py update "$study"
python3 -B tools/learn_cards.py evaluate "$study" "$candidate_sha256"
```

`receive` accepts a JSON array from a trusted delivery service, stores the minimal response fields and rebuilds the candidate and proposed queues on each import. Use one writer. Send only accepted swipes, with original receipt, stable question ID and an authoritative timestamp. Pass an explicit correction as `origin=edit` with the new time. Accepted response values are `yes`, `no`, `neutral` and `withdraw`. A display-only hide has no training meaning. Preserve prior events for chronological gate checks.

```json
[{
  "participant": "participant-01",
  "import_id": "visit-1",
  "receipt": "<receipt from the delivered deck>",
  "question_id": "<stable question ID from that deck>",
  "answered_at": "2026-01-03T14:02:21Z",
  "origin": "live",
  "response": "neutral"
}]
```

Run `update` after revoking a grant or removing data. It rebuilds weights and queues using only current grants. It does not erase original research material. Apply the study's retention and deletion process to the source files, response history, receipts, earlier reports and any saved model copies.

## TestFlight feedback

With migration **0525** and `written-cards-12`, analysis starts after Personality is connected and all imports have finished. The worker keeps structured observations directly and extracts image details and exact report excerpts with a lightweight model. Sol evaluates the combined observations once. The worker commits one sealed deck with its conditional questions, completion receipt, evidence and Memories report. A swipe updates the answer without another investigation.

Each accepted swipe retains its [private delivery receipt](../semantic/docs/INTERNAL_RECALL_TESTFLIGHT.md#inspecting-the-evidence-behind-a-swipe). This binds the exact wording, input revision, model, review hashes including the global investigation, evidence and deck. Original records remain in the private participant folder. Past answers and edits survive a new import. Historical preview receipts remain readable only for their original answers. A response without a receipt stays outside training.

[Memories review](../semantic/docs/INTERNAL_RECALL_TESTFLIGHT.md#reviewing-the-full-report-in-memories) stores concise private evidence excerpts for the owner.

* An edited swipe replaces the effective vote for that person and proposition. Reset uses the original answer. Hiding withholds that item on the next rebuild and restoring keeps the prior judgment.
* Explicit True and False reviews of model claims contribute to a separate confirmation rate. Wording corrections capture the person's replacement and the original prediction receipt. Additions record possible gaps. Neither counts as a failed prediction. Revising an addition leaves one self-report.
* The development file `testflight-claim-reviews.card-learning.json` contains private edit references and signal types. Original wording and corrections can be resolved through the private edit ledger. Evaluation returns aggregate counts. Free-text edits are excluded from swipe model fitting. The same participant split and authorized input revisions apply throughout.

Use a separate study folder for a cohort with an independent agreement covering swipe learning. In the roster above, add the verified Written UUID as `owner` for each study pseudonym. Key each eligible input by its approved delivery `revision` and cover the complete upstream source inventory. The roster must be operator-controlled. Pilot enrollment alone does not qualify. Keep the original internal recall corpus outside training. Do not construct input grants from only the sources cited on a chosen card.

A grant must cover the entire revision, including any sources the global investigation considered but did not cite. A historical preview grant cannot authorize the sealed deck or a separate claim edit.

```sh
export PYTHONPATH=tools:semantic/src
python3 -B tools/swipe_feedback.py "$study"
python3 -B tools/swipe_feedback.py "$study" --evaluate-sha "$candidate_sha256"
```

The adapter uses the worker's existing database connection in a read-only transaction. It joins authorized inputs to current collaborator membership and live, timestamped responses, verifies every receipt, applies current concept aliases and rebuilds the candidate from scratch. No question text, evidence rows or participant roster are copied to the candidate. Current receipts contribute intent, direct episode count, evidence strength and source diversity. A visit or experience cannot train a preference. The database checks the current delivery and any prerequisite before accepting each tap.

The candidate stays in `testflight-candidate.card-learning.json`. Rebuild after withdrawals. No trainer is scheduled, no weights are promoted automatically and no device update is needed to collect new receipts.

The rebuild counts rejected grants before querying and rejected responses after reading eligible inputs. These denominators are separate. For each task, `labels` counts usable labels and `fitted_labels` counts those actually used in a fit. One contributor leaves the shared model untrained. The private `testflight-manifest.card-learning.json` lists fitted receipt digests per task. Match its version and digest to the saved candidate and each `answer_versions` entry to the effective edit time using `swipe_feedback.answer_version`. A superseded vote, withheld answer or unmatched snapshot cannot show that a current response was used. The manifest contains no answer text, question text or raw evidence. Held-out participants never enter this file.

## Learning how specific to be

The offline `topic-pairs-v1` study asks about a broad topic and one directly linked specialty independently. Someone may like the specialty even when they reject the broad description. Each card keeps its original question ID, evidence, model version and answer. The same three swipe controls apply. The study varies the order and the selected child by participant and parent ID. Retries with the same candidates give the same assignment.

- For an offline study, add `--topic-pairs` to the existing `learn_cards.py freeze` command **before delivery**. The returned `opening` list gives question IDs in presentation order. Resolve them against the original sealed wording. This creates a new receipt without changing the sealed input. Keep using the existing receive, update and evaluate commands.
- In the live pilot, the phone receives conditional questions with their parent in the sealed deck. Only a matching True unlocks the follow-up. The server verifies this before accepting a response. A locked question supplies no label. Earlier comparison receipts remain available for offline evaluation only.

`coverage.topic_pairs` counts both, only parent, only child and neither. A pair with one effective answer is partial. Two answers including a neutral count separately from binary outcomes. No swipes provide no observation. Edited answers replace previous labels. A hidden or withdrawn answer contributes no vote. The assigned order may differ from what a returning participant sees if a previous answer already exists.

The candidate's `topic_levels` contains separate interest and non-neutral predictors for parents and children. They use evidence ratings, distinct events and assigned order. Paired worker receipts additionally provide source diversity and whether the evidence contains a reported statement. This last feature never confirms the claim by itself. Each effective answer contributes only at its own level. A missing second response can still bias the observed sample.

For each level, compare `held_out.topic_levels` results for the separate and pooled models on the **same** held-out people. Check both interest and non-neutral Brier errors alongside sample size and parent-only and child-only outcomes. Two Yes answers establish that both descriptions apply. They cannot identify which wording a participant prefers. These results cover eligible questions only. They do not establish a cutoff for unsupported subjects or promote any candidate into production.

Run the synthetic checks from the repository root with the existing worker environment.

```sh
PYTHONPATH=tools:semantic/src python3 -B -m unittest test_topic_pairs test_card_learning test_swipe_feedback
```

## What changes after a swipe

- `candidate.card-learning.json` contains the input digest, implementation hashes, learned weights, sample sizes and model digest. The three regularized logistic models predict a non-neutral response given a swipe and, separately, confirmation of an interest or of an experience given a binary answer. Each participant has one unit of total influence per model. Shared features need two contributors. A concept-specific term needs three and can affect only the non-neutral estimate. These support thresholds and the regularization are provisional design choices.
- `shadow.card-learning.json` contains proposed queues and the counts behind each adjustment. The shared estimate for an existing participant is fitted without that person. Their own same-family, same-intent responses then adjust the estimate with four prior votes of smoothing. The order favors questions likely to get a substantive answer, with a modest preference for unresolved tastes. Eligibility, exact wording and parent gates remain fixed. The learner has no power to drop a rare card, infer a new fact or override a direct answer.
- `evaluate` checks the requested candidate digest against the saved model and a deterministic rebuild before scoring the evaluation people. Lower person-averaged Brier error is better. The comparator predicts the smoothed average development response for everyone. This measures transfer to new people. A later chronological evaluation on new visits is needed to measure personalization.

Swipes only describe questions people received. To measure missed interests, separately compare unprompted descriptions and user-added interests with frozen candidates, including subjects never shown. Keep those judgments outside the swipe labels. Before changing live order, check accuracy on new people and audit whether distinctive subjects still appear early enough to receive feedback.
