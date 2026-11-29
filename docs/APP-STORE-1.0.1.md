# Written 1.0.1 — App Store launch plan

1.0 (build 58) is live; build 62 (1.0.1) is in TestFlight. This is what stands
between 1.0.1 and the public App Store. The App Privacy answers are in
`docs/APP-STORE-1.0.1-PRIVACY.md`; the listing copy carried over from 1.0 is in
`docs/APP-STORE-1.0.md`.

## 1. Decisions (owner, 2026-11-29)

**1a: purge left off.** **1b: submit as is** — all connections, the 5.2.2
risk accepted. **Build 65** (2026-11-29) is the submission: Interests
(Reddit, Quora, Duolingo), X hidden, Apple Music in Media, connections that
carry on when the app is left (iOS 26 continued processing; a background
upload queue for the testers' photo copies), and photo place names for
testers — hence **Precise Location** in the manifest and the App Privacy
answers.

### 1a. Spotify's purge (CLAUDE.md: "both edits must be reversed")

Spotify is already out of `Modality.sources` and `semanticIngestionSources`.
The second edit — `AppShell`'s `.task { viewModel.purgeArchivedSources() }` —
is still commented out. **Restoring it deletes each account's Spotify rows from
`distilled_records` and `source_connections` on that person's next launch**:
~3,640 rows from the collaborators who gave them for training.

- **Restore it** — what CLAUDE.md prescribes for launch; the training rows go.
- **Leave it off** — no new Spotify rows can arrive (the source is hidden), the
  existing rows stay, and the line is restored after a training export.

### 1b. The kept-login sources and App Review 5.2.2

Guideline 5.2.2: an app that "uses, accesses … or displays content from a
third-party service" must be "specifically permitted to do so under the
service's terms of use", with authorisation on request. These sources sign in
on the service's page and read it automatically, which their terms forbid:

Netflix, Crunchyroll, Disney+, Hulu, Prime Video, HBO Max · Amazon · PlayStation
· Chewy, PetSmart, Petco

- **Archive them for the public build** (`ARCHIVED-` one line each, as with
  Safari) — the submission carries only API sources: Apple Music, Podcasts,
  YouTube, the three calendars, Health, Photos, Steam, Xbox, Twitch.
  Pets would be empty; Media keeps Podcasts and YouTube.
- **Submit as is** — the owner's accepted risk; expect a 5.2.2 rejection and
  possibly questions under 5.1.1 about stored third-party passwords.

## 2. Ready now

- **Build:** bump `CURRENT_PROJECT_VERSION` 62 → 63 (8 of 8) once 1a/1b are
  decided — build 62 predates the manifest that matches the App Privacy label.
- **Verify the archive:** iOS 26+ SDK (`DTSDKName`), `MinimumOSVersion` 16.0
  on the app and `NotificationService`, entitlements (HealthKit, Sign in with
  Apple, communication notifications), no `LSApplicationQueriesSchemes`.
- **CI:** green on `7042a94`; `tools/ci/check_before_push.sh` passes.
- **Privacy policy:** current in the repo; **`wrangler deploy` owed** for the
  Petco and video-service entries (whatever 1b decides, the policy must match
  the build that ships).

## 3. App Store Connect, in order

1. **App Privacy** — enter `docs/APP-STORE-1.0.1-PRIVACY.md`, Publish.
2. **New version 1.0.1** — attach build 65; "What's New" below.
3. **App Review information** — demo account as for 1.0 (the test phone
   number, ten national digits, `SMS_TEST_OTP` not expired); Notes below.
4. **Submit for review.** Phased release recommended.

### What's New (4000)

> Your garden grows in more directions.
>
> • Games: connect Steam, Xbox, PlayStation and Twitch.
> • Media: Netflix, Crunchyroll, Disney+, Hulu, Prime Video and HBO Max join
>   YouTube and Podcasts — including your ratings and watchlists.
> • Lifestyle: Apple Photos shows the life you actually live — the places,
>   pets and pastimes in your pictures, analysed on your phone — and Amazon
>   adds what you shop for.
> • Interests: Reddit, Quora and Duolingo show what you're curious about —
>   your communities, the topics you follow and the languages you're learning.
> • Pets: Chewy, PetSmart and Petco bring your pets into your profile.
>
> Signing in to a service happens on that service's own page, and any login
> Written keeps for weekly refreshes stays encrypted on your phone.
> Connections keep going if you leave the app — on iOS 26, with progress on
> your Lock Screen. Memories lists every app you've connected, and the garden
> keeps up however many you add.

### Review Notes

> Sign-up is by phone number only. Use the demo account above and tap "Create
> account" — Sign in with Apple and Google sign in to existing accounts only.
> Connections are optional and each is one tap on the provider's own sheet.
> Apple Photos is analysed on the device; only summaries are stored.
> Duolingo asks only for a public username, shows the profile for the user to
> confirm, and needs no password.
> Background tasks: a connection the user starts on screen continues as a
> BGContinuedProcessingTask (iOS 26) with system-visible progress; it is never
> started automatically. A background URLSession sends photo copies for
> internal testers only (development-team accounts).
> Streaming, shopping, PlayStation, Reddit and Quora connections sign in on the service's own
> web page inside the app; the login is stored only in the device Keychain
> (this-device-only) for a weekly refresh, is never sent to our servers, and is
> deleted on disconnect or sign-out.

## 4. After approval

- Remove the demo phone number (or let `SMS_TEST_OTP_VALID_UNTIL` lapse).
- Expire builds 62–64 in TestFlight once 65 is live.
