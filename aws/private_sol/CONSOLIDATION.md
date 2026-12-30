# Consolidated private interview

This is a local experiment and an opt-in worker policy. Existing phone sessions, student behavior, deployment and spending defaults stay unchanged.

## Contract

Use a new, trusted [private manifest](provision.py) with `consolidated=True` to select `consolidated-v1`. The [new policy](../experiments/nova/consolidated_plan.py) extends the [one-request interview](ADAPTIVE.md). The ordinary upload and consent checks still apply. Evidence is the recorded action or measurement. A broader interpretation remains a claim even when it accounts for many observations.

1. Sol sees the current screened source, earlier eligible consolidated propositions and their statuses, plus the exact eligible answer history. A source without groups contributes its retained leads. Only the current source supplies new evidence. Health is a separate review.
2. Sol proposes broad, personally informative verifications and compares alternative readings. Each consolidated proposition has its own claim and must pass the same evidence checks as any other. Links to related individual claims add no evidence. Distinct events use the original event identity with a row fallback. A repeated event cannot count as two independent connections.
3. Sol labels the proposed distinction as personal, mixed or instrumental. Professional obligations and incidental skill checks remain internal at all depths, even if suggested as a next step. A mixed topic needs a supporting observation identified as a sign of personal engagement. Sol judges the meaning. The host checks the citation and prioritizes personal alternatives. No topic or occupation list selects the cards.
4. Each proposed question carries four continuations. A current habit needs a confirmed matching experience. No denies the specific premise and cannot verify a rival. Skip provides no testimony and avoids that family. Favourite is one salient confirmation. Support changes apply only to particular eligible claims. The [interpreter](../experiments/nova/adaptive_plan.py) checks the whole path, including direct destinations and fallback candidates, before compiling the graph.
5. [Streaming](engine.py) validates the closed plan and installs a full local graph before the rest of the inventory arrives. The remaining discovery has no per-source claim quota. The complete response must reproduce the graph before handoff. A later failure blocks progress. A user cannot conclude the next stage until that inventory is available. Device display time is outside the local readiness measurement.
6. The joint pass sees all eligible reindexed evidence, prior retained claims with group scope and selected testimony. It asks for newly supported or materially refined cross-source conclusions. An independent source pair is required. Personality itself supplies context. Repeated facts do not require a new question.

## Reproduction

From the repository root with the existing private Python 3.12 environment, use `python3.12 -IB aws/private_sol/<script>.py`. Reports and receipts stay in the ignored private directory.

- [consolidation_run.py](consolidation_run.py) `check` reprojects the authorized simulation, requires the previous run’s exact input and exercises all contracts offline. A dry run with empty inventories may use much more prior context. Only `submit` makes requests. An approved per-simulation override is bound to this exact manifest. A hold precedes each submission. An unsettled attempt blocks another debit.
- [consolidation_audit.py](consolidation_audit.py) reconstructs each request and both deliveries through the worker, checks all paths, verifies the prior context and isolates Health. [consolidation_export.py](consolidation_export.py) emits the private [interactive player](adaptive_play.py), [consolidated evidence and paths](consolidation_report.py), complete claim catalogue, CSV and [paired comparison](adaptive_compare.py). Both scripts accept `--partial` for completed stages only. The runner’s `replay` and both report commands make no API requests.
- [credited_replay.py](credited_replay.py) tests a separate provenance rule on withheld work titles. The complete contributor and complete title must appear in their respective fields in the same cited record. The check requires a matching possessive subject and cannot override admitted claims. It leaves prior answers and delivered graphs fixed. A credit check cannot establish true personal interest.
- [consolidation_review.py](consolidation_review.py) `--sample-only` draws a deterministic claim sample from the previous retained population. Running it without flags also prepares independent comparisons after the paired stages finish. Reviewers see randomized sides, question text, brief reasons and branches. They do not see the mapping, inputs, spend or timing. A separate reviewer compares the sample against the new source inventories. Reviewer judgments never affect questions or confirmed claims.
- [consolidation_results.py](consolidation_results.py) generates an overview. `--review` checks the returned judgments and writes the private comparisons. [Native decoding](../../tools/test_private_sol_deck.sh) independently traverses the delivered wire array. These frozen simulations do not constitute a fresh phone trial.

## Evaluation limits

Compare the previous and current live source requests on their common stages. The former joint attempt was incomplete. Compare joint results separately with the last completed discovery study. The selected path always uses simulated Yes. Different openings can change later input. Other paths are locally executable and tested within the stage. Their downstream effect would require additional calls.

Exact recovery pairs normalized subjects and relations within the same stage. Evidence overlap counts matching row numbers and descriptions cited by retained claims. A shared citation is insufficient to establish equivalent meaning. Sample review allows equivalent wording within a relation. It excludes broader associations and changed roles. No metric here establishes factual truth, preference strength or usefulness to a real client.

## Simulation results

One screened simulation on December 30 completed 12 connections and Personality. The [audit](consolidation_audit.py) reproduced all 13 receipts, both deck deliveries, previous testimony and isolation of the fitness stage. The study used one Sol request per stage without retries and reused existing photo labels. The joint request included 660 earlier claims and 13 simulated answers. It returned 27 additional retained claims. The 103 consolidated propositions overlap the resulting 687 retained claims. One consolidated proposition applies on another route. There were 21 distinct cards, with six connections asking nothing. Native replay checked 352 terminal paths and 1,144 taps. Browser checks exercised every card and all 84 choices at two widths.

| Common source stages | [Previous](ADAPTIVE.md) | Consolidated |
|---|---:|---:|
| Retained claims | 1,027 | 660 |
| Distinct cited observations | 1,192 | 888 |
| Distinct questions | 24 | 17 |
| Yes and No led to different follow-up questions | 4 | 5 |
| Yes and No differed because one ended the stage | 4 | 1 |
| Median deck ready, all connections | 48.8 s | 27.1 s |
| Median deck ready, six connections with cards in both trials | 148.8 s | 106.1 s |
| Median full request | 50.1 s | 29.3 s |
| Estimated Sol usage for sources | $2.0318 | $1.3451 |

The two independent blind AI reviews both favored five new source interviews and two previous ones. Three tied and two had split decisions. This includes the value of abstaining. The exact comparison recovered 145 of 1,027 same-source subject and relation pairs. Of 1,192 earlier cited observations, 836 reappeared. Independent AI review of 100 prior claims found 43 equivalents, 47 related claims and 10 missing. This is a loss of detail. The separate [credit check](credited_replay.py) admitted 33 additional proposals on frozen replies without changing the branches. They are excluded from the measured results.

The previous adaptive final request exhausted its output allowance. This one delivered the deck in 102.4 seconds and finished in 119.0. Estimated total Sol usage was $1.7426 under the trial-only $3 ceiling. The previous incomplete attempt cost $2.7752 and the [earlier complete study](DISCOVERY.md) cost $2.3287. These estimates exclude previous visual analysis, hosting and downstream processing.

### Deployment limits

The [ordinary worker](engine.py) uses a conservative byte-based reservation. An offline check using its real reservation function with the network disabled accepted the first 12 requests. It would reject Personality at a cumulative $2.7708 reservation against its unchanged $2 maximum. The private trial reserved separately based on a padded token estimate. The [existing handler](handler.py) also waits for the full response. Early streaming timings apply to the local runner. Before a deployment, reconcile budget reservation with actual input size, verify whole-deck installation on the device and recover specific discoveries without promoting routine tasks to questions. No release or pilot changes.
