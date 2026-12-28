# Campus source review · 8a

Reviewed the December 27, 2026 student candidate at `03fb17b`. The [website supplement and store worksheet](CAMPUS-DISCLOSURE-DRAFT.md) remain unpublished. The student app now shows a source-specific notice before saving. No public policy, server grants or enrollment settings changed.

Written 1.0.2 (92) reached internal TestFlight on December 27 with this revision and the updated notebook and Story layouts. Xcode verified Apple Distribution signing for the app and notification extension. One iPhone opened 92 and blocked analysis for an unenrolled account. This internal-only build cannot go to external testers. Verify invited access, account switching, withdrawal, photo selection and both Story drafts on a device before offering a subsequent build to students.

## Student copy for review

**Before connecting.** Joining is optional. Written saves the information you connect and your pasted Personality reply in your account using Supabase in the United States. Some connections also save copies of source records. Saving happens before you decide about AI analysis. Review the information on each connection screen and leave out anything you do not want to share. Avoid other people’s private information.

**Build 92 and builds without optional questions.** Choose up to 25 still images per selection and tap Upload. Written saves smaller JPEG copies, up to 1 MB each. The upload may include dates, favorite status, image dimensions and type. For photos with location information, Written can use Apple’s location and map services to estimate the neighborhood, nearby venues and distances. A new selection does not erase earlier uploads. Photos still uploading when you approve a full profile are left out of that analysis.

**Optional Photos review in development.** Shuffle the whole accessible library on your iPhone or choose up to 25 stills manually. Hidden photos are excluded. Connecting saves the count and a random selection reference. If you approve questions, the phone checks images in random order until it reaches the end or 30 seconds elapse. Only usable results completed in time contribute to label counts. Written sends the counts to Amazon Bedrock in the United States. Questions take additional time to prepare.

Image uploads are optional for shuffled review and start only after confirmation. For the separate full profile you can upload up to 9,975 images from the same shuffle or the photos you chose manually. Written saves smaller JPEGs up to 400 KB each. The same date, favorite, image and location details may be included. Uploads can pause when you leave Written. Only photos uploaded and still visible when you approve the full review qualify for it.

**Before analysis.** Review the connections listed in Grow. If you choose Allow this analysis, Written uses Amazon Bedrock in the United States to process your saved reply, records from the listed connections, previous confirmations and eligible photos. AI can read text in pictures, including screenshots. It prepares Memories and questions and may suggest a hometown. Check the results and correct mistakes. Choose Not now to keep your connections without starting analysis.

**Stopping and removing data.** Permission to analyze this import lasts up to two hours. That limit applies to processing. Saved files may remain afterward. Use Stop analysis in Grow to withdraw a pending request. A request already sent cannot be recalled. Use Disconnect all to remove imported records and start file cleanup. For help, contact [Written support](mailto:hello@written-stl.com).

**If enabled.** Custom art uses OpenAI separately. City stamps use a place name and can be reused for the same city. A pet painting uses the eligible photo or description you approve. Opening an Instagram draft passes your design to Instagram. You choose whether to publish. The campus notebook is digital only.

## What the source list means

The [client](../Written/Services/CampusProfile.swift) and [database](../aws/campus/profile/admission.sql) recognize the following identifiers under `campus-profile-us-v1`. The server requires the exact connected set apart from the user profile record. Each route must separately allow every requested source. Technical support does not grant permission. Only approve documented sources for each cohort.

| Group | Identifiers | Release check |
| --- | --- | --- |
| Personality | `chatgpt` | The pasted ChatGPT, Claude or Gemini reply uses one storage identifier. Verify provider attribution. |
| Calendar | `apple_calendar`, `google_calendar`, `outlook_calendar` | Check titles, times, notes, locations and synced calendars. Review third-party fields before upload. |
| Media | `apple_music`, `music_library`, `apple_podcasts`, `youtube`, `crunchyroll`, `prime_video` | Apple Music can add the device music library. Review both permissions and which activity records each provider allows. |
| Lifestyle | `amazon`, `photos` | Explain order history and the photo controls separately. Verify zero photos, limited access and iCloud retries. |
| Interests and games | `duolingo`, `steam`, `twitch` | Review activity, progress, libraries and follows before including them. |
| Pets | `chewy`, `petco` | Check eligibility separately from retailer purchases. Use Chewy for the fresh pet test. |
| Hidden in new student connections | `netflix`, `petsmart`, `twitter` | Test restored accounts and outstanding uploads from earlier builds. Keep new connections off. |
| Excluded from student analysis | `health`, `location` | Exclude from server route grants. Check both new and restored accounts. Photo place labels need separate review. |

## What the student client enforces

- [Connection review](../Written/Services/CampusEnrollment.swift) covers 14 ordinary source types before device and provider filtering. The [picker](../Written/Views/CampusProfileControl.swift) shows the records, storage provider and country, optional login storage where applicable, and a separate analysis choice. **Back** abandons the selection. **Connect and save** rechecks the account and current availability. Grow checks the account again when the sheet closes. Unknown identifiers cannot proceed.
- The [reply sheet](../Written/Views/ChatGPTImportSheet.swift) and [photo picker](../Written/Views/CampusPhotoSheet.swift) have separate save actions. The [app shell](../Written/Views/AppShell.swift) excludes automatic Duolingo and streaming refresh and the old Safari import on return. Previously requested transfers can resume.
- Review lists the actual import scope, including any previously connected sources. A changed scope closes the sheet. **Not now** does not submit a request. **Stop analysis** withdraws a pending request and can be retried after reconnecting. The analysis receipt covers one import and its source set.
- A fresh status probe checks the account’s invitation. It grants no source permission and creates no job. The server separately enforces the source set at analysis admission. The pre-save notices do not create server-side per-source collection receipts. Before opening access, verify collection permissions and enforce approved source, processor, purpose, region and retention terms before transfer. The two-hour analysis window does not determine file retention.

## Release decisions and verification

- **Before collection.** The student client checks invitation status when connecting and rechecks before uploads. [Saving a reply](../Written/ViewModels/DistillViewModel.swift) and [uploading photos](../Written/Views/CampusPhotoSheet.swift) precede [analysis consent](../Written/Views/CampusProfileControl.swift). Confirm source-specific permission and server enforcement for each connection. Test [archive retries](../Written/Services/RawArchive.swift) after upgrade, sign-out and withdrawal with staged files. Student builds skip old internal activity files and [Health retries](../Written/Services/SyncService.swift). The legacy API and Supabase archives use different paths.
- **Declining sources.** [Grow](../Written/Views/GrowProfileView.swift) now offers a direct path to Personality for students without requiring other branches. The student build omits [automatic location](../Written/Views/HomeView.swift), [manual pinning](../Written/Views/DashboardView.swift) and the matching radius prompt. Hometown and place labels from selected photos are separate. Verify that a fresh invited account can finish with text alone on the signed candidate and that older records cannot accidentally expand its scope.
- **Audience.** The student build skips [automatic discovery card publication](../Written/ViewModels/DistillViewModel.swift). This leaves old cards and [social navigation](../Written/Views/AppShell.swift) unchanged. Decide whether social features are offered under 8f. [Discovery cards](../Written/Services/DiscoveryCardService.swift) can include interests, display name, age, district and profile photo paths. Verify reading and writing from a second account and confirm the visibility choice before publication.
- **Before publication.** Approve retention and deletion intervals for source copies, [photo locations](../Written/Services/PhotoPlaces.swift), generated results, provider requests and backups. Confirm provider settings, training exclusions, contact ownership and any separate art choices. Add the verified terms to the notice, [website](../web/en-us/privacy/index.html), store disclosures and [release plan](CAMPUS-AWS.md). The website currently describes server photo copies for internal testers and describes OpenAI for profile assistance. Neither describes this student path completely.

## Offline verification

- `python3 -B -m unittest tools.test_campus_sources` compares the inventory, transfer notices, exclusions and invitation checks with the app and SQL contracts.
- [Swift and SQL tests](../tools/test_campus_profile.sh) run in both student and internal modes with `--sql` and a local PGlite installation. They cover the 14 source choices, account changes, stale or unavailable choices, the text-only import, photo cutoff, retries and stop persistence.
- During a [worker change](../aws/campus/profile/warm_pool.sql), a new event needs both a dispatcher heartbeat and a ready worker before the server accepts a request. The student sees temporary unavailability until then. The previous event’s readiness cannot authorize a new import. Closing processing does not erase saved records.
- [Admission tests](../aws/campus/profile/test_admission.py) use synthetic identities and a disposable database. They exercise missing, active, paused and expired invitations, disallowed and incomplete scopes, cross-account denial, withdrawal before admission and revocation during provider work. The [isolated hosted exercise](../aws/campus/recovery/hosted-verified.json) also denied foreign status reads, rejected anonymous download and kept deletion and withdrawal out of the restored inventory. It used synthetic identities. Real account sign-in, the deployed broker, provider terms and physical-device access still need verification.
