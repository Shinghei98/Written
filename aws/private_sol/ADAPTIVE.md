# One streamed interview per connection

This is a private local evaluation and an opt-in worker contract. The existing app, tester groups and pilot keep their current behavior.

## What runs when

1. An authorized, immutable source snapshot, previously settled leads and the actual answer history enter [one Sol request](../experiments/nova/adaptive_plan.py). Each source can cite only its own observations. Health is separate. After Personality the original eligible observations are renumbered with their scoped testimony and previous claims. A lead remains a hypothesis. It cannot act as new evidence.
2. The first structured field is the complete plan. Each claim records a local ID, subject, relation, form, supporting rows, basis and literal clue. A sparse list adds contrary observations and actual testimony. The general context rules and [evidence screens](DISCOVERY.md) apply. No predictions from the benchmark enter the live request.
3. Sol chooses questions, the rival for each, evidence witnesses, confidence and value ratings, positive prerequisites, checks that are useful after a denial, families of related questions, effects on other hypotheses and the preferred continuation for each answer. An explicit stop ends the branch. A zero asks for a new local ranking. A named continuation has priority if it is still eligible. Newly meaningful checks and support changes affect the fallback order. Comparative ratings break ties within each group. The interpreter cannot write another question.
4. Yes and Favourite both verify the proposition. Favourite adds salience. No denies that proposition and can make an independently supported rival worth checking. No cannot promote the rival to fact. Skip supplies no testimony and moves away from the family. Conditional claims activate only on paths with the required confirmations. The full selected history is reconstructed for the next connection. A source may have no useful card.
5. The [stream reader](../experiments/nova/anchor_reader.py) binds the response and text item, then passes provisional text deltas to a parser. A closed plan must validate as a whole. The [host](engine.py) checks the prompt binding, evidence, authorization and every reachable path before installation. Nothing is installed at the first token. The trailing annotations add descriptions for the owner report only. They cannot alter the deck. The host verifies the completed response and identical installed graph before committing the next stage. Interrupted or inconsistent streams block the handoff and cannot trigger an automatic retry.

## Integration and versions

Use a new trusted manifest from [provisioning](provision.py) with `adaptive=True` and pass an installation callback to `engine.generate` on a streaming host. Only an authenticated caller should be able to publish the verified delivery for that session, revision and ticket. The nonstreaming return path remains available. The study installs in a private local file, without a network round trip to a phone. A phone would also need to finish decoding the delivery before marking its animation complete. The default worker spending and timeout limits are unchanged.

The live study pins `adaptive-v1`. The `adaptive-v2` offline replay uses the same provider prompt and schema. It distinguishes a named example from a preference verb and two cited examples from an either/or question. Either of two separately verified witnesses can link a child to its parent. Rechecks keep the original earlier answers fixed. They cannot establish how a later stage would respond to different testimony.

New opt-in manifests use `adaptive-v3`, tested offline only. It puts all question targets, support and direct effects in a bounded plan before the remaining uncapped inventory. IDs and evidence links stay local to their sections. The later inventory cannot supply missing targets or alter a closed plan. Personality receives the full eligible packet and asks for new or materially changed conclusions. Prior source claims travel in consecutive groups with shared relation, status and basis. Subjects, individual clues and full free-form interpretations are recoverable in order. If a stream stops after a valid plan but before a full receipt, the plan can be viewed locally and the handoff remains blocked. A live request may still exceed a provider limit.

## Reproduction

From the repository root, use the private Python 3.12 environment. The local runner requires an authorized simulation, the screened owner projection, the existing verified frame labels, the private project binding for the paid operation, and the offline tokenizer described in [the original study](DISCOVERY.md).

- `python3.12 -IB aws/private_sol/adaptive_run.py check` rebuilds the projection and checks it against the previous run. It exercises the stream and graph with synthetic empty responses. Empty inventories can cause the context to contain all observations, so these dry-run sizes are poor cost forecasts.
- `adaptive_run.py submit` is the only paid operation. It reserves an estimated maximum using local token counts plus a margin and the output cap. It writes an exclusive hold before submission. A scoped `--authorized-ceiling` binds an approved override to the simulation manifest, leaving the app budget unchanged. Missing or mismatched receipts block a retry. The usage estimate is reconciled against provider input and output token counts. It excludes prior vision, hosting, network and later synthesis costs.
- `adaptive_run.py replay`, [adaptive_audit.py](adaptive_audit.py) and [adaptive_export.py](adaptive_export.py) are offline. For this interrupted run use `--partial` on all three. The audit verifies completed requests, stage order, previous votes, costs and both deliveries. The exporter independently verifies the missing stage’s prompt, reservation and usage. It writes the [four-way player](adaptive_play.py), full claim catalogue, four-way branch table and [comparison](adaptive_compare.py) for paired stages. The incomplete request appears separately in total usage. Its elapsed time uses the interval from reservation to the usage file. All outputs stay private and ignored.
- [adaptive_offline.py](adaptive_offline.py) runs without a network connection. It checks the original request fingerprints, decodes the compact inputs, splits completed responses at the graph boundary, and verifies the exact graph, effects and claims against the wording replay. A missing final stage receives input verification only. The output includes `Spend.md` and `offline-order.json`. `partial-examples-` marks the wording replay. `paired/recheck/` uses the earlier study’s corrected baseline.
- [Swift checks](../../tools/test_private_sol_deck.sh) accept the emitted wire array. These checks cover the frozen review. A fresh phone trial has its own separate gate.

## Measurement

Input equality is checked on the authorized records. The history may differ once the interview changes. Both live runs follow simulated Yes whenever offered. Every other reachable branch is also exercised locally. Each later Sol call sees only the selected history. Alternative answers never cause an additional inference or get presented as real owner testimony.

Times start when the runner calls the transport. First text means first nonempty output. Ready includes a complete validated graph and its local installation. Full request includes the remaining annotations. The original run measured the full request only. Report separately the count of all cards, the cards on the Yes path and the subset where Yes or No has a continuation. A different next question or only one answer ending is a routing change. Record which is which. A changed claim does not require a different next question.

Exact recovery pairs one earlier claim with one new claim in the same stage by normalized subject and relation. Proposed and retained claims have separate denominators. Renames suggested by shared rows or wording are listed separately. A shared citation does not prove the same meaning. This measures reproducibility against a prior model run. Absolute semantic recall requires independent ground truth. The same subject may recur in another stage.

## Private simulation findings

Twelve source requests completed. The sole Personality request reached 32,000 output tokens after about 354 seconds, before the plan closed. It received 1,027 prior hypotheses and 15 simulated answers. No valid joint claims or deck returned. No retry. The estimate was $2.03185 for the sources plus $0.74332 for the incomplete call, or $2.77516 of the $3 run allowance. The worker’s $2 guard remains unchanged.

| Same 12 sources | Prior live | Adaptive live |
|---|---:|---:|
| Retained / proposed | 489 / 511 | 1,027 / 1,088 |
| Distinct playable questions | 15 | 24 |
| Changed Yes vs No among cards with a continuation | 0 / 8 | 8 / 10 |
| Full request median | 58.0 s | 50.1 s |
| Cumulative request time | 1,200.5 s | 1,007.8 s |
| Estimated charges | $1.7663 | $2.0318 |

Four of the eight changes choose different follow-ups and four end only one branch. Median local readiness was 48.8 seconds. Of 489 previous retained claims, 125 matched exactly and 272 more were potential pairs. The two runs shared 913 of 1,063 previously cited rows. More claims do not establish better semantic recall.

The wording replay produced 30 cards and 228 paths. The subsequent ordering check moved the text boundary for a complete deck from 51,123 to 8,637 total local tokens on the same 12 replies. It kept 48 directly involved proposals ahead of 1,040 other proposals. Grouping prior claims saved an estimated $0.27 in input at the recorded rates. This does not reduce billed output by itself. No fresh latency or end-to-end cost claim follows from replay.
