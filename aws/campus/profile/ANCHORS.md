# Optional ambiguity cards

Disabled by default. Build 92 on TestFlight uses the earlier review. No existing account is enrolled by this change.

For an offline walkthrough, open Written Staging → Device checks → Preview ambiguity cards. The [sample](../../../WrittenStaging/StagingAnchorPreview.swift) uses the shared swipe view with fictional Amazon and Personality data. Replay skips statements marked False until you undo the correction. Only those sample IDs persist on the device. This walkthrough does not exercise model calls or account storage.

## What students see

After an eligible app finishes saving, Grow offers questions. Declining or leaving the offer alone lets the student keep connecting. Approval authorizes a separate read of that app for up to two hours. An offer can show zero to three cards. The student can leave and return while Written remains in memory. Terminating the app clears pending offers. Saved answers live on the server.

Review is available for supported music, podcast, video, retail, language, gaming and calendar imports. A single Apple Music connection offers one populated batch. Selected photos and the Personality reply enter the full review. The source-only path excludes photos, Personality, X, Health and location. Background refreshes never grant consent.

Approving the full profile freezes eligible source answers and closes unfinished source work. The student can skip every offer and still approve the full review. Its zero to eight questions have no minimum. With no useful questions, the normal reveal continues.

## How an answer changes a profile

Luna extracts literal, numbered claims. The worker supplies the recorded action and checks each subject against its own observation. Sol receives the eligible original evidence and those extracts. Only Sol infers interests, experiences and relationships. It estimates how each answer could affect other uncertain findings in the same response. Existing term, evidence and card policies still control eligibility. Only the full review publishes Memories.

The [selection rule](../../../semantic/src/written_ontology/anchor_selection.py) sums the expected reduction in uncertainty over distinct related claims, with equal weight per claim. It excludes the question itself, repeated targets and supported cards. The initial cutoff is 0.15 bits. It is a pilot heuristic. Sol’s estimates have not been calibrated on student data. The source review adapts to each answer without another model call. The global shortlist discounts overlapping questions in advance.

- **True** and **Favourite** each provide one affirmative answer. Favourite also conveys emphasis.
- **False** creates a private, owner-scoped record with an explicit false value. It binds the original question, review and source scope. A global answer refers back to its verified swipe receipt. Eligible future Sol reads receive the active correction once. Matching reviewed propositions are filtered even if Sol proposes them again. The correction does not overturn other claims about the same subject.
- **Skip** advances without asserting anything. Sol never receives it as an answer.

Grow → Corrections lets the owner remove an active correction for future reviews. Removal does not change a completed profile or rewrite original swipe history. Disconnecting a required source deletes its active corrections. Stopping a source review clears the current round and preserves corrections from earlier rounds. Source-only model calls cannot read another app’s answers.

## Release boundary

The [database overlay](anchors.sql) is separate from the existing deployment. It requires an empty, closed installation with spending controls and the event pool already installed. Verify the new worker and database together in isolation before considering a release. The account gate defaults to false, with zero source jobs. Each source request reserves two calls against the shared spending controls. The new global flow reserves one additional Luna call. The 402-call ceiling remains. The student photo cap of 25 is unchanged.

The optional build requires the two student flags and `WRITTEN_CAMPUS_ANCHORS`. The [archive checker](../../../tools/student_archive.py) accepts `--unsigned --anchors` for verification only. The default build keeps the older route. The [ontology handbook](../../../docs/WRITTEN-ONTOLOGY.md) clarifies corrections for readers and changes the prompt fingerprint on rebuild.

Local checks exercise the [selection rule](../../../semantic/tests/test_anchor_selection.py), [worker handoff](test_anchor_review.py), [SQL grants and lifecycle](test_anchor_sql.py) and [Swift contracts](../../../tools/test_campus_anchors_ios.sh). The [iOS workflow](../../../.github/workflows/campus-ios.yml) checks the unsigned opt-in archive. Live response quality, delivery time and an invited iPhone session remain unverified.
