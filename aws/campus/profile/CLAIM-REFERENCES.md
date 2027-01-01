# Evidence references in the student interview

**Accepted student baseline · January 1, 2027.** Use `refs-v1` with full input records, the original discovery and question instructions, and evidence references in the generated inventory. Keep the [breadth-v1](../../private_sol/BREADTH.md) interview policy, existing consent, model, early delivery and graph validation. Input grouping and explicit cache controls remain experimental. The [release template](release_profile.py) explicitly selects `1` only on the student task. The [reader](sol_student.py) selects this same default for `student_private`. It binds each response to its original prompt, schema and recorded format. Older records without a format replay as breadth.

| WRITTEN_STUDENT_CLAIM_REFS | New generation |
|---|---|
| Unset | References for the isolated student schema, original inventory elsewhere |
| `0` | Original breadth inventory, including for a student rollback |
| `1` | Student baseline with references in generated claims, saved as `refs-v1` |
| `packed-v1` | References plus [input packing, prompt consolidation and explicit caching](#packed-inputs) |
| `layout-v1` | References with [compressed input and explicit caching](#original-instructions-with-compressed-input) |

**Rollback.** Wait for the old student task to drain before switching the dispatcher. After a references receipt has been saved, retain a compatible image and set the generation flag to `0` for rollback. Revision 4 cannot replay the new receipts. The [database test](test_sol_student_sql.py) persists a references receipt, restores its answers and completes Personality and Memories under legacy generation.

## One request per stage

In `refs-v1` the [student adapter](sol_student.py) changes only the instruction and response schema for `inventory.claims`. The same model sees the entire screened packet, eligible leads and previous answers. It writes the same complete interview plan first. Early delivery still checks all routes and requires the final graph, supporting claims and answer effects to match. A user can upload another source while the inventory is being generated. Its dependent inference waits for the preceding answers and the complete receipt.

Sol chooses each proposition. Claims with the same relation, form and basis can share a header. The items each retain an explicit ID, ordered supporting rows, subject and optional cue. For example, assume two separate plain observations with the content “Orienteering · Trail club” and “Field recording · Audio club”. Sol could propose the following independent interests.

```json
{"r":"interest","f":"activity","b":"focus","items":["7:2|@1","8:1|@1"]}
```

Claim 7 points at the first part of row 2. Claim 8 points at the first part of row 1. They share a header but no evidence or answer effect. The number after `@` is a one-based position in the visible content delimited by ` · `. The first cited row is the only source for a reference. For an unsplit field, `@context` denotes the complete plain content. The [existing field resolver](../../experiments/nova/breadth_plan.py) continues to validate structured titles, credits and other allowed fields. An inferred subject still needs its own wording and grounding. The decoder never creates claims from a list of observations.

The original validator checks every expanded proposition. Duplicate inventory IDs are excluded together. A bad reference cannot shift any subsequent IDs or links. The inventory may not redefine a plan claim or attach new testimony to a planned decision. The stored response preserves the original compact items, format marker, response checksum, prompt and schema fingerprint, and deck digest. No additional model call, retrieval service, photo processing or prior claim summarizer is introduced.

## Verification

The [offline suite](test_sol_refs.py) covers all supported import shapes, same-row credits, reordered and multilingual text, missing fields, invalid IDs, counterevidence, scoped sources, mixed-format histories, streaming and publication. The full graph and evidence must remain unchanged when the same proposals are expressed using references. A live generation may choose different claims. Evaluate these separately.

For a private comparison keep records under ignored output directories. Freeze each run's screened rows and verify identical observation order. Use each run's own simulated answer trajectory and check the number of actual submissions. Compare time to a validated deck on paired nonempty sources separately from total processing. For a joint run with cached photo receipts, compare the Sol portion alone. Count proposed, admitted, contextual and published claims separately. A higher count by itself cannot establish better recall.

## December 31 private comparison

Frozen replay packed each consecutive run of proposals sharing the same header without reordering anything. The 1,394 additional claims, question graphs, simulated paths and 1,134 published Memories with citations matched. The compact inventory representation measured 39,335 tokens against 46,396 originally. This isolates representation size. It cannot predict how Sol will choose, order or phrase claims in a fresh generation.

The live comparison used the same screened export as the preceding student run, with 12 sources in the same order. Earlier answers reflect the corresponding generated decks and are simulated. Each run inherited its own earlier leads. Fitness stayed isolated. The new run reused the same 20 verified Luna receipts for the 500 images. It sent only screened text to Sol.

| Source measure | Earlier | Compressed |
|---|---:|---:|
| Processing across 12 sources | 1,059.0 s | 932.9 s |
| Median playable time across four paired nonempty decks | 99.9 s | 83.2 s |
| Accepted source propositions | 1,303 | 1,428 |
| Accepted propositions outside context | 1,110 | 1,296 |
| Distinct cited observations | 1,347 | 1,278 |
| Unique playable questions | 14 | 14 |
| Nodes with different destinations by answer | 6 | 3 |
| Nodes with different destinations for Yes and No | 5 | 3 |

Exact agreement covered 448 of 1,303 earlier source propositions and 1,163 of 1,347 previously cited observations. One independent AI reviewer checked a sample of 100 earlier source claims selected by a stable hash of connection, subject, form and relation. The reviewer counted 68 with the same meaning, 24 related and eight missing. This is a single-run agreement check with heavy representation of large inventories. It does not measure truth or generalization.

The output format reduced writing per item, particularly for Music. The first deck still depends on the independent question plan. YouTube used fewer visible tokens but more reasoning tokens and took longer. One extra separator in a literal cue excluded one item. No field reference failed. Existing semantic checks excluded 80 nonliteral exposure subjects, including all 33 proposals from the aggregate photo summary. Keep the literal attribution rule. The next trial should distinguish exact referenced context subjects from freely phrased inferences and measure how often the four choices change the next question.

## Full interview results for refs-v1

All 97 offline tests passed. Re-encoding the earlier proposals preserved all accepted source claims, published claims and routes in replay. The separate fresh run completed all 13 stages on the first submission. Total Sol request time fell from 1,170.5 to 1,045.7 seconds and the standard-rate ledger estimate fell from $1.740474 to $1.624099. The inventory used 29.8% fewer tokens. The time comparison excludes AWS startup, uploads, user actions and image inference.

Personality received the same 2,711 evidence rows. Its preceding leads and simulated testimony differed. Its deck was ready in 109.7 seconds versus 107.4 earlier, and Sol finished in 134.0 versus 130.1. Accepted joint propositions rose from 50 to 55. An independent AI review of the 50 earlier joint claims found 12 equivalent, 28 related and 10 missing. Across the entire profile, published claims increased from 1,134 to 1,324, with 433 exact matches.

Two independent AI reviewers saw randomized pairs with run labels hidden. Of seven stages with cards on at least one side, both preferred five new decks and one earlier deck and tied one. Six stages abstained in both runs. Over the full interview, nodes where the answer changed the destination fell from 10 to five. The Swift reader verified all 804 new and 993 earlier terminal paths. One pair of live runs cannot separate model variability from format effects. Continue tracking context, joint claims and answer-dependent routes against this baseline.

## Packed inputs

The [packet encoder](sol_packet.py) groups only consecutive rows with equal source, action and date. Each item retains its own ID, visible content and event. Music tables and the field directory are untouched. At Personality, consecutive earlier claims can share source, form, relation and status. Every item retains its exact subject, citations, opposing evidence, testimony and group scope. Only trailing defaults can be omitted. Prior answers with known fields can use fixed columns. Each transformation uses the local tokenizer and must save tokens. The worker expands the result and compares canonical JSON before submission. It expands again before resolving evidence references. No model input or output is inferred locally.

The [guide](sol_guide.py) consolidates discovery and ranking instructions, keeps the existing term policy, interview controls, relation definitions, stage restrictions and evidence rules, and requests minified JSON. Exact output formatting remains a model choice. The complete graph still precedes the inventory. The [reader](../../experiments/nova/anchor_reader.py) uses one explicit 30-minute cache breakpoint at the last shared instruction for this format. All private data and the variable layout legend follow it. No second call, extended cache lifetime or change of reasoning effort is required. [OpenAI prompt caching](https://developers.openai.com/api/docs/guides/prompt-caching/)

The private experiment separately guards for a 30-minute write on every input token before submission. The existing student ledger still uses the ordinary input rate. Use the actual read and write counts on each receipt when comparing costs. The ledger can overestimate or underestimate the invoice. [OpenAI API pricing](https://developers.openai.com/api/docs/pricing/)

The [packet tests](test_sol_packet.py) cover grouping, defaults, answer columns, unknown fields, exact reconstruction and selection by token cost. The [integration tests](test_sol_packed.py) check every supported import shape, actual eligibility controls, isolation, cache boundaries, mixed histories and all 16 pairs of choices in a synthetic interview. The synthetic tests use a deterministic size counter for clean checkouts. The private replays use the pinned offline tokenizer. All 26 earlier requests were reconstructed and checked against their request hashes. Packing the same data reduced the references run's data portion from 219,885 to 187,012 tokens before any new model generation.

## Packed live comparison

The isolated worker ran each of 12 sources and Personality once, with the same observation order, high reasoning effort and 20 verified saved image receipts. Each run followed its own simulated Yes path. The full offline suite for this change passed 257 checks. The Swift reader traversed all 1,108 terminal paths in the new interview.

| Measure | Original | References | Packed |
|---|---:|---:|---:|
| Total Sol processing, seconds | 1,170.5 | 1,045.7 | 1,053.0 |
| Source worker processing, seconds | 1,059.0 | 932.9 | 870.3 |
| Personality deck after Sol submission, seconds | 107.4 | 109.7 | 101.4 |
| Personality completion after submission, seconds | 130.1 | 134.0 | 203.5 |
| Input tokens | 273,137 | 280,795 | 242,322 |
| Cache reads | 12,042 | 12,452 | 41,646 |
| Sol estimate including cache pricing | $1.859 | $1.746 | $1.484 |
| Distinct internal source claims excluding context | 1,110 | 1,296 | 1,009 |
| Published claims | 1,134 | 1,324 | 1,036 |
| Answer-dependent destinations | 10 | 5 | 7 |

Relative to references, the packed guide saved 5,596 instruction tokens. Grouping the new run's actual packets saved 33,196 data tokens before accounting for changes in prior answers and leads. Output formatting overhead fell from 5,967 tokens to zero. The model produced more output overall. Personality retained all 2,711 evidence rows but proposed 414 claims, of which 60 survived the simulated path. The validator rejected 218 for lacking independent support from two connections.

The two AI reviewers scored six shared decks with labels hidden. Summing their scores per deck gave one improvement, two ties and three declines against references. A 100-claim sample from references yielded 55 equivalent, 42 related and three missing source claims. Of all 55 earlier joint claims, three were equivalent, 29 related and 23 missing at the joint stage. A change in subject scope or relation counts as related. These measure consistency with one generation. They cannot isolate the effect of the prompt from ordinary variation and preceding testimony.

## Original instructions with compressed input

`layout-v1` uses the complete `refs-v1` discovery, ranking, branching and inventory instructions and the same response schema. The [layout function](sol_guide.py) appends a description of the packed columns and their defaults after the cache breakpoint. Earlier observations keep their own source-local identifiers. The [request builder](../../experiments/nova/anchor_reader.py) marks the fixed instructions for 30-minute caching. The column description, observations, leads and answers follow the breakpoint. The [encoder](sol_packet.py) checks canonical equality before submission. No retrieval, evidence filtering or secondary inference is added.

The [layout tests](test_sol_layout.py) cover student isolation, all import formats, Personality with previous answers, marker injection, field resolution, early delivery and mixed histories. The local suites passed 263 tests including the database integration cases. Replaying all 13 earlier receipts against the new input representation preserved all 1,324 published claims. This replay checks the implementation. It cannot measure how Sol interprets a new presentation of the same data.

The fresh isolated run completed all 12 connections and Personality with one live Sol call each, no retries and 20 locally replayed image responses. The worker checked instruction and schema fingerprints before each submission. Offline reconstruction checked each request against its own saved digest and the ordered evidence against the earlier generation. Each generation followed its own simulated Yes answers.

| Measure | References | Packed | Layout |
|---|---:|---:|---:|
| Median playable time for five shared sources, seconds | 69.2 | 76.8 | 85.2 |
| All source workers, seconds | 932.9 | 870.3 | 940.7 |
| Personality deck after submission, seconds | 109.7 | 101.4 | 118.1 |
| Personality completion after submission, seconds | 134.0 | 203.5 | 143.4 |
| Total Sol processing, seconds | 1,045.7 | 1,053.0 | 1,064.6 |
| Input tokens | 280,795 | 242,322 | 247,164 |
| Output tokens including reasoning | 91,486 | 93,734 | 93,991 |
| Sol estimate including cache activity | $1.746 | $1.484 | $1.501 |
| Distinct source claims excluding context | 1,296 | 1,009 | 1,058 |
| Accepted Personality claims | 55 | 60 | 74 |
| Published claims | 1,324 | 1,036 | 1,092 |
| Questions with different destinations by answer | 5 | 7 | 6 |

Grouping the fresh packets saved 31,232 data tokens. The layout markers and column descriptions added 953. Receipts reported 41,667 cache reads and 19,126 writes in tokens. The standard-rate ledger estimated $1.578. The cache-adjusted estimate above excludes earlier photo inference and infrastructure. The Sol clock excludes device uploads, worker startup and user response time.

Layout retained 1,148 of 1,278 previously cited source observations and 377 of 1,428 exact References propositions. The fixed 100-claim sample from References contained 45 equivalent, 48 related and seven missing claims. The separate sample of 100 Packed claims yielded 43 equivalent, 37 related and 20 missing. Large inventories dominate these samples. Of 55 References joint claims, seven were equivalent, 38 related and ten missing at Personality. All 2,711 eligible rows reached Personality. The worker accepted 74 of 75 proposed joint claims.

Two independent AI reviewers scored randomized interviews with run labels hidden. On six shared decks the summed scores favored Layout twice, tied three times and favored each comparison run once. The Swift reader traversed all 2,220 terminal routes. These are quality judgments and agreement measures from a single profile. Model variability and different prior answers prevent causal conclusions.

Keep `layout-v1` opt-in. The largest loss was in experience claims, down from 295 to 58 against References. One source alone produced 203 episode proposals without the required evidence cue. Check generated citations for actions and exact subject attribution before another timing trial. Preserve the validator and all four answer controls.
