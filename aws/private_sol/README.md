# Private TestFlight interview

**Development baseline** · [Full discovery and selective adaptive questions](BREADTH.md) (`breadth-v1`). Use this revision for future private comparisons. New benchmark manifests select `breadth=True` explicitly. Existing pairings keep their original policy. The rollout and budget checks in the baseline report remain open.

The [isolated target](../../tools/private_sol_archive.py) for 1.0.2 (97) pairs with one screened import. It exercises the interview in connection order. It has no account sync, live provider sign-in, campus API, profile publishing, matching, or database dependency. It uses the existing app identifier, so installation replaces the older Written binary on that device. Apple accepted the internal-only upload on December 30, 2026. Apple processing, assignment and installation are separate checks.

## Build 97 and the private interview

1. A trusted importer checks authorization for this owner, each source, cross-source use and the final Personality review. [Provisioning](provision.py) takes the approved projections and an explicit verification callback. It preserves event groups, replaces identifiers, binds the exact manifest and creates a random pairing secret. Keep the owner-only pairing file outside the app, logs, chat and source control. An invitation confers access to the private session.
2. The [app](../../Written/Views/PrivateSolGrowView.swift) asks to analyze each connected source. The [gateway](handler.py) only accepts the owner session token, a stage operation, the current revision, a ticket and selected votes. Session state changes use conditional writes. Duplicated deliveries cannot start a second paid call. A refresh can recover an installed deck. A closed or expired session cannot be reopened. Disconnecting revokes delivery. It cannot cancel a request already sent.
3. The [worker](engine.py) reconstructs eligible prior answers by replaying exact validated receipts, then requests one new [conditional interview](../experiments/nova/conditional_deck.py). Sol receives observations from this source and authorized earlier context. After Personality it receives the eligible original records, earlier indications and selected testimony together. Health uses a separate request with no earlier context and is excluded from subsequent prompts. Favourite affirms and marks salience. Skip leaves the proposition unsettled. Updating support for another claim does not make it a verified fact.
4. Every permitted path is resolved locally by the worker. It merges identical subtrees. The [native decoder](../../Written/Services/PrivateSolDeck.swift) checks every edge, binding, terminal, depth and repeated question on each path before the [model](../../Written/Services/PrivateSolModel.swift) publishes a playable deck. The loading animation remains active until this succeeds or there is an explicit failure or abstention. No elapsed time predicts readiness. Only completing a deck initiates a save. A lost commit response can be retried. Incomplete paths are refused. Unsaved in-progress swipes restart at the first card after re-pairing.
5. A source allows up to three answers and Personality up to eight. There is no fallback question list. A valid abstention is a separate state. A failed paid request requires operator investigation. Rechecking it does not resubmit it.

## Operator boundary

[Photo ingestion](vision.py) accepts explicitly approved batches for Luna or verified owner-bound receipts. It combines frames before screening and requires per-observation permission. New batches require a durable budget reservation and a receipt sink. Previously sealed imports must be verified by their original importer. The December run verified the original Luna observation file against the freeze, checked the model and request provenance, rebuilt its approved vocabulary projection and compared it with the frozen import. It transmitted screened photo terms only. A separate live synthetic probe exercised one new Luna request and verified replay. Neither an operator's private test nor an app connection confers authority over another person's records.

Use a fresh private output directory under ignored `out/private-sol-release` and a restrictive umask. Call `provision.bundle(name, projections, check_screened, simulation)` with ordered triples of source ID, display label and approved observation cards. End with `combined` containing Personality terms. The callback must return exactly True for each approved projection. Keep the original import, permission record and unsafe material outside the release directory. Upload only `input.json` and `state.json` under the session prefix printed to the private prefix file. Never upload the pairing secret. Use `provision.py pair DIRECTORY API_ID` then [check_session.py](check_session.py) against the private file to verify access without generating a card.

Storage, credential and service stacks are separate from the pilot in us-east-1. The [private bucket](storage.json) requires TLS, blocks public access and uses server-side encryption. Review objects have a seven-day lifecycle from their own creation, with session access limited to one day for simulations and six days for owner use. The setup ciphertext expires after one day. The [credential stack](vault.json) retains the service binding. Use only a project credential, encrypted to the bootstrap public key. After private worker setup, regenerate the [service](service.py) without the envelope argument to remove secret write and decryption grants. No API request log is configured. Responses use disabled storage. The Sol reservation ceiling of USD 2 per session covers anchor requests only, using the experiment's token rates.

## Verification

Apple acknowledged the internal-only upload on December 30 at 17:46 UTC. The deployed service template used the verified ZIP below. Checks on the final template confirmed removal of bootstrap privileges. A read-only check accepted the separate unopened operator session and rejected an unknown pairing token.

The iPhone simulator completed 12 screened sources and Personality with 13 new Sol requests, 26 immediate simulated Yes answers and no abstentions. The combined request contained 21 eligible votes and 41 leads. Two private fitness votes stayed out. Four of the 26 questions had different Yes and No destinations along that path. Reconstruction matched all 13 prompt, model and schema digests. Independent native traversal verified 370 terminal paths across 1,010 simulated taps.

| Measurement | Result |
| --- | ---: |
| Median source preparation | 36.1 s |
| Source range | 14.2–105.9 s |
| Personality preparation | 126.8 s |
| Total preparation and saves | 709.0 s |
| Median server save | 301 ms |
| Slowest local transition to a further card, excluding frame rendering | 0.012 ms or less |
| Sol input and output tokens | 188,512 and 45,240 |
| Estimated Sol anchor cost | USD 1.01416 |

The separate UI run rendered the live decks offline. Vision recognized the question and four controls on all 26 screens. The check observed motion during 15 waits including two injected cases for failure and abstention. It also recognized the terminal messages. These results cover a single screened import and a single real service path with simulated choices. Browser and simulator replays do not establish physical-device performance or semantic accuracy for other people. Server, photo processing and profile costs are separate. The synthetic Luna probe used 276 input tokens and 56 output tokens.

The 34 private Python tests and 81 inference and release regressions passed. The earlier frozen replay also passed 928 routes across 3,740 native taps.

The [packager](package.py) requires the native Python 3.12 environment and the matching Linux x86-64 wheels under `out/private-sol-release/deps`. Its allowlist excludes imports, operator tools and credentials. Build 97 used worker SHA-256 `87cb85ef9d14991231c703c4b61ee1628a3502ab4fe3bdbbe4b9636cf5fdb051`.

```sh
python3.12 -IB -m unittest discover -s aws/private_sol -p 'test_*.py'
python3.12 -IB aws/private_sol/package.py --check
tools/test_private_sol_model.sh
tools/test_private_sol_deck.sh "$DELIVERIES"
tools/test_private_sol_ui.sh "$SIMULATOR_ASSETS" "$DELIVERIES"
python3 -IB tools/private_sol_archive.py --status "$ARCHIVE_FOLDER"
```

[The live simulator driver](../../tools/run_private_sol_interview.sh) needs an unopened simulation session, the private pairing file and an isolated simulator. It selects Yes immediately, measuring phase transitions and synchronous swipe handling separately from rendering. [The audit](report.py) rebuilds the prompts and all branches using the exact session manifest, private receipts and final state. It produces a private local HTML report and a JSON delivery array for exhaustive native replay. The [UI replay](../../tools/test_private_sol_ui.sh) uses a fresh simulator, renders the same SwiftUI view and checks text and controls by on-device OCR. It drives the model directly. Never publish the private reports or use simulated answers as testimony for an owner.

The [fresh phone trial gate](../../tools/phone_trial_gate.py) requires a separate isolated cold trial and a single verified set of at least 30 simultaneous distinct concepts before a fresh swipe invitation. Short sequential decks do not satisfy that handoff check. Never combine stages or simulated votes to claim a pass.
