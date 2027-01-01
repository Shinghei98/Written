# Written — current state

Updated 2027-01-01 22:48 UTC · Branch `main` · Homepage navigation update based on `d731dfba`.

**[PetSmart](web/en-us/index.html#level-pets) · January 1.** The [privacy notice](web/en-us/privacy/index.html) and [technical book](web/en-us/ontology/index.html) describe one-time sign-in in supported student builds. The three-source picker passed Chrome and WebKit checks at 12 widths. The iPhone has the signed local student preview 1.0.2 (99) with this importer. App changes are uncommitted. WebKit fixtures, student review and worker tests passed. Live account import remains unverified. No TestFlight upload.

**[Written website](web/README.md) · January 1.** Removed the homepage Written Lab section and links in the homepage, reader and careers navigation. Profiles now leads directly into Stories. Local Chrome and WebKit checks passed on all three pages at five widths, including the mobile Stories link. The v25 film, [Inside Written](web/en-us/ontology/index.html#book-2) and careers listing content are unchanged. Verify production after deployment.

**[Careers](web/en-us/careers/index.html) · January 1.** Six color placeholders rotate every 4.35 seconds in a Stories postcard stack. Local Chrome and WebKit passed autoplay, controls, role filters and 17 widths. Verified the six application headings without submissions. The [application form](web/en-us/careers/apply/index.html) and its script remain unchanged. Verify the live listing and role links after deployment.

**[Student baseline](aws/campus/profile/CLAIM-REFERENCES.md) · [revision 5 live](aws/campus/profile/STUDENT-SOL.md#student-revision-5).** New student interviews use `refs-v1` with full inputs and the existing `breadth-v1` policy. The worker preserves prior answers, streams validated decks and can overlap four Luna requests. A clean export matched the AWS source package and passed 468 offline checks. CloudFormation completed the update. The dispatcher references revision 5 and its schedule is enabled. Keep the current image for rollback and set the generation selector to `0`. The shared $20 cap is unchanged. No pilot or database deployment.

**Local iPhone verification.** CoreDevice confirmed an in-place install of the existing signed student preview, Written 1.0.2 (99). All 365 app inputs, signatures and symbol pairs matched. The phone was not launched for a new interview. No new TestFlight upload or fresh paid profile run.

**Internal build 97.** Apple accepted **1.0.2 (97)** for internal-only TestFlight at 17:46 UTC and reported processing. The [archive verifier](tools/private_sol_archive.py) checked signing, symbols and acknowledgement. Its [decoder](Written/Services/PrivateSolDeck.swift), [model](Written/Services/PrivateSolModel.swift) and [view](Written/Views/PrivateSolGrowView.swift) match the archived sources. Group availability, installation and physical-device behavior remain unconfirmed.

**[Full discovery interview](aws/private_sol/BREADTH.md) · earlier private benchmark.** `breadth-v1` completed 12 connections and Personality with one Sol request each and no retries. Estimated usage cost was $1.9185 under the $3 research ceiling. Sol produced a four-answer graph before the detailed inventory. The run retained 1,227 source and 47 joint claims with 21 distinct questions. Across six comparable nonempty sources, median local deck readiness was 93.4 seconds against 106.1 in [consolidated](aws/private_sol/CONSOLIDATION.md) and 148.8 in [adaptive](aws/private_sol/ADAPTIVE.md). Full source response times totaled 1,021.4 seconds. Recovery in a 100-claim sample rose from 43 to 63 equivalents, but only seven of 27 earlier joint claims had equivalents. Blind AI reviewers preferred three new source decks and two consolidated decks, with seven ties.

**Verification and rollout.** An isolated export reproduced the [13-stage offline audit](aws/private_sol/breadth_audit.py) exactly. The 341 interview tests, 33 release checks and offline worker packaging passed. Swift traversed 280 paths and 850 simulated taps. The ordinary worker waits for the full inventory and would decline Personality at a $3.0453 cumulative reservation against its $2 maximum. Reconcile that reservation, check free-text attribution, improve joint recall and measure delivery on a device. Build 97 supports this protocol. A phone trial requires a private worker rollout and new pairing with `breadth=True`. No deployment, TestFlight upload or pilot change was made.

**Grow and Memories · student 94.** [Personality](Written/Views/CampusProfileControl.swift) now holds consent, progress, retry and stop controls within the connected row. The initial unavailable state stays collapsed. Active analysis and unconfirmed stop requests keep their controls visible. Grow has no separate Private profile or Corrections panel. [Corrections](Written/Views/CampusCorrections.swift) sits beside the private review tools in Memories, below Hidden and above Photos. It works before Personality, loads private statements on expansion and closes on backgrounding or leaving Memories. Undo still requires confirmation and affects future analysis only.

**Student 94 verification.** All 359 isolated release inputs matched the local snapshot. The [archive verifier](tools/student_archive.py) checked both signatures, both build numbers, the student and question routes, the photo permission notice and staging and checkout exclusions. Both symbol sets matched the archive. The compiled app included the new Personality, change-reply and Corrections controls and excluded the old Private profile heading. Source, release, account isolation, withdrawal, claim review, hometown, notification and offline Grow replay checks passed locally. The new layout still needs a phone check. This revision changes no deployed backend or worker permissions.

**Student 93 · invitation required.** The signed archive passed [checks](tools/student_archive.py) for the opt-in student route, random photo review, app and notification extension. Both symbol sets matched. The archive excludes staging replay resources, legacy analysis and checkout. The [worker](aws/campus/profile/anchor_review.py) and [selector](semantic/src/written_ontology/anchor_selection.py) score eligible proposals without fixed counts for Luna extracts, Sol questions, related claims or target inventory. The user still sees at most three questions per connection and eight after Personality. Provider capacity, eligibility and spending safeguards still apply. The profile worker and database support the new flow. Access remains off.

[Selector](semantic/tests/test_anchor_selection.py), [worker](aws/campus/profile/test_anchor_review.py), [database](aws/campus/profile/test_anchor_sql.py) and archive checks passed locally, including a winning 1,025th candidate with 2,048 links. The isolated [worker and database rehearsal](aws/campus/profile/ANCHORS.md) used simulated model replies. Live inference and an invited device session remain unverified.

**Written Staging · installed on iPhone.** Xcode signed, installed and launched the updated Debug app on December 28. The tester confirmed it opened. In **Grow with Data 1 → Try Photos → Scan my photos** the [scanner](WrittenStaging/StagingPhotoScanner.swift) shuffles all visible authorized photos, reads four thumbnails concurrently until exhaustion or 30 seconds, and rechecks access and revisions. iCloud may download thumbnails. No uploads, hosted calls, pilot enrollment or distribution.

**Offline Photos review.** [Simulated Sol links](tools/staging_photo_anchors.py) connect 15 prewritten questions to 54 tentative claims. The [compiler](tools/build_staging_grow_samples.py) uses the worker’s [expected information gain rule](semantic/src/written_ontology/anchor_selection.py). The [on-device selector](WrittenStaging/StagingPhotoAnchors.swift) requires at least two distinct unresolved targets with at least two matching photos each. Context must occur in the same image. It reranks after each answer and offers zero to three cards. Raw labels never become questions. [Grow](WrittenStaging/StagingGrowWalkthrough.swift) shows tentative effects under **What your photo answers changed**. Only direct confirmations become Memories. Scan answers last for one run. [Full review](WrittenStaging/StagingGrowRun.swift) still uses fixed Data 1 or fictional replies and exact matches, without live Luna or Sol reassessment. A lone saved description no longer generates a generic question.

[Swift checks](tools/test_staging_device_checks.swift) and [Python checks](tools/test_staging_grow_samples.py) passed, including the same adaptive example, noise, overlapping labels, corrections and timing. The Apple Development signature and [staging bundle](tools/check_staging_bundle.py) passed verification. The new questions’ usefulness on real photos and live model quality are unverified.

**Student Photos · opt-in only.** The [timed review](Written/Views/CampusPhotoSheet.swift) shuffles accessible images and processes as many as possible in 30 seconds. Only validated label counts are sent for preliminary questions. Manual selection and the separately authorized upload for full review remain available. See [source and consent details](docs/CAMPUS-SOURCES.md).

**Pilot question.** Watch whether students voluntarily choose another app after their first connection. Suggested measure for the first 25 eligible students is starting a second distinct app within ten minutes, without prompting or a reward. Count completed imports separately. No telemetry was added.

**Optional ambiguity cards · disabled by default.** The [student flow](Written/Views/CampusAnchorControl.swift) offers up to three questions per eligible saved connection with separate consent. After Personality the [worker](aws/campus/profile/anchor_review.py) uses all authorized evidence and answers for up to eight global questions. Luna extracts literal claims. Sol handles both inference passes. [Selection](semantic/src/written_ontology/anchor_selection.py) ranks how much either answer could clarify other tentative claims. A False is a private correction to the exact statement. Users can retract it in [Memories → Corrections](Written/Views/CampusCorrections.swift) in student build 94. Skips carry no truth value.

[Offline database](aws/campus/profile/test_anchor_sql.py) and [worker tests](aws/campus/profile/test_anchor_review.py) passed with synthetic replies, including three successive imports with a False and a retraction. See [activation boundaries and remaining checks](aws/campus/profile/ANCHORS.md). [Backend](https://github.com/Shinghei98/Written/actions/runs/52210824562) and [iOS](https://github.com/Shinghei98/Written/actions/runs/52210824488) passed for `af955489`, including the opt-in student archive.

**The campus pilot is disabled.** The dispatcher points to profile worker revision 5. Its ECR Basic OS scan returned zero findings. The [previous profile image](aws/campus/pool-release-verified.json) is retained for rollback. Sticker workers are unchanged. Both schedules are disabled and both clusters have zero running or pending tasks.

**Ambiguity cards · installed and closed.** Migration `20261228055918` installed the [database overlay](aws/campus/profile/anchors.sql) once. All 15 existing safeguards and six card checks passed. The eight RPCs require the authenticated role. App, photo and global requests without a user identity returned denied. Private tables were empty. Card access defaults to off with zero jobs. No enrollment or spending was enabled. Do not reapply the overlay.

**Digital-only cohort.** The [order restriction](aws/campus/profile/digital_notebook.sql) and [checkout](supabase/functions/sticker-checkout/index.ts) version 13 remain installed. After 0550 and the closed overlay, migration `20261227152417` installed admission, spending and event controls together. All 15 [pool readiness checks](aws/campus/profile/pool_readiness.py) passed. No routes, jobs, event, dispatch window, budget or active art grants. Do not reinstall these migrations.

**2a · Legacy Mac reload verified.** The [reviewed 0547 backport](aws/campus/profile/prepare_mac_routes.py) restarted idle at 21:03 Taipei time with no eligible accounts or watchers. [Selection and publication](aws/campus/profile/test_mac_supervisor.py) passed on the installed files. The [concurrency test](aws/campus/profile/rehearse_mac_race.py) blocked a stale writer in both transaction orderings on PostgreSQL 18.

The [hosted handoff](aws/campus/joint/routed-verified.json) passed in written-replay. A signed-in Fargate client exercised the campus admission RPC through a pinned synthetic wrapper. EventBridge and Lambda launched the profile, city and pet workers from zero. One profile receipt and both PNGs survived retry and owner isolation checks. Model and art replies were simulated. A short-lived reader replaced the production Edge broker. No Mac worker participated. Temporary accounts, access, files and stacks were removed. Six temporary secrets are scheduled for deletion with seven-day recovery.

[Build 90](semantic/docs/INTERNAL_RECALL_TESTFLIGHT.md) correctly denied an unenrolled account. [Grow](Written/Views/CampusProfileControl.swift) now suppresses Stop on initial denial, retains real withdrawal and backs off polling. Both campus clients exclude orders. The [student candidate](docs/CAMPUS-SOURCES.md) allows text-first Personality, rechecks invitations before connecting and uploading, skips Health and old activity retries, and omits standalone location collection and automatic card publication. Old cards, home city edits and selected-photo places are separate. Confirm actual source permissions, visibility, retention and server enforcement before inviting students.

[The student photo picker](Written/Views/CampusPhotoSheet.swift) requires an explicit selection and upload action. The manual picker accepts up to 25 stills. The random local review has no photo-count cutoff. The saved selection is scoped to the owner and upload generation. Earlier full-library uploads cannot authorize this path. Test on a real device with iCloud and interrupted transfers. Finish permissions, provider retention, website and store disclosures before release.

**8c–8d · [Student build 92](tools/student_archive.py) uploaded for internal testing only.** App source `03fb17b` includes individual connection notices, photo review, aligned notebook pages and the tilted card in both Story exports. Xcode validated the archive, signed the app and notification extension with Apple Distribution and confirmed upload. An iPhone opened 92 and denied unenrolled analysis. Check invited access, iCloud interruptions, account controls and both Story drafts. Review [the unpublished disclosure drafts](docs/CAMPUS-DISCLOSURE-DRAFT.md). External distribution requires another build.

**7b–7d · [Spending](aws/campus/budget/README.md) and [recovery](aws/campus/recovery/README.md).** Installed with no authorized spend. Confirm rate ceilings and actual provider reconciliation before funding. An isolated hosted exercise used real spending functions with synthetic profile tables. All seven ledger entries survived recovery, including a post-snapshot settlement. Two uncertain attempts stayed held. Five of seven private files were restored byte-for-byte, omitting deletion and withdrawal. Temporary schemas, bucket and files were removed. Full project recovery and provider billing remain unverified. Assign an operator and confirm the inbox response path.

**7e · [Event pool](aws/campus/profile/PROFILE-DEPLOY.md#scheduled-event-pool) deployed, disabled.** No event ID is bound. The default is one job per task. The AWS build ran two simulated jobs in distinct child processes offline. The [drain correction](aws/campus/profile/warm_dispatch.sql) holds queued or expired pre-send jobs when pickup closes and preserves active leases. Check the installed function against the reviewed source before any event. [Local regression](aws/campus/joint/test_warm_dispatch.py) passed. Rehearse actual startup, failure and shutdown on isolated Fargate before enrollment. Prewarm about 15 minutes before invitations, verify healthy capacity, allow a 15-minute drain and confirm zero tasks afterward.

**7e · [Admission](aws/campus/profile/admission.sql).** Earlier [single-session overload](aws/campus/recovery/hosted-verified.json) admitted 1,000 owners over nine waves. The new [four-session rehearsal](aws/campus/pool-release-verified.json) measured 100 admissions with 2,500 synthetic photo records and 100 status checks. SQL p95 was 31.29 ms and 19.20 ms respectively. One admission took 1,151.10 ms. One of four contenders secured the last booking. All retries, isolation checks and 101 withdrawals passed. No provider calls. The fixture and eight schedules were removed. These are database timings only. Keep the prior native results of 307 and 176 ms with spending and a comparison wave of 809 ms without it.

The [worker review](aws/campus/WORKER-IMAGES.md) defines the scope of image checks. The Linux OCR fixture passed. Mac Vision read four synthetic samples. Compare representative identical inputs before launch.

Three existing AWS secrets were paired to disabled database roles using PostgreSQL SCRAM verifiers. The versions remained unchanged. All four worker roles retain NOLOGIN and all nine checks passed after pairing. A live login remains untested. The dedicated OpenAI pilot project has distinct, restricted city and pet keys in AWS Secrets Manager. The temporary verifier matched all four requested model IDs against the provider’s metadata. The verifier and role were deleted. No images were generated with these keys. Both limits are still sized for testing. Revisit limits and expiry against the [cohort forecast](docs/CAMPUS-AWS.md#four-week-cohort) before launch. Provider limits do not authorize pilot spending. Staging keys and worker grants are unchanged.

[Monitoring](aws/campus/monitoring.py) is active independently of processing. Eight alarms send to a private inbox and two track its backlog and age without sending back into the same queue. Two event rules match failed worker exits only. A test alarm arrived and was removed. All ten returned OK. The [monthly AWS budget](aws/campus/profile/pilot_alerts.json) alerts the same inbox above USD 25 of actual account spend. This does not stop charges. Check [application queue health](aws/campus/profile/operations.sql) separately. Assign an inbox operator before activation.

Written uses interests and experiences from connected apps to help people discover
what they have in common. The iOS app includes Explore, chat and profiles. The
current WashU pilot starts with a private experience people can try on their own.
They review what Written learned, reveal a character and get a sticker notebook.

## Build and release

The [Xcode project](Written.xcodeproj/project.pbxproj) defaults to **1.0.2 (89)**. The internal archive script uses 91. The student archive uses 94. Reserve a higher build number for the next upload.
The photo and disconnect release follows build 86 (`0ee76d6`). The
[internal pilot](semantic/docs/INTERNAL_RECALL_TESTFLIGHT.md) uses
`WRITTEN_INTERNAL_RECALL`. Keep that flag off for public builds.

Build 85 includes [migrations](supabase/migrations) through **0535**.
The latest four add Memory term identity, Favourite responses, sticker checkout
and story progress. [Migration 0536](supabase/migrations/0536_favourite_claim_feedback.sql)
is deployed to the pilot. The worker loaded the Favourite update with an empty queue.
Build 86 introduced the Favourite label in Memories.

[Migration 0540](supabase/migrations/0540_disconnect_feedback_cleanup.sql) is live on the pilot. Build 86’s **Disconnect all** can remove connections with prior swipe feedback. The database trigger maintains the feedback record with its own permissions. Migrations 0537–0539 remain local.

[0541](supabase/migrations/0541_atomic_disconnect.sql), [0542](supabase/migrations/0542_retire_import_storage.sql) and [0543](supabase/migrations/0543_import_cleanup_runner.sql) are live on the pilot. Disconnect all clears imported records and feedback, switches to a new folder and queues the previous folder for [server cleanup](supabase/DEPLOY.md#server-side-import-cleanup-05420543) in one transaction. The cleanup function, scheduler and account deletion function are deployed. The [updated iOS client](Written/Services/ImportStorage.swift) is in build 87. Build 86 still performs the old disconnect sequence.

[Photo snapshots](supabase/DEPLOY.md#personality-photo-snapshots-0544) remain live.
Apple accepted internal TestFlight build 87 from `f1c5ce8` for processing.

Organizer and the distribution log confirmed the **1.0.2 (94)** upload with `testFlightInternalTestingOnly` enabled on December 28. [TestFlight](https://appstoreconnect.apple.com/apps/6795311162/testflight/ios) showed Testing. Public and legacy release defaults are unchanged.

Organizer confirmed **1.0.2 (93)** uploaded successfully on December 28 with no warnings or errors. The distribution log shows standard App Store Connect upload with the internal-only option off. No external testing or store submission was made in this session. The existing internal group automatically receives eligible builds. The last device-confirmed build is 92.

Xcode 27.1 archived **1.0.2 (90)** on the Mac as `Written-90-Internal-Campus-234334.xcarchive`. The app and its sole embedded extension, NotificationService, passed strict Apple Development signature, profile, entitlement, version and debug symbol checks. The binary contains campus admission, status, withdrawal and Grow support. The legacy personality route and photo timing harness are absent. The build used existing credentials and Stripe 27.2.0. Organizer reported **Validation succeeded** on December 27. The validation pipeline used Apple Distribution for both binaries, production APNs and the Apple Pay merchant entitlement.

## Grow completion alerts

The [Grow subtitle](Written/Views/GrowProgressSubtitle.swift) starts with each
connection or Personality phase’s own text, then alternates every four seconds
with “You can switch apps and come back later.” Each line fades out for 0.4
seconds before the next fades in for 0.4 seconds. Reduce Motion skips the
fade. Across ten stages and four widths (320, 375, 390 and 430 points), 360
local SwiftUI samples showed no text overlap or change in height.
The [cycle and stale-result tests](WrittenUITests/PersonalityTests.swift)
passed on iPhone 17 Simulator before the fade adjustment. Xcode installed
the revised signed Debug build of Written Staging on an iPhone on December 27.
The [offline preview](aws/campus/joint/PHONE.md#check-the-device-without-a-run-code)
uses the main app’s header and progress bar. The device log confirmed two
cycles from “Percolating” to the reminder and back. Signature and bundle
checks passed. The launch argument was removed after testing. No pilot
access, worker or TestFlight upload was used.

The [existing notification prompt](Written/Views/NotificationPrimer.swift)
offers Grow alerts during setup. The [local alert logic](Written/Services/GrowNotifications.swift)
holds completions during inactivity until the [app delegate](Written/Services/PushDelegate.swift)
confirms backgrounding. During the first second away it schedules one
nonrepeating iOS alert one second after submission. Later completions are
immediate. Returning, cancelling a swipe or signing out cancels outstanding
local requests, including adds that finish late. Foreground completions and
queued, partial, failed or cancelled imports stay silent. Photos finishes
connecting at inventory.

For Personality, the phone registers interest only after backgrounding.
If the same pending import, account, device and route survive a swipe lasting
at most one second, the existing 0550 departure check includes a verified
report completed during that swipe. A longer interruption uses the actual
watch time. Coming back cancels the request, and the app suppresses
foreground Grow alerts. Taps return
to Grow through the usual receipt check. The [push function](supabase/functions/push/index.ts)
version 34 and [0550](supabase/migrations/0550_grow_notifications.sql) are live.
The [pilot check](supabase/DEPLOY.md#grow-completion-alerts-0550) returned HTTP 200
and sent zero alerts for an unknown delivery.

[Swift tests](tools/test_grow_notifications.sh) and notification service typechecks
passed in public, internal and campus configurations. [SQL checks](supabase/tests/0550_grow_notifications_contract.sql)
ran in PGlite with simulated pg_net. The [schema inventory](semantic/tests/test_semantic_contract.py)
includes all four private Grow objects. Six [Edge tests](tools/test_grow_push.mjs)
intercept APNs calls and now run in CI. The deployed handler matches the tested source.
The signed [staging device checks](aws/campus/joint/PHONE.md#check-the-device-without-a-run-code)
launched on the connected iPhone. The first offline Story sample omitted the pet.
The sticker preview requires all three stickers. The tester confirmed Nomad,
Tokyo and the [December 26 fictional corgi](aws/campus/joint/verified.json) on the phone.
The [bundle check](tools/check_staging_bundle.py) verifies the corgi's exact bytes.
This sample never fills a missing pet in a signed-in notebook. A [separate live test](aws/campus/joint/pet-delivery-verified.json)
verified a fresh corgi on the signed-in iPhone. The tester saw all three
sample stickers in the Instagram Stories editor. Two local alert attempts
on the earlier staging build showed no banner. The revised [device checks](WrittenStaging/StagingDeviceChecks.swift)
launched on the iPhone with permission, request and delivery diagnostics.
The [local checks](tools/test_staging_device_checks.sh) passed for the Home
transition, immediate background requests, foreground silence and sample labels.
On the mirrored iPhone, the sample showed JAZZ and both the Apple Intelligence
device path and forced fallback displayed HENNA DESIGN. Foreground completion
requested no alert. With permission, banners and Notification Center enabled,
iOS accepted both earlier background requests. An immediate request at Home
was missing from Notification Center while the two-second work sample arrived.

**Swipe Home delivery passed on the iPhone on December 27.** Xcode 27.1 built,
signed and launched the standalone Debug app. The signature, [bundle isolation](tools/check_staging_bundle.py)
and absence of APNs entitlements were verified. The first screen-scoped
test missed the transition. [Written Staging](WrittenStaging/WrittenStagingApp.swift)
now retains its one-shot check at app scope and observes UIKit lifecycle events.
With no sign-in and simulated work off, the tester saw exactly one “Media connected”
banner. The log showed an armed check, confirmed background entry, one
pending transition request and the matching identifier in Notification Center
while away. The sample used the shared one-second local trigger. The tester
saw no new banner while open. Subsequent Home transitions were idle in the
log, so cancellation of a second armed request is covered by automated tests
only. Build 90 predates the fix. Live Personality push delivery, foreground
silence and cold tap still require the campus client. Both pilot schedules
remained disabled and both clusters had zero running or pending tasks.

## What a tester can do

1. **Grow.** Connect apps and paste an assistant's reply into Personality.
   [Progress](Written/Views/GrowProfileView.swift) follows Gathering, Reading,
   Understanding and Consolidating. The app checks the completion receipt before
   opening the result.
2. **Review.** Builds 93 and 94 use the optional ambiguity questions described above.
   The earlier build 92 needs 30 distinct playable cards. Shorter decks go
   straight to bloom and claim review. True can unlock a follow-up, Favourite
   records strong agreement and “I don’t care” leaves the claim unresolved.
   [Memories](Written/Views/ClaimReviewView.swift) groups related entries and
   retains their evidence.
3. **Reveal.** Moon Garden leads to the [Toon notebook](Written/Views/GardenCardReveal.swift).
   [Gunner and Nomad](Written/Services/GardenIdentity.swift) are illustrations.
   Nomad is the fallback. Drawing one never creates a claim about the user.
   Build 88 refreshes eligible Music and Hobby stickers when the notebook
   reopens. Hometown can be edited under Memories → Biographics. The app
   bundles four stamp designs. Build 88 still requires a prepared pet file.
   The newer internal source adds an opt-in pet watercolor.
4. **Share or order.** [Checkout](Written/Views/GardenStickerCheckout.swift)
   offers WashU pickup or mail. The $3.49 Apple Pay path uses the
   [Stripe sandbox](supabase/functions/sticker-checkout/index.ts). Opening
   Instagram Stories from the sticker page unlocks a [complimentary pack](supabase/migrations/0534_sticker_share_checkout.sql).
   That event cannot establish that someone published a Story.
   The updated campus builds contain neither offer. Checkout v13 denies routed accounts and preserves the existing sandbox path for others. All 16
   [intercepted checkout tests](tools/test_sticker_checkout.mjs) and the
   [complimentary checkout contract](supabase/tests/0534_sticker_share_checkout_contract.sql)
   passed locally. The [PassKit tests](tools/test_sticker_wallet.sh) passed for
   pickup and mail totals, contact requirements and address handling.
   Sandbox authorization in Wallet is unverified.

## Sticker sizing and sharing

The [notebook](Written/Views/GardenCardReveal.swift) and [staging preview](WrittenStaging/StagingGarden.swift) now reserve the same footer height on both pages. Pet status loading and longer messages stay inside that area. Only page 2 requests pet status. The [SwiftUI footer test](tools/test_garden_notebook_alignment.swift) passed 180 measurements. Check the top and bottom of the binding during a page curl, return swipe and pet refresh on the next signed build.

The [layout](Written/Views/GardenStickerLayout.swift) enlarges
the Toon and city frames by 30% in both dimensions on the notebook and
[Instagram Story](Written/Views/GardenStickerExport.swift). At full size,
the Toon frame is 79.0 pt square and the 2:3 city stamp is 56.9 × 85.4 pt.
Music, Hobby and pet sizes, saved positions and source artwork are unchanged.

The MacBook product preview still uses 60% of the original city stamp
width and height. Its 341 pt lid and 240 pt decal template scale together
to preserve the intended print proportions. Actual [printer dimensions and
physical proof](docs/CAMPUS-AWS.md) remain open.

Both Story pages show the [tilted character card](Written/Views/GardenFilm.swift)
above the selected notebook page. The laptop stays in the app. [Device checks](WrittenStaging/StagingDeviceChecks.swift)
can preview either page offline. Across 12 local macOS SwiftUI sample renders
at 1080 × 1920, the card region matched pixel for pixel between pages for
Nomad and Gunner at three notebook sizes. The [offline suite](tools/test_garden_student.sh)
passed for Instagram handoff, the lid, 112 paper layouts, saved positions and dragging.
The updated composition still needs an iPhone draft check. No Instagram post was made.

## Hobby sticker

Build 88. The [selector](Written/Services/GardenHobbySticker.swift)
uses Sol's reviewed interests, personal declarations and corrections. It gives
priority to favourites and active participation. Trying something once, a
purchase or a broadcast alone does not qualify. Hidden, rejected and neutral
interests stay out. The phone can select one or two English words (up to 22
letters) from an eligible phrase. Apple Intelligence receives only short labels.
The [offline fallback](Written/Services/HobbyVocabulary.swift) uses English
word embeddings and grammar. Neither path needs a catalogue of hobbies.

## Music sticker

Build 88. The [selector](Written/Services/GardenMusicSticker.swift)
uses [distinct recordings](Written/Services/MusicHighlights.swift). It accepts
unfamiliar genre labels, resolves slash tags using the library's independent
tags and prioritizes a co-tagged subgenre. Each recording splits one vote
across its remaining styles. The [headphone lettering](Written/Views/GardenCardReveal.swift)
uses actual word breaks. Policy v1 still excludes Pop and Soundtrack and keeps
specific subgenres eligible.

Explicit favorites retain priority. Otherwise the leader needs two artists
and at least the larger of five votes and √(2 × library size), including
untagged or excluded recordings in the size. Its lead must reach both 20% of
the runner-up and √(leader + runner-up). These are provisional product rules.

[Existing notebooks](Written/Services/GardenNotebook.swift) refresh outdated
Hobby and Music slots together on reopening and recheck after a new analysis
revision. An unavailable review can retry later. The Toon, unrelated slots
and layout survive migration. No Sol, database or swipe history change.

## Hometown in Memories

Hometown uses pilot migrations 0545–0547. The combined migrations passed
isolated database tests. A fresh connection verified grants, validation
and an empty analysis queue. Existing report, card and answer checksums
were unchanged. No Sol run was requested. The launch agent now runs
`worker-0547-8021917` over the existing 0544 worker baseline. Its preflight
and 102 offline tests passed.

Build 88. [Biographics](Written/Views/DashboardView.swift) has an
editable Hometown below the dating location. [0547](supabase/migrations/0547_memory_hometown.sql)
fills a never-set field from the first current city and country agreement.
The row labels it “Suggested”. A later analysis cannot overwrite it. The
[editor](Written/Views/HometownSheet.swift) works before a first import.
[Sync](Written/Services/MemoryHometown.swift) waits for an owner-specific
receipt and refreshes on a return to Memories, reconnection or analysis change.

A confirmed edit controls the Origin stamp on the next notebook open.
Clearing removes the stamp and keeps the field blank until edited again.
Disconnect removes a suggestion and retains explicit choices. The field
stays private and leaves the dating pin, matches and swipe history unchanged.

[Transport tests](tools/test_memory_hometown.swift), [notebook tests](tools/test_garden_notebook.swift)
and the [database contract](supabase/tests/0547_memory_hometown_contract.sql)
passed locally. After the 88 archive, the row starts loading independently of
library hydration, blocks stale edits during refresh, offers retry on failure
and stacks longer city names. Two simulated Swift clients against isolated
PostgreSQL verified edits, clears, re-entry and owner isolation. Both iOS
configurations typechecked. A fresh build and real-device check remain.

## Campus capacity

**Written Staging for iPhone** uses a [dedicated Debug app](WrittenStaging.xcodeproj/project.pbxproj)
and [written-replay client](WrittenStaging/StagingClient.swift) installed beside
Written. The [live sticker test](aws/campus/joint/phone-live-verified.json)
on 26 December used live Supabase, automatic AWS dispatch and live OpenAI
artwork and review. Profile replies stayed simulated. A simulator submitted
the pinned sample and published one reviewed chess claim in 72.47 seconds.
The physical iPhone resumed it. The tester confirmed the St. Louis stamp.
The simulator showed the reviewed Gateway Arch print on the page and cover.
Both earlier phone corgis reached review and neither was published. The first failure
lacked diagnostic detail. The phone-only retry passed four criteria and
failed just the cutout check. The precise defect is unknown. Both runs were
retired, including seven stacks and temporary database access. Seven secrets
are scheduled for deletion on 2 January.

The retry had no city worker. Two blocked Hometown saves returned 403 during
a valid session. Staging now reads the run's city permission before showing
Save and refreshes after a denial that could hide the notebook. Update the
[admission RPC](aws/campus/joint/phone.py) and app together. The [notebook](Written/Views/GardenCardReveal.swift)
also has a direct entry button and refreshes changed city prints. On the iOS
27 simulator, a failed pet left Nomad visible, with or without a stamp.
Previously approved synthetic art showed all three on paper and the cover
after a page turn. A completely blank page was never reproduced.

The [reviewer](tools/pet_artist.py) now sees the white border against gray
at both sizes. The delivered PNG remains transparent. The [staging worker](aws/campus/joint/artwork.py)
can report a bounded cutout reason. All five criteria still apply. The
[follow-up checks](aws/campus/joint/sticker-readiness.json) passed 122 Python
tests, archive broker and [Swift integration](tools/test_staging_phone.sh)
checks, plus device compilation. The new finisher clips faint exterior pixels,
fills enclosed paper and refuses detached pieces. On December 27 one
[fresh fictional corgi](aws/campus/joint/pet-rehearsal-verified.json) passed
all five live checks in 52.3 seconds. Fargate verified and discarded the
transparent 512 × 512 PNG. The temporary stack was removed.

The [December 27 iPhone delivery test](aws/campus/joint/pet-delivery-verified.json)
used the signed-in staging notebook and a fictional corgi description.
One manually started Fargate job generated and reviewed a new corgi in
52.7 seconds. All five checks passed. The temporary read counter initially
blocked the response because its update lacked a WHERE clause. After the
[counter fix](aws/campus/joint/PHONE.md), a refresh returned HTTP 200 with
the original approved 260,889-byte PNG. The tester saw it on both paper
and laptop cover. The profile used simulated replies. The two temporary
stacks, uploads, artwork and test access were removed. Two temporary
secrets are scheduled for deletion on January 3. Automatic refresh,
photo-based delivery and the production path remain unverified.
The AWS pilot stayed disabled.

A [separate photo test](aws/campus/joint/photo-rehearsal-verified.json)
ran the real artist with a generated corgi photo. It passed all five
checks, and a private download matched the 512 × 512 PNG digest.
The temporary stack, source, marker and artwork were removed from AWS.
Retailer import and signed-in photo delivery remain separate tests.

The [earlier shared UI run](aws/campus/joint/phone-ui-verified.json) tested
the rose, film, bundled Nomad, Memories and editing with simulated responses
and drawings. The [first phone submission](aws/campus/joint/phone-verified.json)
took 29.46 seconds. Follow the [phone procedure](aws/campus/joint/PHONE.md)
for future tests. Personal imports, release RPCs, swipes, sharing, checkout
and live Bedrock remain separate.

[Unified staging](aws/campus/joint/README.md) passed in us-east-1 on 26 December.
[One signed-in synthetic import](aws/campus/joint/verified.json) in written-replay
produced one actual profile receipt and both approved stickers. No Mac worker
or preloaded report was used. Fargate ran the client and all three workers.
Supabase Auth, private Storage, scheduling, processing and publication were
live. Luna and Sol replies were simulated. The profile committed in 41.9 seconds.
The owner saved St. Louis and opted into a synthetic Chewy red corgi by
description. The two live OpenAI image calls passed review on the first
attempt. Both PNGs were available within 214 seconds of submission in this
single run. The owner read the same receipt and bytes twice. A second account
was denied. Pet removal, hometown clearing and upload deletion passed.
Test sessions, logins and public test grants are closed. The joint deployment
used isolated, single-use RPCs through 0549. The pilot and phone were unchanged.

The [regional Mantle checks](aws/campus/inference/access.json) returned 401 for
Luna and Sol 6.2, with zero applied quotas. AWS Support received two cases
on 25 December. The requested 50,000 input tokens per minute is below the observed
median full Sol call of 243,074 input tokens. The two restricted staging sticker keys
expire 24 January 2027. The [calculator](docs/campus-capacity.html) models costs.

The [US Runtime test](aws/campus/inference/us-access.json) used Fargate and
synthetic data. Sol 6.1's Marketplace agreement is active. Applied US quotas
are 2 million tokens/minute for Sol 6.1 and 4 million for Luna. After updating
the task role, both returned HTTP 403 indicating an account access problem.
No model output was received. The temporary stack was deleted and zero
tasks or services remained. On 26 December both [Support follow-ups](aws/campus/README.md#live-checks)
were confirmed in the case timelines with all three 403 request IDs. On December 28 both cases received replies asking Support to link the December 26 Sales inquiry and clarify account eligibility for Bedrock Runtime. Both case timelines showed Customer action completed. Access is still pending. Await account access guidance before another attempt.
The legacy Mac route uses Sol 6.2. Campus analysis remains disabled.

The [AWS profile worker](aws/campus/profile/README.md) and automatic dispatcher
are deployed in isolated staging. The [rehearsal](aws/campus/profile/dispatch-verified.json)
used two synthetic Supabase logins on Fargate, private uploads and the
written-replay profile schema. The first attempt held before either model
step. After correcting the SDK quota check, the requeued job started from
zero and published one claim and one question in 27.4 seconds from the
successful signal. The owner read the same result twice. A second account
could not access it. Repeat submission left one receipt. Linux OCR and
live quota reads passed. Luna and Sol 6.1 replies were simulated. No Mac
worker participated. The schedule and test login are disabled.

The [earlier checks](aws/campus/profile/verification.json) include a 500-photo
simulation. Before pilot cutover, confirm live access, verify worker login and permissions,
measure concurrent load, reconcile
ambiguous provider outcomes and verify a signed iPhone reaches Memories and the notebook
with no Mac worker. The [campus plan](docs/CAMPUS-AWS.md) still needs a hosted load test with real model throughput. Pilot sticker dispatch requires a separate activation.
The [legacy API Gateway path](Written/Services/SemanticIngestionService.swift)
is disabled in source only. Installed builds may still send eligible records and
Supabase tokens. Transport tests passed. Simulator SDK typechecking passed. Test a signed build before rollout.

## Pet watercolors and artwork workers

The pilot now has [0548](supabase/migrations/0548_sticker_art.sql) and the
[archive broker](supabase/functions/pet-archive/index.ts). The ledger, grants,
row security, triggers and empty queue were verified. A fictional ticket
returned HTTP 403. The new internal client remains local. The AWS workers
have run only on synthetic requests. The [notebook](Written/Views/GardenPetControl.swift)
requests permission for one eligible Chewy or PetSmart profile and supports
cancellation and removal. The [selector](tools/pet_reference.py) verifies
a linked portrait or falls back to a specific description when no photo
is available. Purchases alone never qualify. The [artist](tools/pet_artist.py)
screens, paints and reviews a 512 × 512 PNG. It stays out of the notebook cache.
Version 2 abstract watercolor is approved for both input modes. Each new pet
gets its own visual facts and optional photo. [Review](tools/test_pet_artist.py)
checks abstraction separately from likeness and watercolor. Failed downloads
and photos assigned to multiple pets require a corrected capture. Petco lacks
the verified profile binding. The internal client retries status reads and
follows a pending painting while visible without repeating the owner's choice.

[AWS dispatch](aws/campus/dispatch/README.md) uses a one-minute schedule and
[0549](supabase/migrations/0549_sticker_dispatch.sql) to check demand and
renew short-lived pet availability. The [earlier run](aws/campus/hosted/stickers-recheck.json)
verified paid St. Louis art and a description-only corgi. The [photo rehearsal](aws/campus/dispatch/verified.json)
used real hosted Auth and Storage with a synthetic Chewy profile and
a public cat photo. The test client ran on AWS. Both workers started
automatically from zero. The bundled Hong Kong stamp arrived in 93 seconds
and was reused on the next request. Both runs verified private archive
readback. Both live paintings passed likeness and failed only abstraction.
The second prompt avoids suggesting ear damage when the source is cropped.
Neither cat painting reached the notebook. The revised notebook-size rubric
passed the live unified description test. Photo delivery still needs verification. Its saved-image
control run was blocked by automatic approval review over potential image
costs. A separate hosted transaction with a synthetic PNG verified delivery,
wrong-owner denial, duplicate rejection and removal, then rolled back.

The earlier photo rehearsal used a seeded report, namespaced RPCs, a restricted signed-in
broker and a pinned Fargate image with verified source overlays. All tasks
stopped and temporary stacks, logins and test accounts were retired.
The earlier rehearsal left the pilot, phone install and Mac inference unchanged.

The [pilot sticker gate](aws/campus/dispatch/pilot_art.sql) now limits new leases to eligible campus receipts. The previous Mac Origin consumer logged that it was disabled. Both AWS artwork task definitions and their schedule are deployed with execution grants removed. Dedicated pilot keys are stored separately in Secrets Manager. Keep the staging credentials separate and worker access disabled. Before activation, run the [no-lease checks](aws/stickers/README.md) against the correct roles and verify the phone in isolation.

The iOS archive now validates and bounds portrait downloads, commits
manifests in capture order, checks ownership and recovers interrupted
sticker requests by reading status. The [Swift archive test](tools/test_pet_capture.swift)
passed both Chewy and PetSmart captures through the Python selector, including
a two-page photo and a missing-page rejection. Both app configurations
typechecked. Eight Swift suites and 185 Python tests passed. Build 90 is available for hardware tests.

## Origin stamp

Build 88. The [Personality prompt](Written/Services/ChatGPTImport.swift)
requests a hometown tagged “stated” or “educated guess” when there is enough
evidence. The general investigation skips that field. The worker can make
one separate [Sol request](tools/origin_evidence.py) from eligible calendar,
location and photo clues. It receives no assistant text or candidate answer.
[Agreement](tools/origin_match.py) requires a supported city and matching
country or territory code. Missing evidence, ambiguity or a 45-second timeout
leaves the inferred slot empty. Earlier replies lack the required field.

The [private review](supabase/migrations/0545_origin_stamp.sql) returns the city
with its [country code and finished print](supabase/migrations/0546_origin_art.sql).
It creates no claim or swipe. A Biographics edit takes priority over older
answers. Earlier corrections and vetoes still govern suggestions. The
[notebook](Written/Services/GardenNotebook.swift) rechecks the current choice
on reopening and hides the stamp if the review is unavailable. While a print is pending the sticker page shows
a lettered skyline. It rechecks on activation and backs off to once per minute\nwhile visible until cancellation, replacement or completion.

The [art worker](tools/origin_art_worker.py) reuses one print per city, country
and style version. [Bundled prints](Written/Resources/origin-art.json) work
offline for a resolved place. The pilot holds a dedicated city key in AWS.
While dispatch is disabled, missing cities use the lettered skyline.
Once enabled, a new city can trigger a web search
for a local landmark and a new illustration using the Hong Kong print as the
style reference. A separate visual review checks the landmark, type and style.
The [Mac finisher](tools/finish_origin_art.swift) checks the palette and lettering
and applies the perforated edge. The new [portable finisher](tools/finish_origin_art.py)
reproduced all four bundled stamps pixel for pixel from their interiors. The
updated worker checks current demand before each paid call and keeps user
IDs, messages and source evidence out of art requests.

[Blind input](tools/test_origin_evidence.py), [agreement](tools/test_origin_match.py)
and notebook tests passed. The [agreement](supabase/tests/0545_origin_stamp_contract.sql)
and [artwork](supabase/tests/0546_origin_art_contract.sql) contracts passed in
isolated PostgreSQL with simulated Supabase services. Both iOS builds typechecked.
The Changzhou proof passed a byte-for-byte round trip. Its lettering was reviewed
visually because Vision was unavailable. Provider calls were simulated in the
worker replay. The St. Louis proof passed both finishers with visual label review. Live worker generation, agreement and accuracy remain unmeasured.

## How the pilot builds a profile

The [photo cutoff](supabase/migrations/0544_personality_photo_cutoff.sql) is live. Build 86 samples up to 500 photos and waits for them. The updated [phone](Written/Services/InternalImport.swift) freezes confirmed uploads when Personality, connection summaries and non-photo imports are ready. It rechecks access, visibility and asset revision. The server pins matching files to the import, including an empty set. Only a new Personality import can use later arrivals.

The [photo uploader](Written/Services/LibraryPhotoUploader.swift) sends visible stills newest first, preserving confirmed files and giving edits separate storage keys. [Background transfers](Written/Services/BackgroundWork.swift) refill in windows of 64 with up to 128 pending. A pass that began offscreen requests continued runtime when the app becomes active. Reopening resumes unfinished work after a force-quit. [Photo manifests](Written/Services/PhotoManifest.swift) use pages of 500 for large inventories and snapshots. Only the completed snapshot requests analysis.

After the handoff, a [Mac worker](tools/personality_worker.py) reads authorized
records from Supabase. Luna describes images. One GPT-6.2 Sol request considers
the combined observations and proposes ordered claims with citations
(`global-investigation-v4`). Written checks citations, applies previous answers
and saves the deck, evidence, Memories and receipt together under
[`written-cards-15`](semantic/src/written_ontology/v1/cards.py).

The experimental [global prompt](tools/direct_claims.py) now
[groups structured music](semantic/src/written_ontology/observation_rows.py)
by existing event and matching title, artist and album. It shares identical
fields and repeated names while keeping every action independently citable.
Grounding, the saved ledger and free text stay unchanged. [Offline checks](tools/test_music_inputs.py)
recovered every observation and index entry. Estimated input fell 58.6% for
music and 19.7% overall using `o200k_base`. A private blind replay with the
0547 worker and compression hit the 420-second limit. An identical retry with
a longer test timeout finished in 464 seconds. It grouped soundtrack evidence
under genres and cited no music on individual work claims. Older trials used
different instructions or output formats. Keep compression experimental until
a matched comparison isolates its effect. No deployment or live account changes.

The [ontology handbook](docs/WRITTEN-ONTOLOGY.md) distinguishes what happened
(evidence), how a person relates to a subject (claim) and the subject itself
(term). A swipe answers a particular claim. Pilot participation alone grants
neither training permission nor permission to publish a profile.

A Favourite is one Yes with strong agreement on that exact claim. Memories shows
it on the answered question and any directly matched claim. The learning export
preserves the flag on the eligible swipe. A future investigation can read the
owner's current confirmations separately from numbered source observations.
Blind replays omit this context.

## Chat → match → profile

After build 86 (`9274f35`), [Migration 0537](supabase/migrations/0537_match_profile_latency.sql)
reuses Explore’s cache. A miss returns a card immediately with null terms.
A separate RPC checks the current match and card before computing missing
terms. [iOS](Written/Views/MatchProfileView.swift) starts the photo grid before
the biography and captions finish. No viewer lookup for an empty term list.
The migration has only run locally. Production timings and device UI remain unverified.

[Highlights](Written/Services/MatchHighlights.swift) rank up to three concepts or
genres by share of the match’s authorized term weight. Viewer overlap only
affects captions. [Private replay](tools/preview_match_highlights.py) instead
uses supported interest events, reviewed labels and optional source weighting.
Display exclusions leave the full denominator intact. Pass the replay's
`highlights` JSON array as `WRITTEN_MATCH_HIGHLIGHTS` with `-chat profile` for
a Debug preview. Keep study data outside Git.

## Reviewed terms

Local revision 1 excludes **Pop** and **Soundtrack** as standalone music genres.
The owner reviews feedback manually. A neutral swipe cannot add an entry.
Use `$written-term-blacklist` to maintain the [registry](semantic/src/written_ontology/term_policy.json).
The [compiler](tools/compile_term_policy.py) checks Swift and SQL against it.
Sol receives the rules. Local selection and Memories enforce them independently.
[0538](supabase/migrations/0538_reviewed_terms_v1.sql) and
[0539](supabase/migrations/0539_apply_reviewed_terms.sql) filter profile reads,
including cache hits, and new icebreakers. iOS also checks cached labels,
captions and music stickers. Evidence, share totals and distinct subgenres remain.
The worker, database and app changes have not been released.

## Introduction design under discussion

First-person introductions must work without user calibration. Use the existing
Personality step only. Skip requests for samples, rewrites or style choices.
The local [prompt](Written/Services/ChatGPTImport.swift) still asks for three sections.
A separate [private pilot](semantic/docs/INTERNAL_RECALL_TESTFLIGHT.md#private-excerpt-pilot)
adds original excerpts and generated headings. Local [preparation](tools/prepare_internal_recall.py)
excludes both voice and excerpts from evidence, even if section 3 is missing.
Deploy the updated worker before distributing the pilot. Local preparation
produced the same evidence with and without sections 3 and 4. In one assisted
run, three of four human picks had already surfaced in earlier searches.
Only one of ten new candidates made the shortlist. This was not a blind test.
Measure how many strong moments a fresh prompt finds per account, separating
original drafts from spontaneous chats. Track the value of wording, timing and
the underlying story separately. A shortlist choice grants no display rights.

A private trial showed that a writer may choose a line for humor or memorability.
A wording choice alone cannot establish an interest, habit or everyday voice.
Keep facts grounded in the original evidence. Test voice resemblance and
memorability separately. Plain first person remains the proposed fallback for
missing guides. The [paired test](semantic/docs/INTERNAL_RECALL_TESTFLIGHT.md#first-person-writing-test)
is research only and still needs both guides and independent reader feedback.
No introductions were published.

[Explore](Written/Services/DiscoveryFeed.swift) currently shuffles up to six
[composed lines](Written/Services/BioComposer.swift) and draws two at a time.
The latest proposal combines one interest collection, one owner-written dating
intention, one match-specific paragraph and up to three original excerpts.
Evaluate the [existing pair matcher](semantic/src/written_ontology/surfaces.py)
before changing the feed. No new interaction tracking is enabled.

The first interest collection has a [music mockup](Written/Views/MusicPromptGallery.swift).
Launch a Debug build with `-music-prompts 1` for four [text-only cards](Written/Views/MusicPromptCard.swift)
using public examples. The [sampler](Written/Services/MusicPrompt.swift) shuffles
headings and sizes from one to four distinct credits, with two paragraphs and
two lists. Each list shows credits, titles or pairs consistently. Track credits
stay paired with their titles. The private offline preview stays outside the app
and Git. Explore and released builds are unchanged.

## Verification

On the build 87 release tree, 149 worker tests, five server cleanup tests and Swift checks for the upload queue, snapshots and pending Health records passed. The signed app and notification extension both report 1.0.2 (87).

[Music checks](tools/test_garden_identity.swift) passed for unfamiliar tags,
synonyms, dual tags, exclusions and ties. A synthetic library awarded 350 vs
200 out of 1,000 and withheld 510 vs 490. The [offline suite](tools/test_term_policy.sh)
passed, including 77 Python tests, Swift notebook migration and local PostgreSQL.
The pilot executable linked for the simulator and the public build typechecked.
SwiftUI previews covered long names. Very long single words can be hard to read
at notebook size. Qualification rates in real libraries are unmeasured.

[Hobby checks](tools/test_garden_hobby.swift), [notebook checks](tools/test_garden_notebook.swift),
Swift claim and garden regressions and the term policy check passed. A read-only
replay with simulated answers selected a two-word activity after confirmation
and left the slot empty with no answers. SwiftUI share renders and notebook
geometry checks covered 22 letters. Both iOS configurations passed typechecking.
The pilot executable compiled and linked for the iOS simulator. Apple Intelligence
was disabled locally. The generative path used test replies.

The [Sol decoder](tools/sol_wire.py) treats a missing, empty or whitespace-only
original name identically. The [prompt](tools/direct_claims.py) requests omission.
`written-sol-terms-2` separates new requests from cached rejections. Offline
replay recovered dropped claims and preserved two unaffected reports exactly
at validation. Existing reports and swipes were left intact. All 267 local tests
and 66 checks against the installed worker passed. The [regression tests](tools/test_sol_wire.py)
are wired into the local [CI workflow](.github/workflows/semantic.yml).

The [music prompt checks](tools/test_music_prompts.swift) covered all 64
heading, format and count combinations in 1,000 shuffles plus small or empty
libraries. The Debug executable compiled and linked for the iOS simulator.
SwiftUI renders included 280-point cards with long and multilingual titles.
Check the gallery at larger text sizes on a phone before integrating with Explore.

[Swift profile checks](tools/test_match_profile.sh) and the [local PostgreSQL tests](tools/test_match_profile_cache.mjs)
passed. Simulated requests with 200 ms card and 300 ms viewer delays delivered
the grid paths in 212 ms versus 517 ms previously. These timings exclude image
downloads. The simulator executable compiled and linked directly with the iOS
SDK. Xcode's package build and simulator launch were unavailable here.

The [Favourite contract](tools/test_favourite_claim_flow.py) exercised the deployed
swipe and Memories endpoints with a rolled-back fictional account. It checked
retries, hiding, edits, study labels and the next global request without a model call.
The Swift claim checks and all 193 Python release tests passed, including the two Favourite contract tests.

The [disconnect regression](supabase/tests/0540_disconnect_feedback_cleanup_contract.sql) passed on the deployed database with rolled-back fictional records. It covers authenticated disconnect and retry, retained profile rows, other accounts and private permissions.

The [atomic reset](supabase/tests/0541_atomic_disconnect_contract.sql) and [reconnect](supabase/tests/0542_retire_import_storage_contract.sql) contracts cover rollback, account isolation, late writes and retries. A synthetic pilot test checked both replacement files byte for byte after the client exited and the server removed the retired files. All five [cleanup tests](tools/test_import_cleanup.mjs) and 172 worker tests passed. Both iOS configurations passed simulator typechecking.

The [term checks](tools/test_term_policy.sh) passed locally, including cached
profiles, fallback icebreakers and the frozen replay. The writing guide passed
[Swift import](tools/test_chatgpt_import.swift) and [worker checks](tools/test_export_internal_recall.py).
The prior internal simulator binary compiled and linked. The excerpt guard passed
standalone Swift import checks and 54 worker tests with synthetic data. No live
provider, deployment or phone trial was involved.

The [cutoff contract](supabase/tests/0544_personality_photo_cutoff_contract.sql) passed with 5,001 staged photos and a legacy result upgrade. All 253 offline worker tests passed, including 5,000 photos and a combined manifest over 5 MiB. Local Swift → PostgreSQL → worker checks kept one job and one result with 0, 501 and 1,137 ready photos through all 1,511 arrivals and retries.

On a physical iPhone the visible inventory finished after an app switch and lock, including a minute-long server arrival gap. A separate automatic location update on launch queued a replacement analysis. The worker was stopped before Sol and the original result, unanswered card and responses were verified after restoration. The [dashboard](Written/Views/HomeView.swift) now waits for account restoration and checks again before saving a location.

iOS expired “Connecting Photos” during a redundant second scan after all uploads were confirmed. The installed fix starts that task only for new JPEGs and ends it after checking their receipts. Unchanged inventories skip the second scan. A device check with no missing files started no visible task or new analysis. Delayed activation passed synthetic checks.

Two instrumented build 87 trials used the same 500 visible photos with isolated names and receipts. All 500 arrived in each. Server arrivals spanned 86.5 seconds with 444 after switching apps, and 70.7 seconds with 409 after locking. The longest gap was 1.53 seconds. Both tasks reported success without expiry or a new failure notice. The locked run finished uploading before unlock. Only the final inventory update waited for foreground. The original analysis, pinned photos, cards and answers remained unchanged. Temporary server copies were removed and the regular internal build restored.

The [queue test](tools/test_photo_transfer_queue.swift) passed with 5,001 items, 0/64/128 recovered tasks, cancellation and coalesced completions. [Snapshot tests](tools/test_photo_manifest.swift) passed through 50,000 ready photos, including sparse receipts and interruption. Standard, internal and timing Swift type-checks passed.

An isolated iOS simulator uploaded 1,025 distinct synthetic photos through an app switch, excluding all hidden assets. Its 606-photo snapshot stayed fixed through the other 419 arrivals. Replaying the complete list against that import preserved the same 606 files, one job and one result. A second run retried only the one simulated HTTP 503 failure and finished all 1,025 with the original 581-photo snapshot intact. Simulator tests do not exercise hardware data protection.

## Suggested next checks

Before release, verify Music on a connected phone with a restored library
and check the leading genre against its tags. Test Hobby on a phone without
Apple Intelligence. Verify old notebook migration and
confirm that changing a swipe refreshes the label.

Test a longer transfer with iCloud-only assets, a background start and fast
reconnect. Check the final inventory after suspension.

Check the held render before another paid run. Verify authenticated delivery
of an approved photo-derived artwork, then repeat from a signed iPhone.
Verify a real retailer session, interruption, withdrawal and cross-device
readback. Compare cold startup and art rejection rates on a larger test set
before increasing concurrency.

On the next authorized import, check Sol rejection counts and phone progress.
Understanding spans the global Sol request. Check the additional time for a blind hometown request during consolidation. The parser release did not start
a new model run or change the phone UI.

Verify 0537–0539 in the pilot together with the updated worker and iOS build.
Measure tap to first visible photo and check warm, cold and withdrawn profiles.

1. Check the Favourite label on a phone running build 86.
   Physical checkout is deferred. Before offering it, confirm pickup and mail using sandbox Apple Pay on a designated device.
2. Follow the [fresh phone trial rules](AGENTS.md#fresh-phone-trials). Check
   progress after reconnecting, saved answers, the reveal and both order paths.
3. Use the [frozen prompt and schema](semantic/fixtures/profile_inference/global-shared-interest.json)
   as the baseline for comparing model changes on the same authorized inputs.
   Track missed interests and unsupported claims separately.
4. Measure Story opens, complimentary orders and sandbox payments separately.
