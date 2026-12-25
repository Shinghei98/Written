# Written — current state

Updated 2026-12-25 · Branch `codex/pet-portrait-import` · Written 1.0.2 build 87 (`f1c5ce8`), photo and disconnect release.

## Build and release

The [Xcode project](Written.xcodeproj/project.pbxproj) is at **1.0.2 (87)**.
The photo and disconnect release follows build 86 (`0ee76d6`). The
[internal pilot](semantic/docs/INTERNAL_RECALL_TESTFLIGHT.md) uses
`WRITTEN_INTERNAL_RECALL`. Keep that flag off for public builds.

Build 85 includes [migrations](supabase/migrations) through **0535**.
The latest four add Memory term identity, Favourite responses, sticker checkout
and story progress. [Migration 0536](supabase/migrations/0536_favourite_claim_feedback.sql)
is deployed to the pilot. The worker loaded the Favourite update with an empty queue.
Build 86 introduced the Favourite label in Memories.

[Migration 0540](supabase/migrations/0540_disconnect_feedback_cleanup.sql) is live on the pilot. Build 86’s **Disconnect all** can remove connections with prior swipe feedback. The database trigger maintains the feedback record with its own permissions. The pilot skips unrelated migrations 0537–0539.

[0541](supabase/migrations/0541_atomic_disconnect.sql), [0542](supabase/migrations/0542_retire_import_storage.sql) and [0543](supabase/migrations/0543_import_cleanup_runner.sql) are live on the pilot. Disconnect all clears imported records and feedback, switches to a new folder and queues the previous folder for [server cleanup](supabase/DEPLOY.md#server-side-import-cleanup-05420543) in one transaction. The cleanup function, scheduler and account deletion function are deployed. The [updated iOS client](Written/Services/ImportStorage.swift) is in build 87. Build 86 still performs the old disconnect sequence.

The pilot runs [0544](supabase/DEPLOY.md#personality-photo-snapshots-0544) with the isolated `worker-0544-9274f35` deployment. The launch agent restarted with `b7d1297d960f` and an empty queue. Signed internal development build **87** was installed directly on one iPhone from an isolated build 86 checkout with the disconnect and photo updates, the dashboard location fix and photo timing enabled. Apple accepted [internal TestFlight build 87](https://appstoreconnect.apple.com/apps/6795311162/testflight/ios) from `f1c5ce8` and started processing it. The Release archive excludes the device timing code and test sample. Unrelated local policy changes and migrations 0545–0547 remain unreleased.

## How the pilot builds a profile

The [photo cutoff](supabase/migrations/0544_personality_photo_cutoff.sql) is live. Build 86 samples up to 500 photos and waits for them. The updated [phone](Written/Services/InternalImport.swift) freezes confirmed uploads when Personality, connection summaries and non-photo imports are ready. It rechecks access, visibility and asset revision. The server pins matching files to the import, including an empty set. Only a new Personality import can use later arrivals.

The [photo uploader](Written/Services/LibraryPhotoUploader.swift) sends visible stills newest first, preserving confirmed files and giving edits separate storage keys. [Background transfers](Written/Services/BackgroundWork.swift) refill in windows of 64 with up to 128 pending. A pass that began offscreen requests continued runtime when the app becomes active. Reopening resumes unfinished work after a force-quit. [Photo manifests](Written/Services/PhotoManifest.swift) use pages of 500 for large inventories and snapshots. Only the completed snapshot requests analysis.

## Favourite feedback

A Favourite is one Yes with strong agreement on that exact claim. Memories shows
it on the answered question and any directly matched claim. The learning export
preserves the flag on the eligible swipe. A future investigation can read the
owner's current confirmations separately from numbered source observations.
Blind replays omit this context.

## Verification

On the build 87 release tree, 149 worker tests, five server cleanup tests and Swift checks for the upload queue, snapshots and pending Health records passed. The signed app and notification extension both report 1.0.2 (87).

The [Favourite contract](tools/test_favourite_claim_flow.py) exercised the deployed
swipe and Memories endpoints with a rolled-back fictional account. It checked
retries, hiding, edits, study labels and the next global request without a model call.
The Swift claim checks and all 193 Python release tests passed, including the two Favourite contract tests.

The [disconnect regression](supabase/tests/0540_disconnect_feedback_cleanup_contract.sql) passed on the deployed database with rolled-back fictional records. It covers authenticated disconnect and retry, retained profile rows, other accounts and private permissions.

The [atomic reset](supabase/tests/0541_atomic_disconnect_contract.sql) and [reconnect](supabase/tests/0542_retire_import_storage_contract.sql) contracts cover rollback, account isolation, late writes and retries. A synthetic pilot test checked both replacement files byte for byte after the client exited and the server removed the retired files. All five [cleanup tests](tools/test_import_cleanup.mjs) and 172 worker tests passed. Both iOS configurations passed simulator typechecking.

The [cutoff contract](supabase/tests/0544_personality_photo_cutoff_contract.sql) passed with 5,001 staged photos and a legacy result upgrade. All 253 offline worker tests passed, including 5,000 photos and a combined manifest over 5 MiB. Local Swift → PostgreSQL → worker checks kept one job and one result with 0, 501 and 1,137 ready photos through all 1,511 arrivals and retries.

On a physical iPhone the visible inventory finished after an app switch and lock, including a minute-long server arrival gap. A separate automatic location update on launch queued a replacement analysis. The worker was stopped before Sol and the original result, unanswered card and responses were verified after restoration. The [dashboard](Written/Views/HomeView.swift) now waits for account restoration and checks again before saving a location.

iOS expired “Connecting Photos” during a redundant second scan after all uploads were confirmed. The installed fix starts that task only for new JPEGs and ends it after checking their receipts. Unchanged inventories skip the second scan. A device check with no missing files started no visible task or new analysis. Delayed activation passed synthetic checks.

Two instrumented build 87 trials used the same 500 visible photos with isolated names and receipts. All 500 arrived in each. Server arrivals spanned 86.5 seconds with 444 after switching apps, and 70.7 seconds with 409 after locking. The longest gap was 1.53 seconds. Both tasks reported success without expiry or a new failure notice. The locked run finished uploading before unlock. Only the final inventory update waited for foreground. The original analysis, pinned photos, cards and answers remained unchanged. Temporary server copies were removed and the regular internal build restored.

The [queue test](tools/test_photo_transfer_queue.swift) passed with 5,001 items, 0/64/128 recovered tasks, cancellation and coalesced completions. [Snapshot tests](tools/test_photo_manifest.swift) passed through 50,000 ready photos, including sparse receipts and interruption. Standard, internal and timing Swift type-checks passed.

An isolated iOS simulator uploaded 1,025 distinct synthetic photos through an app switch, excluding all hidden assets. Its 606-photo snapshot stayed fixed through the other 419 arrivals. Replaying the complete list against that import preserved the same 606 files, one job and one result. A second run retried only the one simulated HTTP 503 failure and finished all 1,025 with the original 581-photo snapshot intact. Simulator tests do not exercise hardware data protection.

## Suggested next checks

Verify build 87 in the internal TestFlight group. Test a longer transfer with iCloud-only assets, a background start and fast reconnect. Check the final inventory after suspension.
