# Written Staging on iPhone

Open [WrittenStaging.xcodeproj](../../../WrittenStaging.xcodeproj/project.pbxproj)
in Xcode, choose **Written Staging** and the iPhone, then Run. It uses automatic
development signing with the Written team. The Debug target installs alongside
Written as `com.written.datingapp.staging`. It has no pilot credentials, push
registration, URL handlers, app groups, analytics, real account connections or
photo permissions. It shares Written's rose, card film, notebook, movable
stickers, Memories cards, claim detail, evidence viewer and review controls.
The [staging shell](../../../WrittenStaging/WrittenStagingApp.swift) owns navigation
and keeps the test session and sticker layouts in memory. The source picker,
swipe deck, social tabs, checkout and sharing from signed-in notebooks stay
outside the test. The standalone device checks below use only bundled samples.

The [client](../../../WrittenStaging/StagingClient.swift) can contact only the
written-replay project. The first green check verifies the Auth service.
An operator must open a new window for a signed-in test. The client never
creates or admits accounts. It keeps the session in memory. It cannot use a
pilot account or change the project, import ID, input files or task routing.

## Check the device without a run code

Open [Device checks](../../../WrittenStaging/StagingDeviceChecks.swift) above
the sign-in form. No sample account or worker is required.

Choose **Preview Grow subtitles**. Under **Gathering Stories…**, watch
“Percolating” change to “You can switch apps and come back later.” and back.
The title and progress bar should stay in place. Choose **Change stage → Media**
and repeat with “Watering with Media”. Each stage starts with its own caption.
For a direct offline launch, pass `-preview-grow-subtitles` to Written Staging
in Xcode. The debug console records caption changes under `[GrowSubtitle]`.

1. Choose **Finish while open**. Expect no alert. Choose **Arm background
   check**, allow notifications if prompted, wait for **Swipe Home now**,
   then swipe Home with mirroring off. Leave **Simulate 2 seconds of work**
   off for the first check. The sample finishes during the Home transition.
   Expect one **Media connected** alert about a second later. Stay outside
   for five seconds. Check the banner and Notification Center independently.
   Open through the app icon and tap **Recheck delivery**. Compare the
   result recorded while away with the result on return. The check stays
   armed across screen changes until cancelled or consumed by the next
   background transition. In Xcode, filter the console for `[GrowCheck]`.
   Look for `simulatedWork=false`, `leaving background=true check=armed`,
   `submitting transition=true` and `deliveredWhileAway=Optional(true)`.
   An accepted request alone cannot prove delivery. Arm a second check and reopen
   immediately, before the second elapses. Expect no late alert. Repeat
   with the switch on. Work now finishes two seconds after leaving and
   requests an immediate alert. Returning before that work finishes should
   produce no alert. Use Home, not force-quit.
2. Return and press **Preview sample**. Switch between **Note** and
   **Stickers**. Check that the tilted Nomad card stays in the same place
   above both 1080 × 1920 pages and leaves both titles clear. The sticker
   page should show Nomad, the Tokyo stamp and the corgi watercolor. The
   pet is a bundled copy of the [December 26 synthetic artwork](verified.json)
   used only in this preview. For each page choose **Open draft in Instagram**,
   check the Stories editor and discard the draft. The app cannot confirm
   publication, grant discounts or create orders in this test.
3. Choose **Check Music and Hobby**. Verify that the synthetic tracks
   produce Jazz and the reviewed interest produces Henna Design. Record
   whether the device model or fallback provided the label. This sample
   does not read the tester's library.

Staging has no remote notification registration or Apple Pay entitlement.
Verify Personality delivery and payments separately on the signed campus
build. Do not enroll a pilot account for these device checks.

## Test on a phone

1. Enter the eight lowercase hex digits, temporary joint test email and password
   privately provided for this window. For an invitation with the standard
   `joint-phone-<tag>@example.com` address, the iOS **Paste** button accepts
   all three lines together. Paste only fills the fields. Tap **Sign in**,
   then **Grow my sample profile** once. If the import was already requested
   on another device, the same login resumes it. Sign each client out before
   retiring the window. Only one client should perform the file cleanup.
   Only the build-77 synthetic marker and the pinned checkerboard are uploaded.
   The signed-in client checks both by reading their bytes back. Existing
   objects are never overwritten.
2. The dispatcher checks for work once a minute. The plant opens after both
   story completion and a matching review. Tap **Reveal my card**. The
   [garden](../../../WrittenStaging/StagingGarden.swift) shows a collection
   card without inventing answers. Reduce Motion goes directly to the note.
   Signing back into the same window resumes a submitted import.
3. Tap **Memories**. Open **playing chess** and inspect the four sources.
   Try **True**, then reopen to verify the saved answer. The tagged routes
   project the app's story, hometown, evidence and edit functions into the
   temporary public API. The release editor rotates the claim receipt on each
   edit. Re-read after any edit attempt, retaining the same import, revision
   and claim ID. Unrelated refreshes must match the last accepted receipt.
   Only answer, hide, restore and reset operations are enabled.
4. In **Biographics**, tap **Hometown** and save St. Louis. Tap **Open sticker
   notebook** and opt in separately to **Paint this pet** for the description
   of a fictional corgi. Check the stamp and pet. A request can take several
   ticks. Refresh if the pet service was still starting. An interrupted write
   needs a read before another action.
5. Return to **Memories**. Tap **Finish and remove sample files**.
   Confirm removal. This clears the test city, removes the pet, deletes and
   checks both uploads, then signs out. **Sign out** alone preserves the run.
   The operator still needs to retire the hosted resources.

## Operator checklist

Use only written-replay in us-east-1 and an unused random tag. All dynamic SQL
and credentials stay outside Git and the app. These are dedicated test
resources. Keep them out of Supabase's automatic pilot migrations. Do not
reuse an old deployment or grant access to a previously closed rehearsal.

1. Follow the [joint run](README.md#rehearsal-procedure) with two fresh,
   email-confirmed `joint-…@example.com` identities marked
   `app_metadata.written_test=profile-v1`. Use a fresh owner, comparison
   user and import UUID. Keep the comparison user out of the phone.
2. Construct `w = PhoneWindow(tag)` from [phone.py](phone.py). Install
   `w.build(owner, import_id)` and `w.storage_policies(owner)`. Keep gateway
   JWT verification enabled for `w.broker()` at `w.broker_name`. This creates
   one two-hour admission. Contact only the named test project. Check for
   collisions before provisioning and stop on ambiguity.
3. Replace the joint role prefix with `w.schema + "_"`. Issue expiring
   profile, pet and origin job logins inheriting only the corresponding
   worker, pet and origin role. Use the staging pooler over verified TLS.
   Store the credentials and dispatch tokens in the corresponding temporary
   AWS secrets. The database stores token digests. Limit dispatch to the
   admission deadline and at most three profile starts. The default run
   simulates both art and profile responses and needs no artist key.
4. Render three task stacks with `w.task(..., live=False)` by default and both disabled
   launchers with `w.launcher(...)`. Use the profile security group with
   HTTPS and transaction pooler egress. The phone replaces the ECS test
   client. Check an idle profile worker and both art tasks with
   `WRITTEN_TEST_CHECK=1` on the art tasks only. Verify zero calls. Set
   `pet_checked_until` no later than the deadline, then start both schedules
   and verify heartbeats. Give the owner the temporary login privately.
5. Verify exactly two uploads, one committed matching report, at most one
   lease per art lane, and owner readback. Disable both schedules and
   confirm zero running or pending tasks before retiring resources.
   Require zero sessions, uploads, open tickets and requested art after
   phone cleanup. Check the tagged profile and sticker dispatch times and
   query only aggregate status, timings, edit counts and image sizes.
   If the phone missed expiry, clean up those two test
   objects with the staging Storage API under operator control.
6. Set the transaction-local `written.test_owner` and `written.test_other`
   to the two synthetic UUIDs and execute `w.retire()` in that transaction.
   It includes the guarded close and restricted drops. A dependency anywhere
   outside the tagged fixture must abort retirement. Never use a cascading
   drop. Remove the tagged broker, five CloudFormation stacks and five
   temporary secrets. Remove the temporary invitation. Keep the shared base,
   existing profile anon secret and previous rehearsals untouched.
   Verify zero remaining test roles, namespaces, policies, RPCs and users.

## Optional live sticker test

Use a fresh window with explicit approval for one city stamp, one fictional
pet and their reviews. Keep profile inference simulated. Set one operator
flag `art_live=True`, pass it to `w.build(owner, import_id, art_live=art_live)`
and use `live=art_live and lane != "profile"` when rendering each worker.
The admission field tells the phone what to disclose. It grants no access.
Install `w.samples()` after the schema and policies for the two private
synthetic previews. Each artist receives only its corresponding existing
staging secret. Keep these secrets out of the temporary deletion list.

For a pet-only test pass `hometown_enabled=False` to `w.build` and omit the
Origin worker and schedule. Install the matching staging app and admission
RPC together. The app uses the tagged save grant to decide whether to offer
Hometown editing. A denied save does not mean the login expired.

Check both workers in probe mode before enabling the schedules. Pet probes
check model access. Origin probes check database grants. Neither paints.
The budget is one lease per lane even if a review rejects the image. A
retained preview proves generation only. Verify a finished PNG and phone
readback separately. Never publish the preview as a substitute. The guarded
retirement removes both previews with the tagged schema.

For a signed-in delivery check, record the approved PNG size and compare
its digest with the bundled preview. Check the owner's successful status
request before any operator HTTP read or cleanup, then confirm the image on
both paper and cover. If a temporary counter tracks ready responses, scope
its update with `WHERE singleton IS TRUE`. The [PostgREST safeguard](../../../supabase/migrations/0486_an_update_from_a_users_session_needs_a_where.sql)
rejects an unqualified update even on a single-row table. An SQL editor
read can still succeed. After fixing a read error, refresh the existing
painting without requesting another generation.

For a failed pet attempt, inspect the final worker step and the five
allowlisted booleans in `reviewChecks` if present. The `finish` step covers
processing before the review request. A `review` step alone cannot identify
a rejected criterion. Never log the provider response, pet description or
image. A failed cutout may include one allowlisted `cutoutIssue` code. Both
review views use a gray background to make the white edge visible. The saved
PNG keeps its transparency and must pass all five checks.

## Test the artist alone

For a separately approved fictional corgi, [pet_rehearsal.py](pet_rehearsal.py)
renders a disposable template from the staging account ID, fresh eight-digit
hex tag and existing `written/staging/pet` secret ARN. The task uses the pinned
integration image with the current pet artist embedded. It has no task role,
database, uploads, user records or queue. It exercises the painting and review
steps only. It cannot verify delivery to the notebook.

1. Validate the rendered template. Create the temporary stack in us-east-1
   with `CAPABILITY_IAM`. Check its exact task revision, command, image digest,
   execution role and sole secret binding. Use the staging base cluster, its two
   subnets and outbound-HTTPS-only group.
2. Run one Fargate task without overrides. Require a successful exit, a
   positive `check` and empty `calls`. This reads model metadata only.
3. Within the two-hour window, run one task with `count=1` and
   `WRITTEN_CORGI_RUN` set to the same tag on the `pet` container. Use a fixed
   ECS client token for this run, distinct from the probe. No schedule,
   service, automatic retry or second launch. Inspect task status after any
   interruption. Only the running process holds the PNG. Keep the bounded
   review diagnostics and discard the image.
4. Confirm both tasks stopped and delete this stack. Verify removal of its
   execution role and log group, and that the task definition is inactive.
   Preserve the shared staging base and artist secret.

## Check the portrait path

[photo_rehearsal.py](photo_rehearsal.py) takes the staging account, a fresh
eight-digit hex tag, the staging pet secret ARN, an approved synthetic red
corgi photo path and its SHA-256. The renderer validates the bytes locally.
The template includes only the digest. It creates a private encrypted
bucket, a task role scoped to three keys, and the one-shot task resources.
There is no database or dispatch access. The task uses the same image
normalization and five review criteria as the pet worker.

1. Create the temporary stack in us-east-1. Upload only the approved source
   bytes to `portrait.jpg` in its output bucket. The key is fixed for JPEG,
   PNG and WebP. Never use an account export or real photograph.
2. Run one staging task without overrides. Require `check=true`, no model
   calls and a successful exit. The probe verifies the exact photo digest
   and reads the two model metadata records.
3. Within the two-hour grant, set only `WRITTEN_PHOTO_RUN` to the tag on
   the `pet` container. Use count one and a fixed client token. A conditional
   write of `started` claims the sole attempt before screening. Keep this
   marker even if a call fails. A timeout never authorizes another attempt.
4. Only a reviewed 512 × 512 RGBA sticker can become `approved.png`. Verify
   the byte count and SHA-256 against the bounded task report. A successful
   task alone does not verify archive routing or display on a signed-in device.
5. Check that both tasks stopped, remove the three known objects if present,
   delete the stack and verify that its roles, bucket and logs are gone.

## Offline verification

Run the [joint suites](README.md#offline-tests) with PGlite and the campus
Python dependencies. On macOS run the following from the repository root.

```sh
PYTHON=python3.12 tools/test_staging_phone.sh "$WRITTEN_PGLITE"
xcodebuild -project WrittenStaging.xcodeproj -scheme 'Written Staging' \
  -destination 'generic/platform=iOS' CODE_SIGNING_ALLOWED=NO build
```

The [Swift integration test](../../../tools/test_staging_phone.swift)
uses [a local adapter](../../../tools/staging_phone_fixture.py) with tagged
PostgreSQL functions, storage policies and profile worker. Auth transport,
model output and painting are simulated. A successful unsigned build cannot
verify a device installation or live backend connectivity.

Run [the bundle check](../../../tools/check_staging_bundle.py) with the path to
the Debug `WrittenStaging.app`. It checks the app ID, embedded Supabase
host, pinned JPEG, resources and presence of the shared UI in the binary.
It also checks for known pilot, account and checkout references. Verify the
signed product launches in Xcode on the intended device separately.
