# Written 1.0.1 — App Privacy answers (App Store Connect)

To be entered in App Store Connect → Written → **App Privacy**. Builds on 1.0's
answers (`docs/APP-STORE-1.0.md` §4) for what build 62 (1.0.1) collects.

**App Privacy is app-wide, not per version**: publishing these changes the
label on the live 1.0 listing at once. Declaring data 1.0 does not yet send is
harmless; under-declaring for 1.0.1 is what App Review flags.

**Every type: linked to the user · not used for tracking.** Purposes per row.
Must agree with `Written/PrivacyInfo.xcprivacy` and `web/en-us/privacy/`.

## Data collected

| App Store category → type | Purposes | What it is (1.0.1) | Change from 1.0 |
|---|---|---|---|
| Contact Info → Name | App Functionality | first name; name from Apple/Google sign-in | — |
| Contact Info → Email Address | App Functionality | Apple/Google sign-in | — |
| Contact Info → Phone Number | App Functionality | phone sign-in | — |
| Contacts | App Functionality | names imported for "people you know can't see you" | — |
| User Content → Photos or Videos | App Functionality, **Analytics** | profile photos, chat attachments; **internal testers only**: reduced-size copies of recent Apple Photos for the team's analysis | **purpose + description** |
| User Content → Audio Data | App Functionality | voice messages | — |
| User Content → Emails or Text Messages | App Functionality | in-app chat | — |
| Identifiers → User ID | App Functionality | account id; **Steam ID, Twitch user id, Xbox gamertag/XUID** | **description** |
| Location → Coarse Location | App Functionality | district; general areas photos were taken in, never coordinates | description |
| **Location → Precise Location** | **Analytics** | **internal testers only**: the nearest named venue (restaurant, park…) to where each uploaded photo was taken; no coordinates stored | **new — was "No"** |
| Health & Fitness → Fitness | App Functionality, **Analytics** | workouts, steps, activity totals from Apple Health | **purpose** |
| **Purchases → Purchase History** | App Functionality, Analytics | **Amazon, Chewy, PetSmart and Petco products bought; games owned on Steam and PlayStation** | **new — was "No"** |
| **Browsing History** | App Functionality, Analytics | **Netflix, Crunchyroll, Disney+, Hulu, Prime Video and HBO Max viewing history; Reddit communities, votes and saves; Quora topics followed; YouTube liked videos, subscriptions and playlists; Twitch follows** | **new — was "No"** |
| **User Content → Other User Content** | App Functionality | **Reddit posts and comments, Quora questions and answers the person wrote** | **new** |
| Usage Data → Other Usage Data | App Functionality | likes, strikes, saved profiles | — |
| Other Data → Other Data Types | App Functionality, **Analytics** | date of birth, gender, music library, podcasts, calendar events; **games played (Xbox, Steam, PlayStation, Twitch categories), pets, photo labels and totals, album names; Duolingo courses, XP and streaks** | **purpose + description** |
| Sensitive Info | App Functionality | who you would like to meet — with gender, indicates sexual orientation | — |

**Why Analytics:** distilled data is pooled for the team's analysis during
internal testing (`tools/export_pool.py`) and feeds the ontology and model
work. "App Functionality" alone would understate that.

## Not collected — answer "No"

- **Financial Info** — Amazon, Chewy and PetSmart payment details are filtered out on
  the phone, twice, and never read.
- **Search History** — nothing searched is read.
- **Diagnostics** — no crash or analytics SDK.
- **Health** (clinical) — Apple Health biological sex never leaves the phone.
- **Credentials are not "collected"**: the Netflix, Crunchyroll, Chewy,
  PetSmart, Petco, PlayStation, Amazon, Disney+, Hulu, Prime Video, HBO Max, Reddit and Quora logins stay in the phone's Keychain and never reach
  Written's servers.

## Before publishing

1. Enter the rows above, then **Publish** on the App Privacy page.
2. Answer the per-type questions: *linked to identity* — Yes; *used for
   tracking* — No; purposes as listed.
3. The manifest in build 62 predates this sheet; build 63 carries the matching
   `PrivacyInfo.xcprivacy` (Purchase History, Browsing History, Analytics).
