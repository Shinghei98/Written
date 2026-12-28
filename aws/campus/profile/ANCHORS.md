# Optional ambiguity cards

Disabled by default. Internal build 93 includes the invitation-gated review when archived with the student and anchor flags. Build 92 uses the earlier review. No existing account is enrolled by this change.

For an offline walkthrough, open Written Staging → Device checks → Preview ambiguity cards. The [sample](../../../WrittenStaging/StagingAnchorPreview.swift) uses the shared swipe view with fictional Amazon and Personality data. Replay skips statements marked False until you undo the correction. Only those sample IDs persist on the device. This walkthrough does not exercise model calls or account storage.

## What students see

After an eligible app finishes saving, Grow offers questions. Declining or leaving the offer alone lets the student keep connecting. Approval authorizes a separate read of that app for up to two hours. An offer can show zero to three cards. The student can leave and return while Written remains in memory. Terminating the app clears pending offers. Saved answers live on the server.

Review is available for supported music, podcast, video, retail, language, gaming, calendar and photo imports. A single Apple Music connection offers one populated batch. The source-only path excludes Personality, X, Health and location. Background refreshes never grant consent.

Approving the full profile freezes eligible source answers and closes unfinished source work. The student can skip every offer and still approve the full review. Its zero to eight questions have no minimum. With no useful questions, the normal reveal continues.

## Photos

**Shuffle my photos** shuffles all visible still images in the current iOS permission once without replacement. Every date is eligible. The phone keeps the full ordered selection in memory with the offer. The saved inventory contains a count and random generation ID. Hidden images are excluded. Students can also choose up to 25 stills manually.

On approval the phone starts four thumbnail reads and replaces each as it finishes. Collection ends when the queue runs out or 30 seconds elapse, whichever comes first. There is no photo-count target for this pass. Slow iCloud downloads can bias the result toward locally available images. Failed, hidden, revoked, edited and late results are excluded. Each contributing image supplies up to four distinct label votes.

The phone sends only a tally of images and label counts tied to the saved generation through `campus-photo-anchors-us-v2`. Empty results skip both calls. The database checks inventory, operator limits and consent, and drops the temporary tally on pickup, withdrawal or expiry processing. Luna extracts claims and Sol proposes questions after the tally freezes. Their separate response timeout is 30 seconds. Displayed cards retain their normal answer window.

For a shuffled connection, uploading JPEGs is a separate opt-in. Only the approved upload order is persisted across restarts. A full review can include up to 9,975 images from that order under the 402-call ceiling. Three non-image calls leave 399 batches of 25. Each new JPEG is limited to 400 KB under the 4 GiB ceiling. Full approval captures only eligible completed uploads at that point. Late uploads cannot alter that review. The full review uses answers without adding the label tally again.

## How an answer changes a profile

Luna extracts literal, numbered claims. The worker supplies the recorded action and checks each subject against its own observation. Sol receives the eligible original evidence and those extracts. Only Sol infers interests, experiences and relationships. It estimates how each answer could affect other uncertain findings in the same response. Existing term, evidence and card policies still control eligibility. Only the full review publishes Memories.

The model instructions and worker do not impose a count on extracts, candidate questions or links. The worker evaluates all eligible proposals and distinct grounded links returned within the provider response budget. The existing evidence rules, input and output token budgets, timeouts and spending controls still apply. The display limits apply after scoring.

The [selection rule](../../../semantic/src/written_ontology/anchor_selection.py) sums the expected reduction in uncertainty over distinct related claims, with equal weight per claim. It excludes the question itself, repeated targets and supported cards. The initial cutoff is 0.15 bits. It is a pilot heuristic. Sol’s estimates have not been calibrated on student data. The source review adapts to each answer without another model call. The global shortlist discounts overlapping questions in advance.

- **True** and **Favourite** each provide one affirmative answer. Favourite also conveys emphasis.
- **False** creates a private, owner-scoped record with an explicit false value. It binds the original question, review and source scope. A global answer refers back to its verified swipe receipt. Eligible future Sol reads receive the active correction once. Matching reviewed propositions are filtered even if Sol proposes them again. The correction does not overturn other claims about the same subject.
- **Skip** advances without asserting anything. Sol never receives it as an answer.

Memories → Corrections opens a private card below the claim lists, even before Personality is complete. Only expanding the card loads the owner’s corrections. Leaving Memories or backgrounding the app closes it. The owner can remove a correction for future reviews. Removal does not change a completed profile or rewrite original swipe history. Disconnecting a required source deletes its active corrections. Stopping a source review clears the current round and preserves corrections from earlier rounds. Source-only model calls cannot read another app’s answers.

## Release boundary

The [database overlay](anchors.sql) is separate from the existing deployment. It requires an empty, closed installation with spending controls and the event pool already installed. Verify the new worker and database together in isolation before considering a release. The account gate defaults to false, with zero source jobs. The new global flow reserves one additional Luna call. The 402-call ceiling remains.

The optional build requires the two student flags and `WRITTEN_CAMPUS_ANCHORS`. The [archive checker](../../../tools/student_archive.py) accepts `--unsigned --anchors` for CI and `--archive --anchors` for a signed local archive. Neither mode uploads or changes provisioning. Use TestFlight Internal Only in Organizer for internal distribution. The default build keeps the older route. The [ontology handbook](../../../docs/WRITTEN-ONTOLOGY.md) clarifies corrections for readers and changes the prompt fingerprint on rebuild.

Local checks exercise the [selection rule](../../../semantic/tests/test_anchor_selection.py), [worker handoff](test_anchor_review.py), [SQL grants and lifecycle](test_anchor_sql.py) and [Swift contracts](../../../tools/test_campus_anchors_ios.sh). The [iOS workflow](../../../.github/workflows/campus-ios.yml) checks the unsigned opt-in archive. Live response quality, delivery time and an invited iPhone session remain unverified.
