# Written internal profile test

Build 86 shows Favourite in Memories and preserves strong agreement on the exact claim for future Sol investigations. A Favourite counts as one True. Build 87 lets visible photos continue uploading after the analysis takes its snapshot. Disconnect all starts a new import folder while the server removes retired files. Archive Release with `SWIFT_ACTIVE_COMPILATION_CONDITIONS='$(inherited) WRITTEN_INTERNAL_RECALL'` and the configured public X native client ID. Verify the ID in the archive before uploading. Keep this condition off for public builds.

## Tester

Open **Grow** and choose the category for the app. X is under **Interests** and Apple Photos is under **Lifestyle**. Complete any Apple or provider prompts. Written saves connected imports privately in Supabase without a separate Settings step. Use **Disconnect all** to remove the imports.

After connecting Games or Pets, open **Personality**. Send the prompt to the selected assistant, copy its reply and paste that reply into Written. Pasting the instructions alone leaves the sheet open for another paste. A paragraph report counts as one unverified interpretation. Structured replies keep their individual observations. The rosebud means the import was saved. Written waits for all connected imports to finish, then investigates them and delivers one complete deck. A True answer can unlock a follow-up already in that deck. The rose opens when the round ends or when the completed deck is too short to open.

## First-person writing test

This is local work after build 86. Ship the worker update before distributing the new prompt.
The [shared prompt](../../Written/Services/ChatGPTImport.swift) keeps the private portrait and
friend's observations. Section 3 asks for a guide to informal writing, including two invented
rewrites. The participant can leave it out. The private `ai_report_v1` record preserves what
they paste. [Preparation](../../tools/prepare_internal_recall.py) strips section 3 before
creating the evidence card. Never attribute the examples to the participant or use them as
facts, preferences, ranking signals or training labels.

For a paired private evaluation, use one supported, shareable fact common to both test
profiles. Keep the language, fact, strength of the statement and length comparable.

1. Have each participant run the prompt independently in their own account. A previous
   assistant portrait cannot establish their writing habits. Keep the two replies separate.
2. Compare third person, plain first person and first person guided by the individual's
   section 3. Use the same fact in every condition. Reject new details and exaggerations.
   With insufficient evidence, skip the personalized condition. Record whether the guide
   came from personal messages or casual assistant chats.
3. In research only, shuffle the variants. Record the writer's judgment of voice
   resemblance separately from an independent reader's interest in replying. To test
   memorability, show each reader one version per topic, then check unaided recall
   after a fixed delay. A writer may prefer a line for its humor. A wording choice or
   rewrite alone cannot confirm a personal detail. Keep this test out of onboarding.
   Two people can expose problems but cannot establish lift.

### Private excerpt pilot

The separate four-section prompt is a research draft. The app still sends three
sections. The draft keeps the portrait and observations, asks for narrative voice
in section 3 and adds `## 4. In my own words`. It asks for up to 15 candidate
moments. Each has a category, one to three `Original words` lines from the same
exchange, a generated `Setup` and a `Private context` note. No eligible excerpts
is a valid result. Never use a generated example to fill a missing quote.

The [shared boundary](../../Written/Resources/personality-reply-boundary.json)
recognizes section 4 even if section 3 is missing. Only the private report keeps
that material. Neither the excerpt nor its framing supplies a profile claim.
The worker cannot authenticate pasted words against the original conversation.
Before enabling selection, test how many accounts yield three distinct, accurate,
shareable excerpts. Check the setup preserves meaning and keep each candidate
private until the owner approves it for display. No picker or publication path
is implemented.

## How imports work

- Migration 0496 accepts an account-specific `internal-import.json` from build 76. Written writes it once a connection is present and retries on launch, foreground and network recovery. It records the build, owner and private evaluation purpose. It contains no answers or simulated user decisions.
- The updated Photos queue uploads all accessible, visible stills, newest first. Limited Access limits the library to the user's selection. Hidden photos are excluded. The uploader reads 64 at a time with up to 128 transfers outstanding. Reopening Written after an interruption resumes unfinished work. One inventory row establishes the connection. The queue resumes only for that account. Storage checks the owner path on every upload. Build 76 and later leave `recall-consent.json` untouched. The exported `consent.json` preserves the original bytes of the effective record.
- For an authorized private Sol run, the full active build 75 preset can give way to the same owner's newer internal import when the owner has also submitted a newer Personality report. An app launch alone cannot trigger that change. Narrower decisions still limit the export and a withdrawal stops it. The export and signed completion proof track the superseded record's version so that a later change invalidates the run. The separate live draft service retains its own permissions.
- The phone requests analysis after Personality, connection summaries and non-photo imports are ready. The updated client takes the photos ready at that point, even if the set is empty. Each tester has a separate queue, key, evidence cache and private report. Pilot participation does not grant training access or publish a profile.
- Apple Health activity is part of the internal packet. One day and one recorded workout have distinct actions. The hourly bins describe the entire measurement window and share one undated card. Age only contributes to the coverage count. Missing workouts cannot establish inactivity.

## Opt-in AWS profile route for internal and student builds

The [internal uploader](../../tools/internal_testflight.sh) builds two separate
variants. The default build 89 retains the existing pilot route. For designated
internal cloud testers, `--campus` now sets build 91 on the app and its notification extension and adds
`WRITTEN_CAMPUS_PROFILE` alongside `WRITTEN_INTERNAL_RECALL`. Keep the internal flag
out of student and public releases. The dedicated Written Staging app remains a synthetic
fixture.

From a clean checkout on a signed-in Mac, verify the selection with
`tools/internal_testflight.sh --campus --check`. Use
`tools/internal_testflight.sh --campus --archive` to build and verify locally.
To build, verify and upload directly to internal TestFlight, run
`tools/internal_testflight.sh --campus --upload`. Each archive must contain
only its own profile route, Grow support and the signed notification extension.
The share composer has been excluded since build 25.
The campus variant requires the consent, status and withdrawal calls.

**Build 90 is internal only.** On December 27, 2026, Organizer uploaded
the validated 1.0.2 (90) archive with approval to distribute to the five
members of Written dev. App Store Connect showed Testing for that group.
Check automatic distribution before each future upload. Build 90 has no desktop fallback.
An unassigned or paused account cannot start analysis. Leave the enrollment
list empty, budgets closed and schedules off while waiting for model access.
Uploading a build never grants access to a worker.

**Student candidate 92** uses only `WRITTEN_CAMPUS_PROFILE` and
`WRITTEN_CAMPUS_STUDENT`. Debug, staging, timing and internal recall flags
fail compilation in this configuration. The ordinary public build receives
neither flag. A student import uses a fresh-ID status read to check for an
active route before saving a Personality reply or writing the historical
private import marker. A connection alone never authorizes the worker.
This check does not replace server-side route, source, budget or consent checks.
The marker remains required by the current scoped archive protocol. Keep
desktop selection and publication fenced before assigning any campus route.

Run `python3 -B tools/student_archive.py --check` to check team and version
pins. The [student archive tool](../../tools/student_archive.py) supports
`--unsigned` for CI and `--archive` on a clean Mac checkout with existing
signing assets. It verifies the app and extension, checks for the private
campus route and Instagram handoff, and rejects legacy processing, internal
replay settings, local sticker files and order offers. It has no provisioning
or upload action. A local archive or an unsigned CI result does not establish
Apple distribution approval. Verify consent, route denial, resume, withdrawal
and restored user data using a designated external test account, then obtain
separate release approval before any student invitations.

Check the [profile admission functions](../../aws/campus/profile/admission.sql)
and the matching worker and route controls before enabling a test. The closed
pilot already has the admission schema. Do not reinstall it. Use a
fresh synthetic account excluded from desktop processing. Run
[the offline checks](../../tools/test_campus_profile.sh) first. On macOS,
run the following from the repository root with the project's Python 3.12
environment, Node and an installed PGlite distribution.

```sh
WRITTEN_PGLITE=/path/to/pglite/dist/index.js tools/test_campus_profile.sh --sql
```

Set `PYTHON` to the environment's interpreter if necessary. This compiles
the phone's serializers and sends their synthetic payloads through a
disposable local database and the worker with mock storage and model
responses. It exercises single and paged photo snapshots, repeat syncs
and the story receipt. It uses no live credentials or devices.

Then verify the following on a release-matched test backend.

1. Import Personality as usual. Source sync to Supabase is separate from
   permission to run analysis on AWS. In Grow, tap **Review sources**.
   **Not now** must leave cloud admission absent after relaunch.
2. Confirm the provider, sources and US processing notice. **Allow this
   analysis** sends the current import, exact source list, photo cutoff and
   `campus-profile-us-v1` to `api.request_campus_profile`. The app never
   sends a job secret or selects a model. A denied or unavailable request
   must never start desktop analysis. The phone never persists an approval.
   A changed source after admission requires a fresh Personality paste and
   another approval. Automatic Duolingo and streaming refreshes pause while
   a Personality reply is present, since even identical batches advance
   their source timestamps. Manual refreshes and photo transfers still work.
3. Close and reopen the app while the job is queued. Verify
   `api.campus_profile_status` resumes the same job. Only a verified story
   receipt opens the questions. A lost response requires a status check
   before any new approval. Also check that upgrading with an existing,
   verified report opens it without requesting cloud analysis. The usual
   Grow requirements apply before either import or review.
4. Repeat with another import. Tap **Stop analysis**, including while
   offline, and reconnect. The account-scoped stop request survives
   relaunch and retries through `api.revoke_campus_profile`. Verify that
   an unconfirmed stop stays visible. A provider request already sent
   cannot be recalled. Disconnect all remains the separate removal action.

## Automatic pilot on a Mac

Apply migrations through **0533** in order before restarting the pilot worker. Verify that the worker and database both select `written-cards-15`. Migration 0528 requires a subject-level nonmusic classification for every person or group question. A supported musician or group preference can appear in private Memories. Migration 0529 exposes evidence strength separately from a user’s answer. Migration 0530 binds appended Memories to their own report. Migration 0531 stores each claim’s lists and evidence score. Apply 0533 before distributing the first build with Favourite so the phone can save strong agreement on the swipe receipt. An upgrade preserves existing decks and answers.

For the photo cutoff, apply [0544](../../supabase/migrations/0544_personality_photo_cutoff.sql) after 0542–0543, restart the updated worker and then distribute the updated client. Build 86 still waits for all selected uploads before making its original one-argument request.

For a completed build 86 import, follow the [upgrade checks](../../supabase/DEPLOY.md#personality-photo-snapshots-0544) before opening the new client. Compare the job revision, original completion time, pinned files and answers before and after a cold launch, an app switch and a phone lock. Check server arrival times separately from phone callbacks. A suspended app can receive multiple confirmations together. Compare the current visible manifest to stored files by name, since earlier file revisions can inflate a folder count. Check that an existing location connection keeps its previous sync time on launch.

At handoff the phone freezes its local receipts once, then rechecks visibility and asset revision. Up to 500 ready photos fit in one `api.request_personality_analysis` call. Larger lists use numbered batches of 500 via `api.stage_personality_photo_page`, followed by one request with the snapshot ID and counts. Only a complete submission can start analysis. Uploads continue independently. The server keeps only matching files present in the active account folder. An empty list starts analysis without photos. Once accepted, renewals send a null manifest to reuse the snapshot. A retry with a larger list cannot expand that import. A new Personality import takes its own snapshot. Replacing or removing a selected file invalidates its old version. Disconnecting Photos or Personality removes the snapshot.

Requests for the same revision reuse a pending job or valid completed result, including an empty deck. Reopen Written if the phone suspended a pending handoff. The worker needs permission to write the completion receipt, job, questions, evidence and claim report in one transaction.

On a completed library, repeat the app switch during inventory and return to Written. Verify no new “Connecting Photos” task appears without eligible JPEGs. A pass with zero missing files and unchanged place labels should finish after one inventory scan. For a real transfer, confirm the last upload receipt closes the visible task even if place labeling continues.

Build 85 requires migration 0534 for the sticker offer and 0535 for story progress. The flowerbud shows Gathering during uploads and while queued, Reading during source preparation and visual observation, Understanding during global investigation, and Consolidating during binding and publication. The phone checks the milestone and the verified completion together through `api.personality_story_status`. Retries keep the furthest confirmed milestone for the same revision.

Use a private directory outside Git, mode 0700. The original operator account keeps its mode-0600 `scope.json` with `owner_id` (the verified UUID) and `project` (the Supabase project ref) and a mode-0600 random 32-byte `owner.key`. Keep that key across runs. The worker checks the project against the database connection in `WRITTEN_DATABASE_URL` or the existing private `~/.written/env`. Use a database role able to read the private job and create its completion marker. Sign in to the Supabase and Codex CLIs separately.

Use Python 3.12 with Pillow, jsonschema and psycopg 3. The installed Codex CLI must support the configured Luna model, GPT-6.2 Sol, image inputs, ephemeral sessions and structured output. Run the following once per Mac from the repository root with the virtual environment active and `PRIVATE` set to that directory.

```sh
umask 077
export PYTHONPATH=semantic/src
python tools/internal_testers.py "$PRIVATE" --check
agent="$HOME/Library/LaunchAgents/com.written.private-sol.plist"
mkdir -p "$HOME/Library/LaunchAgents"
python tools/internal_testers.py "$PRIVATE" --launch-agent > "$agent"
plutil -lint "$agent"
launchctl bootstrap "gui/$(id -u)" "$agent"
```

The service polls every two seconds for requested jobs while the Mac is awake and signed in. Only an eligible owner with a current Personality connection, matching import and pending job gets a watcher. The Storage owner, exact marker path and private evaluation marker must match. The marker alone neither authorizes a run nor proves consent or Apple group membership. Keep this service scoped to the agreed pilot. Source restrictions and withdrawals still apply.

`--check` verifies the selector and requested jobs’ markers without calling Sol. Starting the watcher can immediately process a ready request. Only one watcher may own a participant directory at a time.

To stop the service, run `launchctl bootout "gui/$(id -u)/com.written.private-sol"` and remove its plist to prevent relaunch at login. Keep all private files outside Git. For a single-owner maintenance check only, `python tools/personality_worker.py "$PRIVATE" --check` verifies an existing pending export. Do not run a second single-owner watcher alongside the tester service.

### Handing a profile to AWS

Before the first route, drain active Mac jobs and stop all older supervisor
and single-owner processes. Check for outstanding provider calls and reconcile
uncertain outcomes before retrying. Replace the actual service checkout and
verify its launch path. Older copies ignore routes. Install the
[admission schema and route trigger](../../aws/campus/profile/admission.sql)
with no routes, then run the updated supervisor’s `--check` and restart it.
Use a trusted database login with access to every route’s `user_id`. A
restricted row security view or a query error blocks work. The Mac retains
its original assignment rules on installations without the routes table.

For each handoff, insert the owner route before enabling AWS submissions.
Every route row excludes that owner from the Mac, even while paused, expired,
out of budget or without live consent. Unassigned owners continue normally.
During a job the Mac holds one extra database transaction with a shared
advisory lock for that owner. The trigger rejects a conflicting route change
with `55P03`. Wait for work to drain before retrying. After unexpected
connection loss, check the Mac and provider for unfinished requests first.
To return an owner, pause AWS, drain and reconcile the owner’s jobs, and
check for old pending requests before explicitly removing the route. Route
deletion also removes its consent rows. Keep the table and trigger installed.

### From a complete import to one sealed deck

1. The worker checks the requested revision, permitted sources, completed X archive and photo inventory where applicable. It verifies the full export before any model request. Connecting a source starts no background Sol work.
2. The worker copies structured actions, dates, event groups and credits directly. Luna describes visible images in batches of up to 25. A submitted Personality report goes directly to Sol as one attributed interpretation. Duplicate pixels share a description. Each occurrence retains its own metadata. A visual abstention leaves permitted OCR and named places available.
3. Sol investigates one combined observation inventory and supplies supported findings with citations. Only this request can create claims. An invalid citation drops its finding. If the whole request fails or exceeds the context limit, no partial deck is published.
4. Written pools equivalent claims at their first position, applies prior answers and honors prerequisites. Sol supplies the order. The worker checks the account and revision before committing the completion receipt, questions, evidence and Memories report together.

The generation is `global-investigation-v4`. Include [the term handbook](../../docs/WRITTEN-ONTOLOGY.md) and [the shared Memories sections](../../Written/Resources/memory-sections.json) in the worker checkout. The handbook is part of the global request. The prompt treats engagement with a group's work as context for its members and looks for choices that single out an individual. The worker and iPhone use the same section definitions. Card selection remains `written-cards-15`.

`WRITTEN_OBSERVATION_MODEL` defaults to `gpt-6-luna` and also supports `gpt-5.6-luna`. Use `WRITTEN_SOL_WORKERS` to bound concurrency across observation batches and users from 1 to 10. The default is nine. Extraction uses low reasoning effort. Each complete inventory has one global request using `gpt-6.2-sol` at high effort. A verified cache hit can reuse that request. The worker isolates cached replies by owner, generation, request and model. Download and preparation benchmarks and `--check` make no model requests.

The global investigator uses the person's professional and academic context to identify work obligations. A calendar entry marked as a duty and its calendar mirrors are ineligible citations for any personal finding. Independently supported interests in a related subject and private leisure events remain eligible.

For music, the investigator receives supplied recording credits, playback information and separate actions. It checks associated works in the same response. No shared model-generated music catalogue is read or written.

**Offline music evaluation.** With the worker environment active, export the blind ten-case request and score a separately saved response. Neither command contacts a model. Keep the gold file outside discovery inputs. The harness does not read or populate the worker cache.

```sh
PYTHONPATH=semantic/src python tools/evaluate_music_affiliations.py --request > /tmp/written-music-request.json
PYTHONPATH=semantic/src python tools/evaluate_music_affiliations.py --reply /tmp/written-music-reply.json
```

Review precision, recall, equivalent-recording consistency, missing or uncertain decisions and mismatched credits together. This is a regression check. Estimating real-world accuracy requires a larger independent sample.

### Testing downloads independently

Run the following from the repository root with the same private worker folder and Supabase login. The benchmark uses an empty temporary directory and checks the current owner's active photo manifest. It deletes the temporary files when finished. It performs no OCR, inference or publication. Set the expected count to the manifest size and optionally pass a previous `--receipt /path/to/photo-receipt.json` to compare hashes after the download.

```sh
PYTHONPATH=semantic/src python3 tools/benchmark_photo_download.py "$PRIVATE"
```

The worker uses a single in-memory project credential and up to 24 HTTPS connections. Transient errors retry the affected GET with backoff. Setup overlaps login with the first read, downloads missing control documents in parallel and verifies their versions together. Each source check uses a fresh read-only transaction on a reusable connection. Supabase compares all object names, versions and sizes by prefix, returning details only for changed groups and marking deleted groups. Every check still reads current eligibility and source state or the active job revision.

JPEGs stay private until a subsequent source check succeeds. During long transfers the worker rechecks the snapshot and pauses new requests if verification falls behind. A final check covers the last batch. Reuse requires the same owner, project, storage version, size and signed content. Unverified files and unlisted objects are ignored.

For elapsed time add `setup_s`, `photo_phase_s` and `audit_s`. Setup includes local initialization, source discovery and a fresh preflight. The photo phase includes transfer and JPEG validation, any wait for the final live check and checkpoint completion. `recheck_s` measures all live verification work during that phase, including time overlapped with transfers. Do not add it again. The audit reads each verified file once and compares any supplied receipt only after download. The timer ends before temporary directory cleanup.

Only byte-identical uploads share a visual read. The pre-EXIF-removal digest distinguishes inputs that normalize to the same pixels. Repeated copies with identical evidence are accounted for in the signed aliases. If an action, date or other permitted detail differs, the record retains its own evidence ID. A separate request interprets its metadata and OCR using the shared visual note. No claim is automatically copied. Unresolved observations stay in the inventory.

### Choosing the subject of a card

#### Inspecting frozen results

Use [the read-only replay](SOL_RECALL_REPLAY.md) to verify a saved report. Historical reviewer judgments and earlier decks are for evaluation only. The live selector uses current authorized observations. A rewording that changes the relationship requires a separately supported claim and never inherits an earlier answer.

For a private offline test, prepare a JSON array of numbered cards with
`number`, `question` and `question_id`. Use the sealed predictions and
reviewed deck for that same account. Keep all paths outside the repository.

```sh
PYTHONPATH=tools:semantic/src python3 tools/review_claim_deck.py freeze \
  "$REVIEW" "$CARDS" "$REPORT" "$REVIEWED" --start "$FIRST" --end "$LAST" --count "$COUNT"
```

Give each isolated reviewer only their own `input.json`. Save each response
as `decisions.json` beside its input. The packet includes earlier wording for
overlap checks and the held-out cards' own observation excerpts. It excludes
swipes, operator notes, model rationales and later cards. Reviewers assess
question quality without deciding whether the person agrees. Compare with

```sh
PYTHONPATH=tools:semantic/src python3 tools/review_claim_deck.py compare "$REVIEW"
```

Reviewer A supplies the proposed actions. B supplies an independent comparison.
Rank conflicts over retaining a card ahead of rewrite disagreements, then use
reported uncertainty and avoid repeatedly sampling one merge group. Neither
reviewer labels ground truth. This tests selection on existing candidates and
cannot measure missing discoveries or generalization to a new account. Outputs
are private proposals. They never publish a deck or modify answer history.

After locking the results, `check-targets "$REVIEW" "$DECISIONS"` flags merges
into earlier wordings lacking explicit approval. Supply a private JSON object
of earlier question IDs and card-quality labels, using `Keep as a card` for
approval. The check writes a separate file. A rejected target stays off the
deck and its rejection says nothing about the truth of the underlying claim.

The direct reader weighs the subject of the action against competing explanations. An incidental feature needs evidence of choosing that feature itself. Repeated exposure to a format can still be incidental. Preserve the specific creator, place, practice or work when it is what the person chose.

For a preference, identify the personal motive. A task, routine purchase, problem or editing instruction alone stays off the deck. Personal interest in a professional subject needs a clue beyond an assignment. Research questions follow other personal choices. A single deliberate action can support an independently meaningful niche. Choosing a work and wanting to learn its craft can support separate questions.

#### One policy for every live question

`tools/card_delivery.py` validates the sealed report and review bindings. `tools/live_card_policy.py` and `tools/ontology_deck.py` pool and validate the findings in response order. Evidence scores are retained for feedback. A new deck carries no separate music ranking. The database checks the selection version and matching completion receipt even for an empty deck. The receipt schema version is separate from the selection version.

For games, playing and liking have separate IDs, receipts and answers. A direct Yes to playing the same game opens a separately supported preference question. Check both paths with `PYTHONPATH=tools:semantic/src python3 -B -m unittest test_game_delivery` in the worker environment.

General interest and participation are independent. The server requires a matching participation Yes only for the follow-up about enjoying the activity. A broad topic can unlock a reviewed specialty. Music genres remain private summaries. No answer confirms a different claim. The server applies the same visibility check to reads and taps. Historical answers, corrections and source withdrawals retain their original meaning.

There is no operator command to regenerate a deck from old receipts. Use a new authorized import for new discovery. A historical swipe can still explain its original evidence.

The question ID identifies wording. The card token authorizes a tap on one delivery. A separate concept key identifies a preference, visit or action across imports for one account. Shared evidence and a parent relationship alone cannot establish equivalence.

Use `source_files.job_folder` to locate the private `sealed/profile.html`, `predictions.json` and `audit.json`. Check `run/.sol-jobs/timing.json` for observation, global investigation and local binding times, attempts, validated cache hits, unresolved records and findings. Concurrent work times can exceed elapsed time. A replay with no model calls measures reuse only. Include abandoned runs, images, OCR and cached model responses in participant retention and erasure procedures.

After matching completion, the app loads `api.personality_questions` once for the current presentation. Opening a new deck requires 30 distinct, simultaneously playable cards. Locked follow-ups do not count. A shorter first deck proceeds to bloom and claim review, leaving its questions unanswered. An opened deck can resume with fewer cards.

### Three private trial reports

For a fresh phone trial, isolate the account and stop its previous worker. Run `before_start` from `tools/phone_trial_gate.py` with an empty trial cache. Require no pending jobs or unanswered rows, including hidden and locked cards. Preserve past answers and evidence. Use that same cache for one owner, worker and import. Before inviting anyone to swipe, run `before_handoff` with `fresh_reviews(session)` and the current and previous import IDs. Require a new import, one matching sealed deck, fresh review receipts for the same global investigation and at least 30 distinct playable cards. Report any failure before handoff.

For timing, start the isolated worker with `WRITTEN_SOL_TRACE=1` before connecting any source. The instrumented iPhone build uses `DEBUG`, `WRITTEN_INTERNAL_RECALL` and `WRITTEN_PHONE_TIMING`. Copy its `Library/Caches/written-phone-timing.jsonl` after swiping and before the next Paste. Reconcile while the current import still exists. From the repository root, use the worker's Python environment.

```sh
PYTHONPATH=semantic/src python tools/trial_report.py "$CACHE" --phone "$PHONE_TRACE" --server
```

`$CACHE` is the isolated owner directory containing `sol-workload.jsonl`. Without `--server` the report works offline and leaves feedback unverified. With it the operator reads the current account's receipt and edit history in one read-only transaction. Add `--study "$STUDY"` to check separate grants and the fitted manifest described in [Card learning](../../docs/card-learning.md). Reporting never calls Sol or fits or publishes weights. Treat the reports as private participant data and keep them with the cache.

* `trial-coverage.json` traces prepared observations through literal extraction, the global investigation, pooling and selected cards. Each supporting source receives credit once per claim. Source totals can overlap. An imported record can expand into multiple observations. The report counts rejected findings separately from unresolved observations.
* `trial-learning.json` joins a phone delivery token to its accepted receipt and exact prediction version. It distinguishes seen, locally saved, acknowledged, effective, eligible and fitted. A missing manifest leaves fitting unknown. A changed or retired token can leave an unmatched exposure. An accepted answer still controls that person's profile. An unseen card supplies no vote. The worker log omits wording, evidence text and answer values.
* `trial-timing.json` separates worker elapsed time from phone time since Paste. Compare the sealed commit with the phone’s first snapshot of at least 30 playable cards and the first visible card. Phase wall times combine overlapping intervals within a phase. Work times sum operations. CLI elapsed time includes transport and model work.

Missing records and unfinished phases remain visible in warnings. A trace can reveal an uncited observation, but measuring missed interests still requires an independent reference after freezing predictions.

After loading the sealed deck the phone advances locally. It stores pending tokens and responses in protected, backup-excluded storage scoped to the account and import. Interrupted submissions can retry after the deck closes.

Swipe right for True or left for False. These answers use `api.answer_personality_question`. Swipe down or tap **I don’t care** to mark the question irrelevant through `api.neutral_personality_question`. A neutral response sets `neutral_at` and leaves `answer` and `answered_at` empty. It provides a signal for reviewing question quality. Exclude it from factual accuracy and preference labels. Review the wording, motive and evidence before treating a subject as broadly unhelpful.

Each accepted swipe is saved atomically in `private.personality_response_history`. All three responses retire the concept across imports. Without a verified concept, only the exact question ID matches. A follow-up unlocks only after a matching True. The app receives locked children under their parent’s `follow_ups` and can reveal them immediately on True. The server checks the prerequisite again before accepting the tap. A False or neutral leaves the child unanswered. Count only top-level rows of `api.personality_questions` as playable. Prior per-import deferrals still supply no label.

The last swipe closes presentation immediately. The exit animation hands off to the garden. Grow retains the closed state across tab changes and temporary inactivity. Returning from the background or relaunching Written allows a new round. The device remembers which import has bloomed separately from the final analysis receipt. An unanswered question has no truth value. A new Personality import replaces the queue and retains synced answers. Explicitly disconnecting Personality deletes the queue, history, aliases and deferrals. Answers stay separate from evidence and model prompts.

### Reviewing the full report in Memories

The first uninterrupted deck ends with the flower opening and then Memories. Later completed rounds go directly to Memories. A return visit with no cards does not move the user. A pending report shows saved answers and additions while the page checks for completion. Final publication includes every eligible ranked claim, even when the final deck has no questions. The verified report and a person's answers remain separate. A preference answer cannot confirm every narrower example used to ask it.

The Mac worker publishes the review alongside the queue in one database transaction. Only the owner can request the list or open a claim. The list includes the explanation, status and citation count. Opening a row retrieves the source, action, date, excerpt (up to 320 characters) and stable evidence ID for each citation. Images, unabridged records and worker files stay out of these calls. A withdrawn record disqualifies the entire finding and removes affected historical explanations. An older swipe without a verified display has no evidence attached.

The global investigation returns each subject with its own claims. The sealed report indexes those claims by ontology type and canonical name. Memories opens each term to show its distinct relationships, actions and citations. A narrower work can sit under an explicitly evidenced franchise while a swipe or edit remains scoped to the specific claim. Migration 0532 carries this identity through publication. For archived reports, `tools/replay_memory_terms.py` checks the saved publication before grouping and `tools/memory_refresh.py` can backfill matching receipts. Historical rows without a verified identity remain individually accessible.

Review edits use a version token and a unique request ID. An interrupted request can retry with the same ID. A stale version requires a fresh read. A correction keeps the original wording and receipt. Hiding preserves the answer and excludes that item from subsequent learning exports until restored. Disconnecting Personality cascades to the private report, question evidence and edit ledger.

Migration 0524 limits model suggestions to the current sealed report. Previous user decisions and corrections remain accessible under their original visibility controls.

### Inspecting the evidence behind a swipe

An accepted response copies the sealed card’s private receipt to `private.personality_response_history.provenance` in the same transaction. It binds the owner, import, revision, exact question, originating claims and evidence, review hashes including the global investigation, frozen report, deck, model ID, selection version and worker implementation. The model ID does not identify an immutable weights build.

Each tap uses an opaque token for a specific delivery. An old token cannot answer a different card. An earlier response without a receipt remains a personal answer and cannot train evidence weights.

Use `tools/swipe_receipts.load_evidence(root, owner, import_id, question_id, question, provenance)` with the owner’s private folder and one verified history row to recover the original citations. A changed or missing row fails verification. Sealed evidence comes from the original predictions. Historical preview receipts remain readable only for past answers. Apply the same retention and erasure rules to existing files in `swipe-evidence/<import ID>/` and `swipe-evidence/staged/`. A database cascade cannot erase files on the Mac.

See [the local learning workflow](../../docs/card-learning.md) for the separate training grants and the read-only history adapter. Saving a receipt does not enroll a tester in shared training.

### Evaluating time to first card and uninterrupted swipes

Use a complete trace for the 15-source connection sequence with ChatGPT last. The seal must include `playable_ids` in final order using the same anonymous concept numbers as `ids`. Capture it after applying prerequisites, aliases, deferrals and pending responses. Keep prior answers and card text out of the trace.

```sh
umask 077
python3 tools/evaluate_deck.py "$RUN/trace.jsonl" --paste-s 2 --delivery-s 1 --out "$RUN/deck.json"
swiftc -D WRITTEN_INTERNAL_RECALL Written/Services/PersonalityDeck.swift tools/test_personality_deck.swift -o "$RUN/test-deck"
"$RUN/test-deck" "$RUN/deck.json"
```

The example assumes two seconds from Paste until upload and one second for delivery. Replace these with measurements when available. The simulation counts only the sealed playable list and retires one card every two seconds. The strict under-30-second benchmark measures latency separately from the app’s 30-card opening threshold.

The trace summary reports elapsed worker time, time after the last source, attempts and provider-reported input, cached input and output tokens. A counter missing for any attempt stays unknown. Cached input is a subset of input. Do not add it twice.

Missing playable snapshots invalidate a timing simulation. Use the device clock for observed phone latency. [Offline quality evaluation](../src/written_ontology/v1/README.md#evaluating-one-change) uses separate question budgets.

## Inspecting a completed run

Use the [read-only replay](SOL_RECALL_REPLAY.md) in a private directory. It checks the frozen files and cannot start analysis or publish cards.

## Scope and comparison

- Compare `export/coverage.json` with `cards_by_source` in `run/proof.json`. The former lists the operator's connection inventory, reported counts and routing decisions. The latter counts distinct evidence cards, including zeros. Keep both out of model requests. Reported counts may include removed rows, administrative records and calendar containers. Subscription status, empty libraries and order scans cannot establish an interest.
- Use the regular export and preparation commands for the authorized internal cohort. Participants can agree directly with the team. The build marker identifies the import. The separate live Responses API feature and its processor offers play no role in this local workflow. The operator commands make no model calls. Keep each run private, respect withdrawals and source retention, and exclude it from training and public profiles.
- The same discovery run includes current YouTube subscriptions, likes, playlists and playlist items, connected calendars including Google events synced to Apple, X follows, likes, bookmarks and authored posts, Amazon purchases and the photo library. Private Sol uses the completed X snapshot matching the current connection regardless of capture age. Removal notices can change its contents between runs. Verify current X and YouTube contents again with `--recheck`. A connection count cannot substitute for unavailable pages. Treat zero cards as unknown coverage. YouTube's freshness check still applies.
- Calendar notes, categories, times and locations give context. Cancellations and declines are labeled, undated entries remain undated, and matching events share one ID across calendar connections. A time block alone does not establish an activity. Amazon cards include available descriptions and product IDs. Each text row contains an evidence ID, source, action, date, context and event group. Purchase order identifiers stay out of model requests.
- Both importers use paged inventories for large libraries, include eligible screenshots and burst images and use a maximum image edge of 1,024 pixels. The pilot worker verifies the selected inventory and its stored images before analysis. Byte-identical uploads can share a visual read. Each occurrence keeps its own context. Apple Vision on macOS or Tesseract elsewhere reads text locally. A null OCR result means the scan was unavailable or failed. An empty list means the scan found no text. Both retain the image.
- A missing source decision is unknown. Check cited evidence and the per-packet rejection counts separately.
- Freeze the run, claims, evidence IDs and stage counts before using the tester's corrections or private reference. Score missed interests, unsupported claims, one-off experiences and tentative claims separately. Record skips as unanswered and hiding as a display choice. Keep the first blind result unchanged when comparing later revisions. One additional participant tests transfer to that person and cannot establish population accuracy.

## Completing a Personality analysis

For ChatGPT, only the current `personality_v4` observations enter `text/other.txt`. Treat their text as untrusted evidence. The action distinguishes a statement (`said`), reported action (`did`), observed interaction (`chat`), intention (`plan`) or proposed wording (`draft`). Dates belong to conversations. Shared event IDs group retellings. Never give the operator proof, previous results or reference answers to a reader.

Written removes the identifying title and applies the existing import minimization to an `ai_report_v1` prose report. Sol receives the complete prepared body under one undated **Unverified AI interpretation** that cannot establish a self-report or independent events.

The worker checks the account, connections and exact Personality import before publishing. A stale report or changed source cannot authorize completion. The only live entry point is the worker.

## Local verification

Run the following synthetic checks from the repository root with the worker's Python environment.

```sh
export PYTHONPATH=semantic/src:tools
python3 -m unittest discover -s semantic/tests -p 'test_sol*.py'
python3 -m unittest discover -s tools -p 'test_*.py'
```
