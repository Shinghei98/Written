# What happens next: the dyad, and the distillation it is waiting on

**Written 2026-08-14. Every number below was measured on that date rather than
remembered.** Delete a section when it stops being true — this file is a plan,
not a record, and the record is `semantic/JOURNAL.md` and `git log -p`.

## Apple Photos: the policy allows server analysis; the app does not do it yet (2026-11-28)

The privacy policy, the permission prompt and `PrivacyInfo.xcprivacy` now say a
photo **may** be sent to our own servers for in-house computer vision and is
deleted straight after. **The app still analyses on the phone only**
(`PhotosDistiller`, Vision) and uploads nothing but summaries — so today the
policy promises less than it permits, which is the safe direction. Owed before
the upload path ships:

- **The server**: where the in-house model runs (AWS, never RIS), an upload
  that is processed in memory and deleted on completion, and a check that no
  copy survives — storage, logs, backups, crash dumps.
- **Nature and location in the summary**: captured vs saved vs screenshot is
  not yet separated (screenshots are counted; camera-taken vs saved is not),
  and locations are still only a count of distinct places, not general areas.
- **App Store privacy answers** in App Store Connect must match before
  release: Photos or Videos, linked, App Functionality.

## The careers pages are built, not yet deployed (2026-10-13)

`/en-us/careers/` and `/en-us/careers/apply/` exist in the tree, the home
page's "Join us" button and the footer's "Openings" link both now point at
`/en-us/careers/` instead of the disabled button and the `#hiring` anchor, and
`job_applications` plus a `job-application-resumes` bucket are in migration
`0484`. **None of that is live yet:**

- **`supabase db push` has not been run.** Until `0484` is applied, the apply
  page's two fetches (resume upload, then row insert) both 404, and the form
  shows its generic "something went wrong" error on every submission.
- **The site has not been redeployed.** `npx wrangler deploy` (or Workers &
  Pages → Connect to Git, on a push to `main`) needs to run before
  written-stl.com serves any of this — verify against a live page afterward,
  per the standing trap above about trusting wrangler's success line alone.
- **No anti-spam sits in front of the anon insert/upload policies.** Unlike
  phone verification, which has Twilio's geo allowlist and an hourly rate
  limit, a caller holding the public anon key can POST to
  `job_applications` or upload to the resume bucket with nothing to slow them
  down beyond the 10 MB file cap. Cloudflare Turnstile in front of the submit
  button is the natural fix if this is abused; not built, because it was not
  asked for.
- **Nobody has wired up a way to read these back beyond the Supabase
  dashboard.** Table Editor and the Storage browser, both against
  `service_role`, are enough for the first applicants; a reviewer tool (in the
  shape of `tools/seed_synthetic.py`) is only worth building once there is
  something to triage.

Delete this section once `0484` has been pushed, the site has been redeployed,
and one real submission has been read back from the dashboard.

## AWS is not running (2026-08-24)

**Access ended at free-tier expiry on 2026-08-22, mid-repair** (`346fc85`'s
note; the owner's direction is not to recharge it for now). CLAUDE.md says
whether AWS is running is a status and lives here — this is that line, and it
was missing for two days. Consequences, all observed in the database:

- **No worker job has been claimed since 2026-08-21.** Jobs queue and sit —
  17 across all types as of the 24th, including one `process_mint_requests`.
- The keep→mint route is therefore paused: a keep files its request and
  nothing drains it until the worker runs again, anywhere.
- The measurement lane is RIS (`docs/RIS-DEPLOYMENT.md`); the AWS lane stays
  in the tree and stays correct, per CLAUDE.md's standing entry.

Delete this section when the account is recharged and a worker invocation has
been observed claiming a job.

## The song route: what still resolves nobody (2026-09-09)

0482 resolves a performer credit by one route (label, dictionary
promotion, reversed name order, then the recording's ISRCs) and mints the
streaming lane's unresolved credits as creators; the song mint runs under
it. Still owed: (1) the title route with performer context in the
resolver, for rows that carry no ISRC (the device library: 320 of David's
rows) — strip the decoration, then among same-titled songs pick the one
whose `performed_by` names a performer already resolved on the row;
(2) run `mint_performers_from_provider_credits()` and then
`mint_songs_in_performer_context()` from the debounced `mint_vocabulary`
job after each distillation, so new performers and songs mint without a
migration; (3) the Apple lane's unresolved credits — measured after 0482: 99 rows
under 56 names, against 1,047 resolved (the device library resolves every
row, the streaming lane all but 23) — mostly the catalogue's own curator
credits ("Apple Music K-Pop", "Apple Music for Shing Hei", 29 rows) and
"Various Artists" (12), which are placeholders to refuse, and a handful of
Cantopop acts the catalogue fetch never returned (Terence Lam, Pakho Chau,
AGA); the same mint could run over the Apple lane once the curator
credits are on the placeholder list; (4) joint credits
that stand as creators (`creator:lisa_feat_felix_of_stray_kids`, minted
before the featured-credit strip) should fold into their lead, in 0468's
shape; (5) one act under two spellings with no ISRC bridging them
(a catalogue romanisation beside a native-script credit) stands twice
until a fold names the bridge. Delete an entry when it stands.

## Two kept titles stand as creators (2026-09-08)

Loki and Lucifer are on David's page as kind `creator`: kept terms minted
off a "character" answer the grammar no longer admits. Nothing derived can
retype them — the category pass answers empty (correct), the v25 model
still calls a bare title a person, and the Wikidata bridge (0479) refuses
them as ambiguous and in any case never retypes a creator by name, because
the dry run named FIFTY FIFTY, Irene and Oh My Girl as films that way. The
routes left: David edits the kept term's family (`api.edit_calibration_item`
takes one) or strikes it; or a corpus emits the series and its own works
point in. Delete this section when neither is a creator.

## v25 ran and was not emitted (2026-09-08)

Same 5,248 rows as v24, under mention_extract_v8 / qwen_extractor_v25:
4,815 accepted, zero roots to repair (v24 needed 2,721), 263 duplicate
franchises screened, but no category the page needed — Loki still a
person, and 73 fewer rows accepted on surface offsets. Its results are in
`out/ris/v25_results_*.jsonl`; the contract of record stays v25 because
it is strictly better on roots. The next corpus that enters the dictionary
should be extracted under v25 or later, never v24 again.

## The queue consumer: built, awaiting install (2026-08-26)

The producers were never broken — ingestion enqueues on finalize, and since
`0396` every ontology publish enqueues too. The consumer went with AWS, which
is why Timi's hourglass sat 12 hours on a queued `recompute_user`. The
replacement is `tools/run_worker_queue.py` (claims queued `recompute_user`
jobs with `for update skip locked`, one stage run per user per pass, backoff
to `dead` after 5 attempts) scheduled by
`tools/com.written.worker-queue.plist` every 10 minutes on the owner's Mac.
**Status: code committed, not yet installed** — installation needs the DSN in
`~/.written/env` (mode 600, outside the repo), which only the owner can
place; the install commands are in the plist's header comment. The pg_cron
armers stay unscheduled *by design* — re-arming them without a consumer is
exactly `0363`'s bug. Delete this section when a queue drain has been
observed in `~/.written/worker-queue.log`.

## Where things actually stand

| | David | Timi | Demo |
|---|---|---|---|
| live assertions | **99** | **0** | 66 |
| observations | 6,311 | 944 | 2,085 |
| sources in the vault | apple_calendar, apple_music, google_calendar, music_library, outlook_calendar, spotify, youtube | apple_calendar, google_calendar, youtube | apple_calendar, apple_music, google_calendar, music_library, youtube |
| last ingestion run | 2026-08-14, `ios-1.0+49` | 2026-08-13 | 2026-08-12 |

The only authorised pair in the system is **David–Timi**: she liked him on
2026-08-14, he accepted, and `public.conversations` went from zero rows to one.
That match is the expensive part and it already exists.

The one dyad run so far is `stale`, `general_social`, **0 alignment pairs** —
correct rather than broken, because Timi has no assertions to align.

## 1. Waiting on one tap

**Timi has not installed 49.** Her newest run is the 13th and carries no
`spotify`, which is the whole reason her page is empty: `dualWriteToVault` gates
on `AppConfig.semanticIngestionSources`, Spotify entered that set at `a3a4c9c`
on 2026-08-13, and her binary predates it. Her 593 Spotify rows are safe in
`public.distilled_records` — append-only — but they have never reached the
vault.

**She has installed 50 and tapped, and the vault still received nothing.**
Measured 2026-08-14 17:00: she distilled Spotify at **16:53:45** — the legacy
path recorded it (`source_connections.spotify.last_distilled_at` moved, and
nothing appended, the 593 rows being unchanged) — and the vault has no
`spotify` ingestion run, no `raw_source_records`, and **944 observations,
unchanged**.

**The fact that narrows it: no ingestion run has ever been stamped
`ios-1.0+50`, by anybody.** `connector_version` is
`ios-<CFBundleShortVersionString>+<CFBundleVersion>`
(`SemanticIngestionService.swift:194`), the highest recorded is `+49` from
David at 15:04 on the 14th, and Timi's newest is `+47` from the 13th. So either
the binary is not 50, or a build-50 dual-write is failing before it reaches the
endpoint. `reportCoverage` is `#if DEBUG` print-only, so a refusal leaves no
server trace to read.

**The next move is one launch, not one tap.** A transiently failed batch
persists in `PendingEnvelopeStore` and `flush()` retries on the next launch. So
ask her to open the app and nothing else:

- an `ios-1.0+50` spotify run appears → it was transient and she is unblocked;
- nothing appears → the batch was refused permanently (a 4xx is dropped by
  design) or the binary is not 50, and the next thing needed is a console log
  from her device rather than another tap.

**`AppShell`'s `.task { viewModel.purgeArchivedSources() }` must stay commented
out** (`Views/AppShell.swift:209`). It is, and has been since `f63f338` on the
10th. Live, it wipes each Spotify distillation moments after it lands.

**Then confirm it landed**, which is now answerable from the database rather
than inferable:

```sql
select connector_version, source_code, started_at, status
from semantic_private.ingestion_runs
where user_id = '7046df73-…'
order by started_at desc limit 5;
```

Expect `ios-1.0+49` or later and `spotify`. Builds 47 and 48 were both
ambiguous — 47 named two different codebases and 48 never appeared in any
ingestion run nor in any commit — which is why 49 exists.

Then let the worker drain: the EventBridge rule `written-semantic-worker-drain`
fires every two minutes and is confirmed firing, so her assertions should appear
without anybody invoking a Lambda.

### The risk worth naming before it is measured

**944 observations and zero assertions is not only a Spotify problem.** Her
vault is calendar and YouTube, and neither can carry a claim alone: Calendar
promotes a handful (5 of 101 for David — the `excluded_unknown` majority is the
allowlist working), and YouTube may raise a concept's strength while never being
the only reason it crosses to another person
(`concept_has_non_video_witness`).

So Spotify is what should give her a first witness — and **whether her music
resolves at all is the open question.** The creator vocabulary was minted from
one Apple Music library, David's, and when her account was first measured the
resolver hit 3 of 152 uploader tags. If her taste overlaps his she will resolve
well; if it does not, she may gain few concepts and the dyad may still be thin.

**That is a finding either way**, and it is the other half of what `0134`
settled: *vocabulary was never the binding constraint, evidence was.* This tests
the sentence from the other end.

## 2. Testing the dyad

`produce_dyad` is worker-only and revoked from every client role, so it is run
from a migration's `DO` block — MCP cannot execute it and neither can the app.

```sql
select semantic_private.produce_dyad(
  'eb769605-…'::uuid,   -- viewer
  '7046df73-…'::uuid,   -- subject
  'icebreaker'
);
```

**What to check, in order:**

- the run reaches `succeeded` rather than `stale`, and writes alignment pairs;
- `explanation_path` names a bridge and a term on either side;
- David's assertion count stays at 99 — nothing else moved;
- **`specificity` × `information_value` puts a specific creator above a
  container.**

That last one is the real test and the reason to look at the numbers rather than
the count. A bridge on `genre:asian_music` is nearly free — anyone who likes
K-pop *or* J-pop *or* Cantopop shares it, and it scores 0.942 as a parent of four
genres it also scores alongside. **If a container outranks a named artist, the
provisional formulas in `0164` need replacing before a single frame is
rendered from them.**

### The three questions the spec left open

`semantic/docs/ICEBREAKER_FRAMES.md` is the full specification. Three decisions
in it are still unmade and all three want real pairs to decide against:

1. **What makes a bridge worth saying?** `information_value` is the column and
   nothing computes it. A bridge four people in five share is not a
   conversation.
2. **How far may a bridge sit from a term?** One `broader` hop is *"you both
   like anime"*; four reaches `hub:music`, which is true of everybody with a
   library. `graph_distance` is recorded and the cap is undecided.
3. **May both sides bridge on the same term?** The sentence shape assumes a
   difference, and identical terms are exactly the case the legacy path handled
   by collapsing — which is what made it dull.

**A fourth is not open and must be honoured:** a bridge is shown to the *other*
person, so III.E.3.b applies and `concept_has_non_video_witness` has to gate it,
the same rule `matching_terms` follows rather than the looser one Memories gets
as the owner's own page.

## 3. Then Phase 5 and Phase 6

- **Phase 5 — the frame builder.** Ingredients in SQL, language in Swift: the
  producer does set intersection and knows no English, and the renderer picks
  the verb. *"You both like Italy. Timi likes Italian food, ask her about it!"*
  Provisional until seen and **frozen once exposed** — a frame somebody has read
  is what they were told, and rewriting it later would make the record of a
  conversation disagree with the conversation.
- **Phase 6 — the cutover**, where the server-owned surfaces replace the legacy
  ones and `api.discover_profiles` comes out of the dark. **It is already out
  of it**: `discovery_profile_reads` was piloted to one account on 2026-08-13
  and enabled globally on **2026-08-14 19:30 UTC**, verified against
  `semantic_private.feature_flags` on 2026-08-23 with the kill switch down and
  the single per-user override also true, so the flag resolves true for every
  account. The RPC answers and the client is no longer falling back. **The
  asymmetry is still the safety property**: flag off falls back to the direct
  read, flag on and failing does not, because a fallback on error would quietly
  restore the unauthorised path. What remains of Phase 6 is retiring the legacy
  readers behind it, not turning the flag on.

## 4. The blocked decision, if she cannot install

Getting her rows into the vault without her device is `tools/snapshot_distillation.py`
for the reading half — committed and working — and then a way to write them,
which is blocked on **one decision rather than on code**.

Ingestion takes `user_id` only from a verified ES256 token carrying
`role: authenticated`, and **both accounts are phone-only**, so no token can be
minted for them (admin `generate_link` is email-only). The two ways in:

- **a second auth door on ingestion**, gated on `private.collaborators` — the
  shape `functions/push` already uses with `x-push-secret`; or
- **temporarily attaching an email** to the account.

The first is the one I would build, because it is reusable and the second is a
change to somebody's identity made for our convenience. **It has not been
decided and nothing should be built until it is.**

**This whole section is a symptom of the standing rule** (owner, 2026-08-14):
the team has consented to their data being used for training and **nobody
re-distils for us**. Four changes in two days were paid for by asking somebody
to open the app, and one of them silently did not work for a week. A change that
needs data re-projected is ours to solve server-side; *"ask them to distil
again"* is a bug report about us.

## 5. Two things that must not be forgotten at launch

Neither is next, and both are one line each, which is exactly why they are easy
to miss.

- **Spotify comes out of `AppConfig.semanticIngestionSources`.** It is live for
  the data-collection prototype only. IV.2.1.a forbids ingesting Spotify Content
  into any model and IV.2.5 closes the consent route explicitly — *"even if a
  user consents"* — so a collaborator's agreement can never make it available
  for training. Removing it is one line there; **deleting what was already
  captured is separate and deliberate.**
- **`AppShell`'s `.task { viewModel.purgeArchivedSources() }` is commented out**
  and must be restored in the same breath, or it wipes each Spotify
  distillation moments after it lands.

## 6. The mint runs, 2026-08-15

`0176`–`0179` are applied, the worker carries the `mint_vocabulary` handler, and
`APPLE_MUSIC_DEVELOPER_TOKEN` is set. **First successful mint: 599 identifiers
looked up, 285 creators minted, 78 linked, 4 refused, ontology `0.22.1`
published.** `ontology.external_entities` went from zero rows — it had never held
one — to 931.

**Provenance is being recorded and the skew is the launch plan's problem, not a
bug**: 773 identifiers were named by Spotify and 160 by Apple Music. `0178`
exists so that stays knowable; the plan of minting from Apple and only *reading
against* it with Spotify needs those 773 to be reachable another way, and today
they are not.

Three things that fell out of getting there, none of them fixed by the fact that
it now works:

- **`APPLE_MUSIC_DEVELOPER_TOKEN` expires 2027-02-11.** It is a static ES256 JWT
  minted from MusicKit key `AZ69CPT7DG` against team `947DHTL37S`. **An expired
  token raises, where a missing one declines** — by design, since silently not
  enriching is the failure this work removed — so expiry day is a day mint jobs
  start dying. Minting per invocation from the `.p8` in Secrets Manager, the way
  `DB_SECRET_ID` already works, removes the cliff and is a small change to
  `catalogue.py`.
- **`ComposerService.isrcsPerRequest` is 100 and Apple's cap on `filter[isrc]`
  is 25.** `tools/apple_catalog.py` had the same value, took a `40005` on every
  batch, and is fixed. The app asks the same filter on the same endpoint, so the
  composer pass is very likely taking the same 400 on every real library.
  **Unverified on device** and it needs a build to check.
- **`SemanticWorker` records the literal string `handler_error` and discards the
  exception** — right for a durable row that may hold no plaintext. `handler.py`
  already compensated for `recompute_user` with `_diagnostic`, which logs type,
  sqlstate, constraint name and the two messages that are safe to quote; the
  mint had no such wrapper and its failures read as nothing at all. It uses the
  same helper now. **The first version printed `traceback.format_exc()`**, which
  is what `_diagnostic`'s own comments forbid — a traceback carries the failing
  statement and psycopg quotes the offending value, and here that value is
  somebody's decrypted library.

### Hearthstone landed, after three walls

Confirmed 2026-08-15 on David's account: `Hearthstone`, `work`, eligible, from
Kripparrian's channel keywords — `memories` open, `matching`/`bio`/`icebreaker`
shut. Build 52 was necessary and, on its own, insufficient; three separate
things stood behind it, each hiding the next.

- **`0182` — a veto cost the whole run.** `guard_youtube_assertion_evidence`
  raised on a YouTube-witnessed assertion holding `can_select` on a shared
  surface, aborting the transaction and freezing every assertion the account
  had. It shuts the permission instead now, which is `0128`'s own principle one
  table further along. **`work:hearthstone` is the first assertion this system
  has ever had whose only witness is YouTube**, which is why it was the first to
  reach that trigger with the permission still open.
- **`0183` — the guard could not shut what it could see.** A trigger runs as its
  caller and `semantic_worker` deliberately holds no `update` on
  `assertion_surface_permissions`. The guard is `security definer` now; the
  worker's grants are unchanged, asserted both ways.
- **`0184` — the alias could never have matched.** `0149` stored each concept's
  key as its own alias verbatim, so `work:hearthstone` sat where the resolver
  computes `work hearthstone`. **All three game works have been unmatchable
  since `0149`** and nothing reported it. Of 31 active colon-bearing labels
  exactly three were wrong, which is how they were found.

### The guard that had never run

`0179` is worth reading before anything else touches `publish_version`. Fourteen
`broader` edges written by `0076` claimed `provenance_type = 'external'` with no
external entity to resolve — in a table that had never held a row — and were
carried into every version since 0.4.0. **`publish_version` had been called twice
in the repository's history** (`0044` and `0177`); thirty-five migrations set
`status = 'published'` directly. So the mint was the first thing to ask the guard
a real question, and it answered correctly.

**The repair could not be an `update`.** `guard_published_version` makes a
published version immutable, correctly — it is what everything was scored
against. So the fix is a version: `0.22.0` copies `0.21.0` forward with the
fourteen retyped `curated`, published through the guard, at the cost of a
recompute for every account that an in-place edit would not have charged.

## 7. AWS is shut down, and what that strands (2026-08-24)

**The owner's decision, 2026-08-24: AWS is off permanently for now — it was
never paid for past the free tier.** RIS is the only lane. Measured against
production the same day, here is what that actually costs.

**Nothing that blocks the pipeline.** RIS reads `public.distilled_records`,
which is plaintext at rest and holds the complete distillation — **6,788 rows,
intact**. It is *more* complete than the promoted projection, so extraction,
scoring and the dictionary are unaffected.

**What is stranded, and it is not small.** `semantic_private.raw_source_records`
holds **22,361 rows, of which 6,392 are encrypted** under ~155 per-account data
keys. Those keys are wrapped by a KMS key that is now unreachable, so **those
6,392 payloads can never be read again.** That is an unintended mass crypto
erasure: the mechanism worked exactly as designed — *"deleting one wrapped-key
row makes that person's evidence permanently unreadable"* — applied to everyone
at once by losing the key above them. The 17,758 observations derived from them
survive, because those were promoted before the vault closed.

**A deferred repair became permanent.** `ris_link_observations.py` refuses
ambiguous pairings rather than guessing, and its residue — 832 Spotify rows
sharing a title and performer, 298 calendar events differing only in a stripped
field — was documented as fixable by *one* KMS `GenerateMac` call, which would
recompute every `source_item_hmac` and join exactly. **That call is no longer
possible.** The residue is now the final answer, not a to-do.

**The app will now fail its dual-write, quietly and by design.**
`AppConfig.semanticIngestionSources` still carries `apple_music` and `spotify`,
and the ingestion Lambda they post to is gone. Refusals are counted rather than
swallowed and a permanent refusal is dropped rather than retried, so the app
keeps working and the legacy `distilled_records` path is untouched — but nothing
new reaches the vault. Last write: **2026-08-23 15:43 UTC**. Decide whether to
empty that set, which would stop the attempt rather than let it fail every time.

**What does not change.** The AWS code stays in the tree and stays correct; the
published privacy policy still describes the AWS path as the one real users' data
flows through; and third-party terms still bind. None of those lapse because the
account did.

## 8. Known gaps

**Moved out of `CLAUDE.md` on 2026-08-24**, where they had been sitting under a
heading dated 2026-08-13 that said *"Delete an entry when it stops being true"* —
in a rules file that has no mechanism for noticing when something does. They are
a plan, so they live here. Every entry below was **re-checked against production
on 2026-08-24**; three had changed and are marked.

Ordered by what hurts soonest.

### Live now

- **Every account's Memories page is blank, and this is the recompute gap in its
  finished form.** Measured 2026-08-24: all three accounts have **0 active
  assertions**, inferred *and* declared, against CLAUDE.md's standing claim of
  "65 active assertions per account" from 2026-08-12. One account sits at
  **revision 665**. Nothing enqueues a recompute when somebody answers a claim,
  so a suppression correctly stales every inferred assertion and the page stays
  blank until the worker is run by hand — and nobody has. **The fix is one job
  per *user*, keyed on the revision and the three analysis ids, not one per
  tap.** Until then the main surface is empty for everyone.

- **~~Live drift: the app offers two archived sources~~ — closed 2026-11-26,
  in the "ship them" direction.** Google verified `youtube.readonly` and
  `calendar.events.owned.readonly`; `Modality.swift` now returns both sources in
  every build and the `ARCHIVED-YOUTUBE` / `ARCHIVED-GOOGLE-CALENDAR` markers and
  the `VERIFICATION-VIDEO` `#if` blocks are gone. Build 61 is the first archive
  to ship them (build 60, uploaded with the uncommitted logo, is to be expired). **YouTube API audit / quota extension deferred**
  (owner, 2026-11-26): file it when daily YouTube usage passes about half the
  default 10,000 units; `docs/GOOGLE-VERIFICATION.md` §5 has the arithmetic.

### Advanced since the list was written

- **Notifications on production: half proven.** The first half is now done —
  **2 `device_tokens` rows read `production`** (2026-08-24), where the entry was
  written when there were none. What remains is the second half: send one message
  and check the face still arrives. `sent: 2` with `["ok","ok"]` to somebody with
  two devices is the only proof both environments work.

- **~~`birth_date` has never been observed reaching Postgres~~ — resolved.**
  All **3 of 3** accounts carry a `birth_date` (2026-08-24). The age gate reaches
  the database. Entry closed.

- **`semantic_private.discovery_requests` is still unswept**, but the table holds
  **0 rows**, so it is a missing sweep rather than a growing one. Cheap to add
  before it matters; not urgent until the surface has traffic.

### Standing

- **The calendar lane files titles only, and the Cancún control showed what
  that costs (2026-08-27).** David's genuine Cancún trip exists as
  "Ticket: Chichén Itzá Premier Tour…" whose *location* field carries
  "Cancún, Quintana Roo, Mexico" — the title never says Cancún, and 0309's
  RIS filing put only titles into `source_text_evidence`, so no place
  matcher can reach it. 0425's ticket-prefix rule got the event onto his
  booked list; the *place* joining the evidence is an extraction-time
  decision (the calendar stores events whole precisely because the fields
  are the signal) and belongs to the v21 corpus run — decide there whether
  location text is filed beside the title, and how a second text per
  observation fits a table whose readers all assume one.
- **The place vocabulary has no script or code aliases (2026-08-27).**
  Flight locations arrive as "洛杉磯 LAX" / "香港 HKG" and match nothing —
  no Chinese-script city labels, no IATA codes (three letters, under the
  matcher's four-char floor). 0431's chain rule works around it (an
  unknown origin is no objection) and the origin-from-location lookup is
  already structured, so the aliases turn it on the day they land. Derive
  them, don't type them: Wikidata P238 (airport→city) and the city
  concepts' own multilingual labels are the sources; `ris_screen_replace.py`
  is the tooling shape.
- **Nothing lists a suppressed assertion**, so restoration is reachable only as an
  undo in the moment and a mis-tap is permanent. It wants a server decision — a
  second RPC or a parameter — and the question underneath is what somebody is owed
  over their own profile. There are **8 active suppressions** today.
- **Exposures are recorded when an answer is given, not when a row is drawn**, so
  `assertion_exposures` cannot answer *"what was shown and not acted on"*, which
  §10 lists among the shadow metrics.
- **Connecting Google Calendar on a phone that already has the Google account
  duplicates every event, and it has happened.** The guard behaved as designed and
  its design has the hole: `hasGoogleAccountOnDevice()` returns false when calendar
  access has not been granted, and that is exactly the person being offered Google
  Calendar. Decide it after Apple Calendar is connected, or re-decide once access
  exists.
- **The assertions have been read down the strong end and not to the bottom** —
  confirmed to 0.362, the concept nearest the 0.35 bar; the middle is unread. One
  thing to check: **`genre:asian_music` is a container in all but name**, parent of
  four genres it scores alongside, and the hub rule cannot catch it because its
  kind is `genre`.
- **Whether HealthKit habit candidates are within the grant is unanswered**, and
  moot until a device records workouts.
- **App Store privacy labels are not filled in.** **The three answers that must
  agree are `PrivacyInfo.xcprivacy`, `web/en-us/privacy/` and the questionnaire**,
  and none of the three checks the others.
- **Identity linking is unbuilt** — three sign-in methods mean one person can hold
  three accounts. Decide before launch.
- **A failed record upload is recorded but undrawn** (`syncFailure`).
- **A declined Workouts toggle is indistinguishable from no workouts.**
  `health_sports` being empty is otherwise settled and correct. One line in the
  distiller's `Trail` would settle the rest.
- **A clean-device sign-in writes nine duplicate `user` rows, and
  `append_source_records` cannot prevent it.** `flirt_level` and `response_time`
  are each pushed **three times in one batch**; because the batch shares a
  transaction timestamp, each row is compared against the *pre-existing* latest and
  none of them sees its siblings, so all three insert. The function is behaving as
  designed — **the fix belongs on the device, which should not send the same record
  three times.** Contained: 9 rows out of 2,650, nothing outside `source = 'user'`.
- **A slider's exact position does not survive a new device, only its band.**
  `public.users` stores `flirt_level = 'Medium'` and `response_time = 'Allegro'`;
  the continuous position lives only in a `distilled_records` row, so a clean device
  re-derives it from the band's default and pushes a different number (0.309 became
  0.375). Harmless for the four-band reading everything downstream actually uses,
  and a real change to a value somebody set by hand.
- **CAPTCHA is off for phone sign-in**, with the 10/hour SMS limit standing in.
- **`SourcePayload+Legacy.swift` is scaffolding and is meant to be deleted.** Still
  present at `Written/Models/SourcePayload+Legacy.swift`.
- **Apple Podcasts ships with its central question unanswered: does it
  auto-download episodes of followed shows?** Settle it by following a show on a
  device, downloading nothing, and looking again. **An empty source that looks
  connected is worse than none.**
- **Outlook Calendar is absent, not disabled, until `AppConfig.microsoftClientID`
  is real**, and is on the legacy `distilled_records` path only until exercised
  against a real tenant.
- **The contacts toggle promises more than it does.** `importContacts` takes names
  only, so *"people you already know cannot see you"* is true of nothing. Closing
  the gap means uploading contact identifiers, which needs `PrivacyInfo.xcprivacy`,
  `web/en-us/privacy/` and the App Store questionnaire moving in the same commit.
  **`block_by_phones` is deployed with no caller** for exactly that reason.

### Deferred by decision

**Google OAuth verification, deferred until the hubs exist** — submitting earlier
means shooting the demo video against a pipeline about to be replaced, and the same
form carries the derived-metrics request. **Nothing about that defers the policies
themselves.** Two traps: Search Console must be verified as a **Domain** property
signed in as an Owner of the Cloud project (verifying as the wrong account is the
standard rejection and Google does not say so), and the consent screen must carry
the two URLs **character for character**, matching `SignInView.swift` — not
`/privacy`, which 301s, and a redirect is not agreement.

**The Disconnect control has never been exercised against a real Google account**,
and the published privacy policy makes a 7-day claim resting on it. That has to
happen before YouTube comes back.

**Bringing YouTube back needs three things, each weeks rather than days:** extended
quota (requesting it triggers an audit), OAuth verification (Testing allowlists 100
users and expires refresh tokens after 7 days; publishing needs a Search Console
Domain property, a scope justification and a demo video), and — for the ontology
stage — Google's **Content Categorization and Tagging** amendment, applied for on
the same form. **Do not apply while running the unlicensed version of the thing
being applied for.**

## Library photo copies have no deletion path (2026-11-28)

`library-photos` (`0488`) holds internal testers' downscaled Apple Photos for
team analysis. Disconnect, Disconnect all and account deletion do not remove
them — the owner deferred it ("ignore the delete part for now, this is for
internal testing"). **Owed before the collaborator gate is ever widened**:
list-and-delete the account's folder in `disconnectAll`/Photos disconnect,
add `library-photos` to `delete-account`'s bucket sweep, and clear
`library-photos-uploaded` locally. Until then, deleting a tester's copies is a
service-role job.
