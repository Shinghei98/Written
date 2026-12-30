# Comparing conditional interview selection

This local experiment keeps [build 97](README.md) running unchanged. The [comparison runner](compare_run.py) replays the approved simulation in connection order, checks the original prompt, schema, answered path and model response hashes, then verifies each new observation packet matches its original before sending it to Sol. Eligibility, the independent fitness review and the final Personality boundary remain in force. No new photo processing is needed for a frozen, verified import.

## Selection

[The comparative policy](../experiments/nova/comparative_selection.py) asks Sol for competing explanations, evidence strength, distinctiveness against the strongest rival, uncertainty, reach across the evidence, personal significance and the separate value of a Yes and a No. The ratings are ordinal judgments. They do not estimate probabilities or measure information gain in bits. Topics, questions, the number of useful options, dependencies, support changes and branch priorities are generated from the current user's records and authorized answers.

- A new personal activity requires a distinguishing clue for actually doing it, or a relevant affirmative experience. Repeated attention to a subject by itself cannot establish a new role. A claim about habit still needs affirmative experience in that activity. Evidence and hypotheses remain separate. Excluded suggestions cannot return as related claims.
- Reject weak evidence, incidental overlap, already settled questions, low significance and no useful change in one direction. One observation can warrant a question. After a vote, reconsider the remaining eligible choices on that route. Reduce reach when their evidence has already been covered and reduce strength after a weakening answer. Skip supplies no testimony. A favourite counts as one salient affirmation.
- Compare surviving candidates across all dimensions. An option dominates another only if it is at least as good on every dimension and better on one. Sol's order resolves tradeoffs. Planning still permits the same question on different paths. A different next question alone does not demonstrate better inference.
- The [conditional compiler](../experiments/nova/conditional_deck.py) verifies the graph and replays the ordered choices without another inference. The rating metadata never enters the next source as evidence. Only the selected history reaches later steps. Source questions are limited to three per path and Personality to eight.

The semantic classification of a clue still depends on Sol. A literal excerpt can verify the presence of words. It cannot independently prove a proposed interpretation.

## Revisions and reproducibility

The first run used `comparative-v1`. The [offline audit](selection_replay.py) compares those frozen answers with `comparative-v2` for the same original stage inputs. Both revisions have identical prompt and schema hashes.

1. Preserve an earlier candidate if all four branches retain the stronger alternative in first position and moving that alternative first loses the opportunity. Never invent a new route.
2. Trim ordinary space padding in generated explanations before validation. Leave literal excerpts, questions, private records, votes, IDs and the raw provider receipt unchanged.
3. A single appearance may support a question about the context of that same observation. The full subject must occur in both the question and non-Personality evidence. This exception cannot establish participation, a new role or a general preference.

For replay, later calls are always checked against the original earlier answers, even when a corrected local path differs. Report it as a fixed-context replay. Changes to downstream inference require another independently authorized progressive run. The observed cases are development examples. Test generalization on independent users before switching the default.

Use `ConnectionHistory(..., one_call=True, comparative=True)` in an isolated host or opt into the selection revision in a new private manifest via `provision.bundle(..., comparative=True)`. Existing manifests keep their original policy. If a paid request was reserved and its receipt is missing, the runner stops to prevent a duplicate submission.

## Checks

Run from the repository root using the installed Python 3.12 environment. The benchmark expects an authorized simulation folder under ignored private output. Keep personal reports and receipts outside Git.

- `python3.12 -IB aws/private_sol/compare_run.py --verify` checks the simulation binding, old receipts, prompts and question routes offline. `--submit` is a paid action. It persists an exclusive hold before each call and will not retry an unsettled hold. A complete prior receipt is reused only on an exact request match.
- Run [report.py](report.py) with the run directory and metrics file to build the private path report and wire array. [compare_report.py](compare_report.py) with `--generate --baseline-metrics FILE` produces a side-by-side HTML comparison. [selection_replay.py](selection_replay.py) takes the original run directory. It produces a separate offline recheck and wire array.
- [blind_pairs.py](blind_pairs.py) independently randomizes sides for each source. Reviewers see the question, explanation, alternative cards and immediate branches. They do not see the mapping, timings, prices or original imports. Keep reviewer judgments separate from generation and validation.
- [Swift traversal](../../tools/test_private_sol_deck.sh) accepts either wire array. [UI replay](../../tools/test_private_sol_ui.sh) runs against a local iOS simulator asset archive.
- For a paired local performance check, compile [compare_native.swift](compare_native.swift) with [PrivateSolDeck.swift](../../Written/Services/PrivateSolDeck.swift), `swiftc -O -D WRITTEN_PRIVATE_SOL`. Pass the baseline, comparison and optional recheck delivery arrays as separate arguments. The benchmark rotates run order and checks source agreement. After one warm-up it reports the median and 95th percentile over 100 repeats in nanoseconds. It measures local decoding and advancing on Yes, excluding transport, display and persistence.
- To measure the whole synchronous swipe handler, compile [the offline host](../../tools/private_sol_ui_replay.swift) on macOS with [the driver](../../tools/private_sol_interview.swift), [model](../../Written/Services/PrivateSolModel.swift) and deck using `swiftc -O -D WRITTEN_PRIVATE_SOL -D WRITTEN_PRIVATE_REPLAY`. Give it the same arrays. The host uses in-memory delivery, rotates order and reports milliseconds over 20 rounds after warm-up. Use the iOS simulator for visible UI checks.
- Build 97 times include AWS transport, polling and native installation. The direct benchmark measures the local provider request, validation and deck preparation. Local advances and settlement do not measure a physical swipe or server save. Do not attribute an elapsed-time difference solely to the prompt.
