# Full discovery and a selective interview

**Accepted development baseline · December 30, 2026.** Use `breadth-v1` as the reference for the next interview experiment. Compare claim recovery, evidence coverage, question usefulness, all four answer paths, deck readiness, full response time and metered usage on the same authorized inputs. Keep source and Personality results separate.

Select `breadth=True` when [provisioning](provision.py) a new private benchmark. Existing sessions retain their original policy. This revision uses the version 1 deck protocol already supported by [build 97](../../Written/Services/PrivateSolDeck.swift). A phone trial requires a private worker rollout and fresh pairing. No deployment, consent, pilot access or worker budget changes are included here.

## From a connection to a playable deck

1. Use the same screened observations as the [adaptive](ADAPTIVE.md) and [consolidated](CONSOLIDATION.md) comparisons. Keep earlier eligible answers and the previous source summaries. A source with no summaries contributes its full eligible claim list. Only the new rows are citable at a connection. The separate fitness request has no prior testimony and sends nothing to other requests. The final stage receives all eligible earlier claims, their status and provenance, the original eligible evidence and the selected answers.
2. The [reader contract](../experiments/nova/breadth_plan.py) restores the explicit requirement to consider every credible specific subject, independent of the value of a question. Distinguish the observed action from personal experience, regular participation, following, interest and preference. Several independent interpretations of the same observation can coexist. A broad claim has to cite its own observations. Its membership list adds no evidence. A work obligation can remain an internal lead. A proposed question addressing mixed motivations still needs a cited reason to suspect personal engagement.
3. Sol returns the complete [adaptive plan](../experiments/nova/adaptive_plan.py) first. All affected propositions, support changes, dependencies and four destinations belong there. The host checks all paths before publishing a local graph. Yes and Favourite can unlock a dependent question. Favourite records additional salience. No cannot confirm another proposition. Skip adds no testimony and moves away from that family. The rest of the response cannot supply a missing prerequisite.
4. The unbounded inventory section carries all other specific claims. It uses one object per finding with a unique ID, relation, original evidence row IDs and a compact string holding the form, basis, subject and optional cue. A reference can select a complete allowed field on the first cited row. A credited title needs the whole title and artist or composer in that row. The resolver never searches a different row for a missing field or treats a credit as an expression of taste. It derives no relation or subject on its own. An unresolved compact claim is excluded and reported. Counterevidence, prior testimony and group membership remain explicit.
5. [Worker replay](engine.py) checks that the full response reproduces the identical graph. Late failure blocks handoff. Claims on an inactive route remain conditional. The joint stage accepts new or materially refined inferences with independent support from distinct non-Personality connections. This stage preserves the individual source inventories.

## Reproduction and comparison

The synthetic checks work without private imports. Run the following from the repository root with the research environment active. The [worker packaging check](package.py) also needs the local wheels listed in the [setup notes](README.md).

```sh
python3.12 -IB -m unittest discover -s aws/private_sol -p 'test_*.py'
PYTHONPATH=.:tools:semantic/src:semantic/tests:aws/campus:aws/campus/inference:aws/campus/profile:aws/experiments/nova:aws/private_sol \
  python3.12 -B -m unittest discover -s aws/experiments/nova -p 'test_breadth_plan.py'
tools/test_private_sol_model.sh
```

From the repository root, use the existing private research environment with `python3.12 -IB aws/private_sol/<script>.py`. Keep all private outputs in the ignored study directory. No script below requires a paid request for offline analysis.

- [breadth_run.py](breadth_run.py) `check` verifies the authorized simulation, both baseline inputs and every response contract with an empty simulated response. `replay` checks original receipts. The separate `submit` command requires live authorization and is the only command that sends screened evidence. It reserves the attempt before submission and refuses a second debit for an unsettled call. The trial override is bound to this manifest. Old budget approvals never transfer to a new run.
- [breadth_audit.py](breadth_audit.py) reconstructs every request and streamed graph through the worker. It verifies prior answers, remapped evidence, health isolation, graph identity, every possible local vote and the unchanged ordinary worker reservation. This last check executes the real preflight with a mocked transport and no credentials.
- [breadth_export.py](breadth_export.py) reproduces all three trials and emits the complete catalog, CSV, player, four-way effects, timing, costs and two paired comparisons. The first comparison covers the completed source requests only. The previous adaptive Personality request exhausted its output limit. Its charge is included in total spend. All three trials simulate Yes through the selected path. Changes to questions also change the earlier testimony available to later connections.
- [breadth_review.py](breadth_review.py) `sample` freezes deterministic prior samples before submission. `prepare` randomizes the three source decks and two available joint decks independently by stage. Two offline AI judges see only anonymous questions, reasons and every branch. They assess the opening and the whole conversation separately. A separate AI review compares 100 earlier claims from each source baseline with the new same-source inventory. Only the same meaning and relation count as equivalent and a new claim can be matched once per baseline. All prior completed joint claims are reviewed separately. `score` checks reviewer files against the frozen binding and emits judgments and matched examples. None of the judgments affect the interview.
- [breadth_explorer.py](breadth_explorer.py) creates a standalone offline comparison viewer with searchable claims, cited evidence and independently playable branches. [breadth_validation.py](breadth_validation.py) is a separate playback-count diagnostic. It tests only already proposed listening episodes with a matching positive count and a literal title reference on the same row. The delivered graph and measured inventory remain fixed. Recovered proposals are excluded from live results.
- [Native checks](../../tools/test_private_sol_deck.sh) take the final wire array. These measurements assess local parsing and traversal. They do not predict how long the user takes to swipe.

## Interpretation

Exact subject recovery is sensitive to phrasing. Matching observations indicate evidence overlap and can support more than one interpretation. The sampled semantic review measures reproducibility against earlier discoveries, with more examples from large inventories. Individual truth, recall against an exhaustive ground truth and client preferences require independent validation. The entire local deck can be available while the remaining inventory is still streaming. The next request needs that inventory. The ordinary handler waits for the full response, so report both clocks and keep local timings separate from device performance.

## Private simulation results · December 30

The trial completed 13 Sol submissions and 13 validated responses with no retries. The aggregate input was 291,135 tokens and output was 99,219 tokens under the existing local price model. Estimates exclude prior image analysis, hosting and downstream processing. The sealed trial ceiling was $3.

| Common source measures | Adaptive | Consolidated | Breadth |
|---|---:|---:|---:|
| Proposals | 1,088 | 767 | 1,310 |
| Retained claims | 1,027 | 660 | 1,227 |
| Retained outside the context relation | 987 | 646 | 1,097 |
| Distinct cited observations | 1,192 | 888 | 1,299 |
| Distinct questions | 24 | 17 | 17 |
| Terminal answer paths | 141 | 192 | 180 |
| Yes and No lead to different next questions | 4 | 5 | 4 |
| One of Yes and No ends the stage | 4 | 1 | 3 |
| Median source readiness | 48.8 s | 27.1 s | 23.5 s |
| Median readiness on six shared nonempty stages | 148.8 s | 106.1 s | 93.4 s |
| Full source request time, summed | 1,007.8 s | 933.4 s | 1,021.4 s |
| Source cost | $2.0318 | $1.3451 | $1.4515 |
| Joint retained | Incomplete | 27 | 47 |
| Joint deck ready | Incomplete | 102.4 s | 125.1 s |
| Full joint response | Incomplete | 119.0 s | 156.3 s |
| Total estimated cost including failed calls | $2.7752 | $1.7426 | $1.9185 |

The new run reused 1,097 of 1,192 original cited observations and 820 of 888 consolidated ones. The same 100 earlier adaptive claims had 63 equivalents here and 43 in the consolidated study. Of those 100 comparisons, 35 had equivalents in both studies, 28 only in this study, eight only in the consolidated study, and 29 in neither. A separate consolidated sample had 64 equivalents, 35 related and one missing. Across the 27 earlier completed joint claims seven were equivalent, 15 related and five missing. These are source-local AI judgments with fixed samples, not an exhaustive accuracy estimate.

For source conversations, the blind AI reviews both favored the new run on six connections against adaptive and three against consolidated. They both favored the reference on three and two respectively. Three and seven were ties. The joint opinions split. The results show increased discovery alongside real losses in follow-up quality and some previous details.

### Verification and limits

The final stage received 1,224 eligible claims and 14 prior simulated answers. Three fitness context proposals stayed isolated. There were 1,274 retained claims, 102 overlapping consolidated propositions and 21 reachable questions. The separate diagnostic recovered 41 possible listening episodes with exact field references and playback counts. None were counted as live results. Native replay verified 280 paths and 850 taps. Offline browser tests exercised all 84 choices in the current player and 264 across the three-way comparison at both tested widths. All 316 Python checks passed. The package verified without publishing.

The ordinary worker would decline the joint request at a cumulative reservation of $3.0453 against its $2 maximum. Its conservative byte-based input bound and maximum output allowance differ from the research reservation and metered usage. Reconcile that reservation without weakening the guard, verify delivery timing in the actual handler, and improve joint recovery and total response time before release. This test changed no phone, pilot, distribution or deployed service.

Independent synthetic review found a remaining attribution risk. A generated free-text credit can name the wrong artist when its separate cue matches a cited title. Direct artist and title field references require both on the same row. Treat free-text attribution as unverified until it has an independent check.
