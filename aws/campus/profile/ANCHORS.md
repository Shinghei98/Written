# Optional ambiguity cards

Disabled by default. Build 92 on TestFlight uses the earlier review. No existing account is enrolled by this change.

For an offline walkthrough, open Written Staging → Device checks → Preview ambiguity cards. The [sample](../../../WrittenStaging/StagingAnchorPreview.swift) uses the shared swipe view with fictional Amazon and Personality data. Replay skips statements marked False until you undo the correction. Only those sample IDs persist on the device. This walkthrough does not exercise model calls or account storage.

## What students see

After an eligible app finishes saving, Grow offers questions. Declining or leaving the offer alone lets the student keep connecting. Approval authorizes a separate read of that app for up to two hours. An offer can show zero to three cards. The student can leave and return while Written remains in memory. Terminating the app clears pending offers. Saved answers live on the server.

Review is available for supported music, podcast, video, retail, language, gaming, calendar and photo imports. A single Apple Music connection offers one populated batch. The source-only path excludes Personality, X, Health and location. Background refreshes never grant consent.

Approving the full profile freezes eligible source answers and closes unfinished source work. The student can skip every offer and still approve the full review. Its zero to eight questions have no minimum. With no useful questions, the normal reveal continues.

## Photos

**Find a random sample** reads identifiers for all visible still images within the current iOS permission. Written shuffles the entire set once, before applying any limit. Every photo has an equal chance at each position in the queue. This includes the first few reads when time is short. Up to 50 images form the first batch. Smaller libraries use every eligible photo in shuffled order. Sampling is without replacement and has no date quotas. Limited access narrows the population. Hidden images are excluded. The student can preview the sample or choose up to 25 photos manually.

The sample alone is the default. An explicit switch adds the remaining authorized images up to 9,975 total. The existing 402-call ceiling leaves 399 full-review batches of 25 after three other calls. New student JPEGs in this build are limited to 400 KB each for the 4 GiB ceiling. Operator budgets, availability, prior receipts and the approved snapshot can limit the actual review further. The upload queue starts with the exact sample. Retries use the same approved order and never add new photos. iOS may pause uploads until the app reopens.

The 30-second deadline starts when the student approves questions. The phone reads four thumbnails at a time for up to ten seconds, reserving the rest for Luna, Sol and delivery. An early finish goes straight to review. Slow downloads, failed reads and images hidden or changed during the pass do not contribute labels. The accessible sample can therefore differ from the completed subset.

The dedicated photo request binds a temporary array of label sets to the current inventory nonce. PhotoKit identifiers, dates, locations and image bytes stay outside this call. The worker tallies labels, then Luna extracts literal claims and Sol proposes inferences. Each request reserves two calls. Empty samples skip the request. The server caps work at the remaining milliseconds supplied by the phone, and the phone independently drops late responses. Ready cards retain the normal answer window.

Approving a full profile captures only completed, still-visible uploads at handoff. It can include photos outside the first 50 when the student opted in. Late uploads cannot alter that job. At 5,000 uploaded images the full review reserves 203 calls, subject to existing spending controls.

## How an answer changes a profile

Luna extracts literal, numbered claims. The worker supplies the recorded action and checks each subject against its own observation. Sol receives the eligible original evidence and those extracts. Only Sol infers interests, experiences and relationships. It estimates how each answer could affect other uncertain findings in the same response. Existing term, evidence and card policies still control eligibility. Only the full review publishes Memories.

The [selection rule](../../../semantic/src/written_ontology/anchor_selection.py) sums the expected reduction in uncertainty over distinct related claims, with equal weight per claim. It excludes the question itself, repeated targets and supported cards. The initial cutoff is 0.15 bits. It is a pilot heuristic. Sol’s estimates have not been calibrated on student data. The source review adapts to each answer without another model call. The global shortlist discounts overlapping questions in advance.

- **True** and **Favourite** each provide one affirmative answer. Favourite also conveys emphasis.
- **False** creates a private, owner-scoped record with an explicit false value. It binds the original question, review and source scope. A global answer refers back to its verified swipe receipt. Eligible future Sol reads receive the active correction once. Matching reviewed propositions are filtered even if Sol proposes them again. The correction does not overturn other claims about the same subject.
- **Skip** advances without asserting anything. Sol never receives it as an answer.

Grow → Corrections lets the owner remove an active correction for future reviews. Removal does not change a completed profile or rewrite original swipe history. Disconnecting a required source deletes its active corrections. Stopping a source review clears the current round and preserves corrections from earlier rounds. Source-only model calls cannot read another app’s answers.

## Release boundary

The [database overlay](anchors.sql) is separate from the existing deployment. It requires an empty, closed installation with spending controls and the event pool already installed. Verify the new worker and database together in isolation before considering a release. The account gate defaults to false, with zero source jobs. The new global flow reserves one additional Luna call. The 402-call ceiling remains.

The optional build requires the two student flags and `WRITTEN_CAMPUS_ANCHORS`. The [archive checker](../../../tools/student_archive.py) accepts `--unsigned --anchors` for verification only. The default build keeps the older route. The [ontology handbook](../../../docs/WRITTEN-ONTOLOGY.md) clarifies corrections for readers and changes the prompt fingerprint on rebuild.

Local checks exercise the [selection rule](../../../semantic/tests/test_anchor_selection.py), [worker handoff](test_anchor_review.py), [SQL grants and lifecycle](test_anchor_sql.py) and [Swift contracts](../../../tools/test_campus_anchors_ios.sh). The [iOS workflow](../../../.github/workflows/campus-ios.yml) checks the unsigned opt-in archive. Live response quality, delivery time and an invited iPhone session remain unverified.
