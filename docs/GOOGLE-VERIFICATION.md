# Google OAuth verification — submission pack

## Optional AI processing, 16 December 2026

The [published advance notice](https://written-stl.com/en-us/privacy/#optional-ai)
describes optional OpenAI processing for a person's own private draft. Existing
OAuth connections and internal import markers do not authorize that transfer.
The approved scopes are unchanged. The submission quoted below describes the
earlier Supabase-only flow. Do not reuse it as a current declaration.

Internal testers may give explicit permission for a private evaluation directly
to the team. The internal operator can prepare all active evidence together
without an additional setting or processor offer. Preparing a local packet does
not contact an AI provider. This is separate from the optional live API feature.

For a change-of-use review, show the actual disclosure, what happens
when the person declines, the exact fields and retention period offered,
the private output, and how to withdraw. Verify the processor arrangement
and any applicable Google or YouTube approvals before enabling that source.
The topic tagging flags are independent of external processing permission.
No updated submission or additional YouTube authorization is recorded here.

Suggested wording for the updated description once the feature is available

> Written uses Google Calendar and YouTube only for the account holder's
> private profile. Supabase hosts the imports. Where permitted, people can
> opt in to having OpenAI process selected events or YouTube activity for
> their draft. The prompt describes the fields and retention period. Existing
> connections continue to work if the person declines. Written excludes
> Google credentials, does not sell this data or use it for ads or model
> training, and does not show Google-derived information to other users.

Paste-ready text for Google Cloud → Google Auth Platform (project
`phrasal-crowbar-502606-e7`, number 672788849005) → **Data access** and
**Verification centre**, plus the demo-video script.

Already in place (checked 2026-11-06): consent screen **In production** with
`openid email profile` only; Branding carries home
`https://written-stl.com/en-us/`, privacy `https://written-stl.com/en-us/privacy/`,
terms `https://written-stl.com/en-us/terms/`; `written-stl.com` is an authorised
domain and a verified **Domain** property in Search Console under the
project-owner account. Disconnect all tested against a real Google account.

**APPROVED 2026-11-26** — Google's Third Party Data Safety Team approved
project 672788849005 (phrasal-crowbar-502606-e7) for
`calendar.events.owned.readonly` and `youtube.readonly`. Any new scope or any
change to the consent screen configuration needs a new verification request.
Next: §5 below.

**Submitted 2026-11-07.** Branding verified and published; data access "under
review". Demo video: https://www.youtube.com/watch?v=H6ZiTPYYTuE (Unlisted).
The console has one shared 1000-char justification box (used a condensed
version of §2); `calendar.calendarlist.readonly` is classed non-sensitive.

**2026-11-09 — Google asked for a new video** (full per-scope functionality,
least privilege, test credentials without phone verification). Response:
calendar events scope narrowed to `calendar.events.owned.readonly` (owned
calendars only; shared/subscribed calendars are named, never opened).

**2026-11-22 — reviewer test access:** external TestFlight build 1.0.1 (59),
built with `REVIEW_BUILD` (`tools/archive_review_build.sh`; signs itself in as
the shared test account, Explore/Chat/Delete account hidden). Group "Google
review", public link https://testflight.apple.com/join/UPUzGy8p (beta review
**approved 2026-11-24**). New demo video (answers 2026-11-09, unlisted, with
English subtitles): https://youtu.be/9vNSxQxgbHI. **2026-11-24 console updated**
(Data access → Save → "update your verification request" → Confirm): video
field now 9vNSxQxgbHI, shared justification rewritten trips-first (983/1000,
names all three Google scopes, no ticketing claim). Sensitive scopes listed:
calendar.events.owned.readonly, youtube.readonly; calendar.events.readonly is
gone. Data access status: under review. The project also holds a web client
"Supabase server-side auth" (…-eham…) not shown in the video; the console says
the video must include all clients, so the reply explains it. Never release
build 59 to the App Store; expire the test number and remove the build after
approval.

---

## 1. Scopes to add (Data access → Add or remove scopes → paste manually)

```
https://www.googleapis.com/auth/youtube.readonly
https://www.googleapis.com/auth/calendar.calendarlist.readonly
https://www.googleapis.com/auth/calendar.events.owned.readonly
```

The YouTube Data API v3 and Google Calendar API must be **enabled** in the
project or the scopes will not list.

## 2. Scope justifications (one box per scope)

### youtube.readonly

> Written is a dating app for St. Louis. A user may optionally connect YouTube
> so Written can build that user's own interest profile, which they see on the
> in-app Memories page. We call subscriptions.list, videos.list (myRating=like),
> playlists.list, playlistItems.list and channels.list (topicDetails,
> statistics) to read the channels the user subscribes to, the videos they have
> liked and the playlists they created. The subject of each item is taken only
> from the labels YouTube returns (topicCategories, categoryId, uploader tags);
> we do not infer categories ourselves. Nothing read from YouTube is ever shown
> to another user. Titles and channel names are deleted after 30 days by a daily
> job, and Settings → Disconnect all deletes everything read from YouTube and
> revokes the token. youtube.readonly is the narrowest scope that exposes a
> user's subscriptions, likes and own playlists; no write access is requested.

### calendar.calendarlist.readonly

> Used only to list the names of the user's calendars, before any event is
> read, so that birthday and public-holiday calendars can be recognised and
> skipped without being opened. This lets us avoid the broader
> calendar.readonly scope: the user grants the list, we skip what we have no
> business reading, and only then read events from the remaining calendars
> under calendar.events.owned.readonly. Calendar names and whether each is primary are
> stored with the user's account and removed by Disconnect all or account
> deletion.

### calendar.events.owned.readonly

> Google Calendar is an optional source. Ticketing services (Eventbrite,
> Ticketmaster, Dice) write bookings straight into the user's calendar, so the
> events a person paid to attend are the strongest signal of what they actually
> do. We read title, start/end, location, organiser and booking URL for events
> in the calendars not skipped above, one row per recurring series. The
> organiser and URL are what distinguish a bought ticket from a personal note.
> Events are used only to build the user's own profile; event details are never
> shown to other users. Read-only; we never create, edit or delete events.
> Google Calendar is offered only when the iPhone has no Google account in iOS
> Settings (otherwise the same events arrive through Apple's EventKit).

### How the app uses the data (the "explain your use" box)

> Written is an iOS dating app (App Store: "Written: Dating in STL"). Users sign
> up with their phone number and may then connect apps they already use —
> Apple Music, Apple Podcasts, Apple Health, calendars and, optionally, YouTube
> and Google Calendar — with one tap each. Written reads what each source
> exposes and turns it into the user's own interest profile, shown to them on
> the Memories page, where they can strike off anything that is wrong. Google
> user data is used only to provide that feature to that user, is never sold,
> never used for advertising and never transferred except to our own hosting
> (Supabase, US). Our use complies with the Google API Services User Data
> Policy, including the Limited Use requirements, as stated in our privacy
> policy.

## 3. Demo video — shot list v2 (2026-11-22, answers the 2026-11-09 email)

One continuous take on the iPhone, staging build (Debug / TestFlight — the
App Store build does not request these scopes). Each segment answers one line
of Google's email; captions on screen carry the "why not narrower" lines.

**Before recording**
- Do one rehearsal connect of both sources; owner files the data (one-off
  scripts) so Memories already holds the YouTube interests, trips and a ticket
  card. Then remove Written at myaccount.google.com/connections (not
  Disconnect all) so the real consent screen appears in the take.
- No booked event (owner, 2026-11-22): the calendar segment shows flights
  becoming trips. Gmail-created flight events have the user as organiser, so
  they are not `booked=1`. The reply's calendar justification must lead with
  trips, not ticketing services, to match the video.
- Console → Data access lists `calendar.events.owned.readonly`, not
  `calendar.events.readonly` (the email still names the old one).

| # | Shot | Answers |
|---|------|---------|
| 1 | Launch Written; caption "Staging build — these scopes are not requested in the App Store release." Safari → privacy page → "Google user data, scope by scope". | Live-app note |
| 2 | Media → YouTube → account chooser (tap URL bar: `client_id=672788849005-…`) → consent "View your YouTube account" (pause) → Allow. | Scope shown |
| 3 | Settings → Connected accounts → **Read from Google**: Subscriptions, Liked videos, Your playlists. Caption: "subscriptions.list · videos.list (myRating=like) · playlists.list — read only." | Full functionality |
| 4 | Memories → interests from YouTube's own topic labels. Caption: "youtube.readonly is the only scope that exposes a user's own subscriptions, likes and playlists; an API key sees only public data. No write scope." | Least privilege |
| 5 | Events → Google Calendar → consent showing **both** calendar permissions (pause on each) → Allow. | Scope shown |
| 6 | Read from Google → Calendars: owned = "Yours — events read", shared/holiday = "Not yours — name only, never opened". Caption: "calendar.calendarlist.readonly: names only, so only calendars you own are opened." | Least privilege |
| 7 | Read from Google → Events: the flights and the test, as read. Caption: "calendar.events.owned.readonly: only calendars you own. Free/busy has no title or place, which recognising a trip needs." | Full functionality + why not narrower |
| 8 | Memories → "Trip to Hong Kong", "Trip to St. Louis" built from the flights. Then own profile preview: no Google content. Caption: "Used only for your own profile; never shown to other users." | Full functionality |
| 9 | Caption: "Read-only — Written never creates, edits or deletes anything in Google." Open Google Calendar to show the event unchanged. | Source account impact |
| 10 | Settings → Disconnect all → confirm → Safari myaccount.google.com/connections: Written gone. | Revocation / deletion |
| 11 | End card: "Written — read-only, least-privilege, own profile only." | — |

Narration says "my profile built from these sources" — Memories processing
is not live (the AWS ingestion is gone); "Read from Google" is the live proof.

## 4. Submit

Verification centre → **Prepare for verification** → confirm branding → paste
the justifications above → video URL → submit. Expect an email to
the developer-contact address within a few days; replies go in the same thread.
Typical total: 1–4 weeks.

**Authorised domain `fwnezkbesjoazlpaflbq.supabase.co`:** it is there because
the "Supabase server-side auth" web client lists a supabase.co redirect URI.
If verification asks for ownership of it, reply that it is our backend provider's
callback host (Supabase) and offer to remove it — the iOS app signs in with the
iOS client and `grant_type=id_token`, so the web client's redirect is not used
by the shipped app.

## 5. After approval

1. Re-run Section 3's step 3 on a Release build to confirm no "unverified app"
   screen.
2. **YouTube API quota / compliance audit** — the "YouTube API Services —
   Audit and Quota Extension Form". **Deferred (owner, 2026-11-26)**: the form
   is required only to request more than the default 10,000 units/day or when
   YouTube asks for a re-audit. One distillation costs ~15–40 units (worst case
   ~200: 10 pages each of subscriptions, their channels and likes, plus 15
   playlists × 10 pages), once per connection, never polled — so the default
   covers roughly 50–250+ new connections a day. **File when daily YouTube
   usage passes about half the quota** (Cloud console → APIs & Services →
   YouTube Data API v3 → Quotas). It also needs the legal name and address,
   organisation type and monetisation, an architecture diagram, user-flow
   diagrams and evidence screenshots; the attestations are the owner's to
   tick. Be ready for: III.E.4 (derived data — we
   read YouTube's labels, never classify), III.E.3.b (never shown to others),
   30-day retention, 7-day in-app revocation. Do **not** apply for the Content
   Categorization amendment in the same form unless the ontology stage is
   ready to use it.
3. ~~Release build~~ — **done 2026-11-26:** `Modality.swift` returns
   `"youtube"` and `"google_calendar"` in every build. **Build 61** (1.0.1) is the one to
   ship: build 60 was uploaded carrying the uncommitted logo edit and must be
   expired in App Store Connect, never submitted.
