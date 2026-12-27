# Applying the semantic chain to production

> ## APPLIED 2026-08-10. This is now a record, not a plan.
>
> Ledger repaired (0001–0041), `supabase db push` applied `0042`–`0049`, and
> every check below passed. **`0050` went the same day, on the same
> mechanism** — one pending migration, one push, recorded at the foot of this
> file. Post-deploy state after `0049`:
>
> | Check | Result |
> |---|---|
> | Semantic schemas | 3 of 3 (`semantic_private`, `ontology`, `api`) |
> | Tables created | 67 `semantic_private` + 16 `ontology` |
> | `api` RPCs | 7 (six Memories + `feature_flags`) |
> | Source-coupled run FKs | **0** — the conflation is gone in production |
> | Feature flags enabled | **0 of 7** |
> | `private` ACL fingerprint | `80a84bd432d956bb40696a66f3c0936f` — **identical to the pre-deploy baseline** |
> | `anon` / `authenticated` / `service_role` on `private` | false / false / false |
> | `authenticated` on `semantic_private` / `ontology` | false / false (`api` only) |
> | Legacy path | untouched — 6,148 `distilled_records`, 5 `discovery_cards`, icebreaker trigger and `append_source_records` both present |
> | Advisors | **no ERROR**; 70 new INFO, all `rls_enabled_no_policy` on the new schemas |
>
> **Those 70 INFO findings are the intended posture, not a gap.** RLS is on with
> no policy on every new table, which denies every caller that is not
> `service_role` — the same shape as `private.push_config`. Read them as
> confirmation.
>
> **One thing is deliberately not done yet:** the `api` schema is not in the
> project's exposed schemas, so `api.feature_flags()` is not reachable from the
> client. That is Phase 1 work, alongside the `Accept-Profile` header in
> `PostgREST.swift`.
>
> Everything below is the procedure as written beforehand, kept because the
> reasoning still applies to `0054`/`0055`.

## Production baseline, captured 2026-08-10 (read-only)

Project `fwnezkbesjoazlpaflbq`. Re-measure after deploying and compare.

| Fact | Value |
|---|---|
| `semantic_private` / `ontology` / `api` present | **0 of 3** — production is at `0041` |
| `supabase_migrations` schema | **absent** — not an empty ledger, no ledger at all |
| `private` table ACLs (md5) | `80a84bd432d956bb40696a66f3c0936f` |
| `private` schema ACL | `postgres=UC/postgres` |
| `private` tables | 2 (`push_config`, `collaborators`) |
| `anon` / `authenticated` / `service_role` usage on `private` | **false / false / false** |
| `public` object fingerprint | `dae091d60e659e1d7c71edfbde76fb17` across 117 objects |

That last line is the one worth pausing on: a from-empty replay of
`0001`–`0049` now produces **the same fingerprint over the same 117 objects**.
The repository reproduces production.

## The order, and why it is this order

**1. Repair the ledger first — nothing else is safe until it exists.**

There is no `supabase_migrations` schema, so the CLI believes *no* migration has
been applied. Run `supabase db push` before repairing and it will try to apply
`0001` against a database that already has everything, fail partway, and leave
you diagnosing a mess that need not have happened.

```bash
supabase link --project-ref fwnezkbesjoazlpaflbq
supabase migration repair --status applied \
  0001 0002 0003 0004 0005 0006 0007 0008 0009 0010 \
  0011 0012 0013 0014 0015 0016 0017 0018 0019 0020 \
  0021 0022 0023 0024 0025 0026 0027 0028 0029 0030 \
  0031 0032 0033 0034 0035 0036 0037 0038 0039 0040 0041
```

`0042`–`0049` are deliberately **not** repaired: they genuinely have not been
applied, and marking them so would skip them forever. `migration repair` writes
only to the ledger — no DDL — but it is a production write and belongs to
whoever owns the project.

**2. Confirm the CLI agrees before pushing.**

```bash
supabase migration list        # 0001-0041 applied, 0042-0049 pending
```

If that list disagrees with the sentence above, stop.

**3. Push.**

```bash
supabase db push
```

**4. Verify — the same checks that were run locally.**

```sql
-- schemas arrived
select count(*) from pg_namespace where nspname in ('semantic_private','ontology','api');  -- 3

-- the app's private schema was not touched
select md5(string_agg(c.relname||':'||coalesce(array_to_string(c.relacl,','),'<default>'), '|' order by c.relname))
from pg_class c where c.relnamespace='private'::regnamespace and c.relkind='r';
-- must still be 80a84bd432d956bb40696a66f3c0936f

select has_schema_privilege('anon','private','usage'),
       has_schema_privilege('authenticated','private','usage'),
       has_schema_privilege('service_role','private','usage');
-- must still be false, false, false

-- the conflation is gone
select count(*) from pg_constraint con
join pg_class rel on rel.oid=con.conrelid
join pg_class ref on ref.oid=con.confrelid
where con.contype='f' and ref.relname='ingestion_runs'
  and rel.relnamespace='semantic_private'::regnamespace
  and exists (select 1 from unnest(con.conkey) x(a)
              join pg_attribute at2 on at2.attrelid=con.conrelid and at2.attnum=x.a
              where at2.attname='source_code');
-- must be 0

-- every flag off
select count(*) from semantic_private.feature_flags where enabled;  -- 0
```

Then run `get_advisors` for security, since DDL landed.

## What this does and does not change

**No product behaviour.** Nothing in Swift reads `semantic_private`, `ontology`
or `api`. Every feature flag is seeded off. The legacy path is untouched:
`append_source_records`, `discovery_cards`, `seed_icebreaker` and
`match_profile` all keep working exactly as before. **`0054` (server
projections) and `0055` (cutover) are the ones that change behaviour**, and
neither is written. Those numbers have shifted five times — `0049` to the
captured platform trigger, `0050` to the key registry, `0051` to aligning its
key-version vocabulary, `0052` to the ingestion identity, `0053` to binding the
wrapped key to its rows — so read a number in the integration plan as a role
rather than a filename.

**`0049` is a no-op against production**, where `rls_auto_enable` and
`ensure_rls` already exist. It is there so a replay matches.

## How this was unblocked

Two independent blocks stood in the way, either of which was enough, and both
are worth keeping because either could recur:

- **The Supabase MCP server is read-only.** Confirmed by probe, not assumed:
  `create temporary table` returns `25006: cannot execute CREATE TABLE in a
  read-only transaction`, and it exposes no `apply_migration`. It stays that
  way — the CLI is the write path.
- **The CLI was not authenticated.** `supabase projects list` returned
  `Access token not provided`. `supabase login` fixed it.

**The CLI is the right tool regardless of which block clears first**: it writes
the ledger as it goes, which is the entire point of step 1, and an MCP that can
write to production is a broader grant than this task needs. The MCP is still
what does the *verification*, which is exactly the right split.

## Rollback

`0042`–`0053` are additive: new schemas, no change to any `public` object, no
data migrated. If something is wrong, `drop schema semantic_private cascade;
drop schema ontology cascade; drop schema api cascade;` returns the database to
`0041` — and `0049` should be left in place, since it only captures what
production already had. This is the last point at which rollback is that easy;
`0055` is forward-only by contract.

**One caveat that only applies once `0050` is in use**: dropping
`semantic_private` takes `user_encryption_keys` with it, and **that is a
mass crypto-erasure** — every `encrypted_payload` written under those keys
becomes permanently unreadable. Harmless while the table is empty, which it is
today. From the first row onward, dump it before dropping anything.

---

## 0050, applied 2026-08-10

One pending migration, one `supabase db push`, no ledger work needed — the
ledger from the previous deploy is doing its job. The push warns about a Docker
file-sharing mount; that is the CLI failing to cache a local catalog and has
nothing to do with the migration, which applied.

| Check | Result |
|---|---|
| `semantic_private.user_encryption_keys` present | yes |
| RLS on / policies | **on / 0** — deny-all to every client role, `service_role` only |
| `anon` / `authenticated` select | false / false |
| `service_role` insert | true |
| Partial unique index (one live key per user) | present |
| Check constraints (version, ARN, blob length) | 3 |
| Rows | 0 — nothing writes it yet |
| `private` table-ACL fingerprint | **identical either side of the push** |
| `anon` / `authenticated` / `service_role` usage on `private` | false / false / false |
| Advisors | **no ERROR.** 71 `rls_enabled_no_policy` INFO on the new schemas — 70 before, plus this table — and the other 2 are `private.push_config` and `private.collaborators`, the same intended posture. All 24 WARN are pre-existing and in `public`. |

The ACL fingerprint here is computed by a different expression from step 4's, so
it is not comparable to `80a84bd4…`; it was measured immediately before and
immediately after the push with the same query, which is the check that matters.

---

## 0051, applied 2026-08-10

`0050` and `0046` disagreed by one character about what a `key_version` may
contain: the registry admitted a colon, and
`raw_source_records.encryption_key_version` — the column that *names* that
version — did not. So a key could have been created, used to encrypt, and then
been unstorable on the row obliged to name it, with the refusal arriving at
ingestion time one service away from the cause. Measured against production
before the fix:

| candidate | registry (0050) | record (0046) |
|---|---|---|
| `v1`, `v1.2`, `2026-08-10` | accepted | accepted |
| `v1:2026` | accepted | **refused** |

`0046` wins — it is adapted from the contract, and `0050` invented something.

**`0051` also asserts the two patterns match**, reading both out of
`pg_get_constraintdef` at migration time rather than trusting its own comment,
and raising if they differ. Proven by perturbing `0046`'s side in a throwaway
container and watching it refuse, naming both patterns:

    ERROR:  key-version vocabularies disagree:
            registry ^[a-z0-9][a-z0-9_.-]{0,63}$ vs record ^[a-z0-9][a-z0-9_.WRONG-]{0,63}$

Post-push, verified in production: both patterns now read
`^[a-z0-9][a-z0-9_.-]{0,63}$` and compare equal, `v1:2026` is refused, the
table is still empty, and the `private` table-ACL fingerprint is unchanged.

**Free only because the table is empty.** Tightening a constraint stops being
free the day Phase 1's ingestion Lambda writes the first row.

---

## 0052, applied 2026-08-10

An identity for the ingestion endpoint that can write the vault and read
nothing. It exists because the reasoning behind hosting ingestion on AWS was
half wrong: a Lambda cannot reach `semantic_private` any more than an edge
function can reach KMS, so the choice was never "credential or no credential"
but *which* credential. `service_role` would have been the largest one this
project has, sitting in a second cloud.

`semantic_ingestor` gets `usage` on the schema and `execute` on one
`security definer` function. Verified in production after the push:

| Check | Result |
|---|---|
| Role exists / can log in | yes / **no** — the password is set out of band |
| Readable tables across `semantic_private`, `ontology`, `public`, `private` | **0** |
| Callable functions in `semantic_private` | **1** |
| Usage on the app's `private` schema | false |
| `(apple_music, user)` matrix pair | present |
| `private` table-ACL fingerprint | unchanged |
| Vault rows | 0 |

**One step remains and this migration deliberately does not do it.** The role is
created `nologin` with no password, so until somebody runs

    alter role semantic_ingestor login password '<generated>';

and puts that password in AWS Secrets Manager, it cannot connect at all. A
secret in a migration is a secret in git.

**A trap worth keeping:** `has_schema_privilege('semantic_ingestor','public','usage')`
reports **true** and always will. That privilege belongs to the `PUBLIC`
pseudo-role, and revoking it from one named role does nothing while revoking it
from `PUBLIC` would break `anon` and `authenticated`. Schema usage grants
nothing on its own — the count of *readable tables* is the property that
matters, and it is 0.

### How the endpoint will actually reach Postgres

Measured 2026-08-10, and the first line is the one that constrains everything
else:

    dig db.fwnezkbesjoazlpaflbq.supabase.co A     -> (nothing)
    dig db.fwnezkbesjoazlpaflbq.supabase.co AAAA  -> 2600:1f18:45ac:6d00:…

**The direct connection has no A record at all.** Lambda's egress is IPv4, so
the direct host is not merely discouraged, it is unreachable — the shared pooler
is the only route that does not cost money. (The IPv4 add-on is the paid
alternative.)

Project region is `us-east-1`, the same as the KMS keys. Both pooler fleets
resolve and are IPv4:

    aws-0-us-east-1.pooler.supabase.com -> 44.216.29.125, 44.208.221.186, 52.45.94.125
    aws-1-us-east-1.pooler.supabase.com -> 18.214.78.123, 18.213.155.45, 3.227.209.82

Which fleet this project is on is not derivable from DNS — Supavisor resolves
the tenant from the username at authentication time, so both hosts answer for
everybody. **Dashboard → Connect** names the right one.

**Port 6543, transaction mode**, which Supabase's own documentation names for
"serverless and edge functions", and which is the port the check above used. One
consequence for whoever writes the Lambda:
*transaction mode does not support prepared statements*, so the Postgres driver
must have them turned off or every call fails in a way that looks like a syntax
problem.

**The premise is settled: a custom role does work through the pooler.**
Supabase documents the username only as `postgres.PROJECT_REF` and says nothing
about custom roles, so this was the open question gating the Lambda — if
Supavisor refused `semantic_ingestor.fwnezkbesjoazlpaflbq`, `0052`'s design
would not work from AWS at all. Connected 2026-08-10 on the transaction pooler:

    select current_user;   ->  semantic_ingestor
    select count(*) from semantic_private.raw_source_records;
                           ->  ERROR: permission denied for table raw_source_records

Both lines matter. The first is the premise. **The second is the success case** —
the identity that writes the vault cannot read it back, which is the entire
argument for `0052` existing instead of handing the endpoint `service_role`.

**Which fleet a project is on can be determined without any credential**, which
saves a dashboard trip and is worth knowing because the two failure messages
look equally like an outage. Supavisor resolves the tenant from the username
*before* checking the password, so a deliberately wrong one discriminates:

    aws-0 ->  FATAL: password authentication failed for user "semantic_ingestor"
    aws-1 ->  FATAL: (ENOTFOUND) tenant/user semantic_ingestor.… not found

`aws-0-us-east-1.pooler.supabase.com` is this project's.

### A restore brings this role back mute

Supabase's own restore guidance is explicit that custom roles with `LOGIN` have
their passwords excluded from a dump, and must be set again by hand afterwards.
So a restored project has `semantic_ingestor` present, correctly privileged, and
unable to connect — which will look like a broken endpoint rather than a missing
password. The fix is the same `alter role … login password` step, and the
password is in AWS Secrets Manager under `written/semantic-ingestor`.

---

## 0053, applied 2026-08-11

The wrapped data key now arrives with the rows it protects. The gap was found
by designing the Lambda, not by reading the schema: ingestion holds
`GenerateDataKey` and `Encrypt` and **not** `Decrypt`, so a stored per-user
wrapped key is unusable to the identity obliged to encrypt with it, and `0052`
gave that role no route to write one anyway. The data key is therefore per
*call* — inherent to a write-only identity rather than chosen.

Verified in production after the push:

| Check | Result |
|---|---|
| Overloads of `ingest_source_records_v031` | **1** — the drop took, the create did not overload |
| Signature | the 9-argument form, with `p_key_version` / `p_wrapped_dek_b64` / `p_kms_key_arn` |
| Readable tables / callable functions | **0 / 1** — `0052`'s claim survives |
| Keys / vault rows | 0 / 0 |
| `private` table-ACL fingerprint | unchanged |

**A defect the replay caught, worth keeping.** The first draft used `create
function` after the `drop`: it applies once and fails the second time with
`function ... already exists with same argument types`. `create or replace` is
right *because* the drop removed the old signature — the drop handles the
parameter change, the replace handles being run twice, and neither substitutes
for the other. This is the same family as `0026`/`0027`'s overload trap seen
from the replay side.

## Local YouTube archive replay (0489)

Migration `0489` removes the scheduled YouTube raw archive sweep from the
local database for internal analysis. Explicit erasure still goes through
the Storage API. Use this migration only with a local Supabase stack.

## Internal X replay pilot (0490, 0493, 0497)

Use an X **Native App** registration with the exact callback
`com.written.datingapp.x://oauth/callback`. The Written target supplies its public OAuth 2.0 client ID through
`WRITTEN_X_NATIVE_CLIENT_ID` for Debug and Release. X is enabled in Debug and
internal TestFlight builds. The previous loopback
test's confidential registration and tokens stay separate from the native app.
Confirm that the X-approved use case covers storing the consented snapshots
for private, non-sensitive, user-specific analysis before running the pilot
with real data.

Migration `0490` creates one private snapshot per Written account in
`public.x_replay_archives`. It stores raw API responses in
`public.x_replay_archive_pages` as the app pages through following, likes,
bookmarks, and the user's timeline. The app checks that the pilot is enabled
before opening X. Authorized analysis can read the saved snapshot without a
fresh X grant. A new capture replaces the previous one. Explicit disconnection
revokes the grant and deletes the owner's saved X data.

Apply migration `0499` before deploying `x-replay-compliance`. The scheduler
authenticates with its existing secret. The worker forwards the ID, action
and reason to the service-only `apply_x_replay_notices` RPC. Deletions remove
affected items and references, edited items leave the snapshot until a
fresh capture, and location removals strip geo fields. Removal of the
connected X account clears its archive. The RPC updates the report and
connection counts and rejects stale uploads. The old ID-only RPC remains
available during rollout. It treats notices as removals of matching items.
The migration also zeros historical counts for X connections missing their
archive. No deleted data can be recovered by applying this migration.
Run `supabase/tests/0499_x_replay_item_cleanup_contract.sql` in a disposable
database and `node --test tools/test_x_replay_notices.mjs` for the worker parser.
The pilot needs a running compliance process for real X data. Use the X
approved process for that project and verify delivery before setting
`private.x_replay_config.enabled` to true.

Migration `0493` introduced the scheduled X compliance worker. Migration
`0497` uses `private.profile_test_eligible(auth.uid())` for both the account
check before X sign-in and every archive upload. The original `pilot_owner`
column is no longer used. The worker checks distinct X IDs across retained
archives. Only the service role can claim those jobs.

Build 76 reports every failed `assert_x_replay_available` HTTP response as
“X archives are unavailable for this build.” Check eligibility, the enabled
flag and the configured worker URL first. Exercise both accounts without
contacting X using `supabase/tests/0497_x_replay_tester_access_contract.sql`.
The test rolls back its fixtures.

## Private draft processing (0498)

Migration 0498 adds a server record of the reviewed source, processor,
retention period and expiry. It creates no offers or user decisions.
The existing app connection and its import marker remain unchanged.
An authenticated decision is tied to that account, connection and offer.
Disconnecting deletes the decision. Test isolation and withdrawal with
`supabase/tests/0498_private_draft_processing_contract.sql` in a transaction
before activating any offers.

The operator client in `tools/export_internal_recall.py` uses a dedicated
`WRITTEN_DRAFT_OPENAI_PROJECT`, `WRITTEN_DRAFT_OPENAI_KEY` and
`WRITTEN_DRAFT_RETENTION_HOURS` in the server environment. Verify the actual
project terms and source permissions before registering an offer. Replace
the offer with a new ID if the arrangement changes. The Responses API
request uses `store=false`. [Provider retention](https://developers.openai.com/api/docs/guides/your-data)
for abuse monitoring still depends on the project's approved controls.
Keep keys out of the iOS app and the database offer.

## Internal Twitch replay pilot (0491)

The Twitch Edge Function uses the existing Twitch authorization-code app and
callback at `/functions/v1/twitch`. It authenticates its POST requests with
Written's session. Its browser routes use the JWT setting in `supabase/config.toml`.

An internal Debug build asks for consent to save a private archive and prepares
an OAuth state bound to the signed-in Written account. Set
`TWITCH_RAW_REPLAY_ENABLED=true` on the Edge Function only in an environment
approved to retain the raw data. Review Twitch's storage terms for both
consented user data and metadata about other broadcasters before enabling the
pilot with real data. Older app builds continue to receive derived snapshots.

The collector stores each successful Helix response in
`public.twitch_replay_archive_pages` as the API returned it, including the
original pagination metadata. Use the owner and run ID from
`public.twitch_replay_archives` to read the pages. Order by endpoint and page
number and paginate through the page rows when replaying. A run with
`finished_at` set and `failure` empty is complete. Other runs can supply
partial data. The stored pages require Written or authorized service access.
They can be read without a Twitch grant. Disconnect All or Written account
deletion removes the raw pages.

## Internal Steam replay pilot (0492)

Use the existing `steam` Edge Function, server-only `STEAM_WEB_API_KEY`,
and Steam OpenID callback at `/functions/v1/steam?mode=return`. The browser
callback uses the JWT setting in `supabase/config.toml`. The authenticated
prepare request binds archive consent to the signed-in Written account.

Set `STEAM_RAW_REPLAY_ENABLED=true` in the intended pilot environment after
applying migration `0492`. Verify that the Steam privacy disclosure covers
the stored fields, purpose, and actual storage countries before using real
accounts. The internal Debug build presents the archive consent prompt.

The server keeps the original response text and HTTP status independently for
profile, Steam level, owned games, and recently played games. Read
`public.steam_replay_archive_pages` by owner and run ID from
`public.steam_replay_archives`. A run with a finish time and an empty failure
field completed all four API calls. Otherwise, read the available responses
and the recorded endpoint failures. A successful response can still omit
private game details. Saved runs can be replayed with Written or authorized
service access and do not require a fresh Steam login. Disconnect All and
Written account deletion remove the archives.

## Internal activity CSV imports

Debug builds offer an activity import from Media → Netflix and Games →
PlayStation or Xbox. Netflix opens Viewing Activity in a temporary browser
session. The user signs in on Netflix and chooses a profile if prompted.
Written attempts Netflix's Download all control and archives the returned CSV
in the existing private `raw-source-archives` bucket. The download is one
profile's export. On iOS 26 and later, Written hands a direct Netflix CSV
download to a native reader and requests continued execution from iOS.
Downloads generated on the page still use WebKit. Written preserves the
original CSV in its private on-device queue before staging it, retries a
staged CSV after interruption, and confirms only after Supabase acknowledges
the archive manifest. For PlayStation, save only the gameplay worksheet
of the requested workbook as CSV and select it in Written. For Xbox, import
a gameplay-only CSV when the user has one. Microsoft does not document a
complete self-service Xbox play-history export.

Lifestyle → Amazon in Debug builds opens the mobile Amazon.com sign-in in a
temporary browser. Once Written verifies that Your Orders opened, it dismisses
the sheet and continues reading Amazon's year filters and pagination. On iOS
26 and later, Written hands the temporary
Amazon session to an on-device HTML reader and requests continued execution
from iOS. This allows the scan to progress when Written is backgrounded or
the device is locked. Pages that need WebKit render when Written is active.
Each batch is saved on the device first. The CSV
contains order ID, ASIN, product title, and displayed order date when available.
Payment, shipping, and pharmacy details are outside the archive. The manifest
records provenance as `written_csv_from_amazon_order_pages` and coverage as
`advertised_years`, `visible_range`, or `interrupted`. A visible-range run
keeps existing older purchases in the profile. On relaunch, Written can
archive purchases already captured in an interrupted scan and retry a pending
upload. The CSV is marked saved once Supabase accepts all parts and the
manifest. Amazon's original privacy export is a separate email-confirmed
request.

Shelf documents Amazon Data Portability for EU users. An official Written
connector would use Login with Amazon and the allowlisted physical-orders
scope, then retrieve the files and schemas when Amazon's data query completes.
See [Amazon Data Portability](https://developer.amazon.com/docs/amazon-data-portability/overview.html)
and [the onboarding requirements](https://developer.amazon.com/docs/amazon-data-portability/intro-configure.html).

Pets → Chewy in Debug builds opens Chewy in a temporary browser. After
sign-in, Written reads saved pet profiles before walking the account's order
history. The CSV has separate pet-profile and purchase rows. It includes the
profile fields Chewy exposes and the order ID, product ID, title, displayed
date, and quantity when available. Written saves batches on-device as they
arrive and confirms the upload after Supabase accepts the manifest. The
manifest records `written_csv_from_chewy_account_pages` and reports whether
the order scan was interrupted or pet profiles could not be verified.

Pets → PetSmart in Debug builds uses the same archive flow. Written reads
the My Furry Family section in About You before scanning Order History. The
PetSmart CSV also has a `gotcha_day` column for the adoption date when it is
saved on the pet's profile. The manifest records provenance as
`written_csv_from_petsmart_account_pages`.

Storage keys use `<active-root>/<source>__<run-id>__<object>.json.gz`, with a source of
`netflix_export`, `playstation_export`, `xbox_export`, `amazon_orders`,
`chewy_orders`, or `petsmart_orders`. Written uploads the manifest after
Storage acknowledges all parts. To replay a run, download its
manifest and numbered parts into the same directory and run
`python3 tools/replay_activity_csv.py <manifest.json.gz> <output.csv>`. The
script checks the part offsets and hashes, then verifies the original file's
length and SHA-256 before creating the CSV. It preserves all supplied bytes,
including repeated rows, encoding, and newline style. Disconnect All and
Written account deletion also remove these archives.

## Server-side import cleanup (0542–0543)

Apply migrations 0540 through 0543 and deploy the two functions to the same
project before releasing the updated client. The root starts as `<owner>`.
After a reset, it becomes `<owner>/<generation>`. Each accepted reset queues
the previous folder in the same transaction. The worker only removes direct
files in that folder from `library-photos` and `raw-source-archives`.

```sh
supabase functions deploy import-cleanup --use-api --no-verify-jwt
supabase functions deploy delete-account --use-api
```

Set the endpoint with the linked project's reference. The scheduler and
worker exchange one-use tickets. The service credential stays in the Edge
runtime. An empty configuration leaves jobs queued.

```sql
insert into private.import_cleanup_config(worker_url)
values ('https://<project-ref>.supabase.co/functions/v1/import-cleanup')
on conflict (id) do update set worker_url = excluded.worker_url;

select active, schedule from cron.job where jobname = 'written-import-cleanup';
select count(*) as queued, min(created_at) as oldest, max(attempts) as attempts
from private.import_cleanup_jobs;
```

Cron dispatches up to four due jobs per minute. Each invocation processes
up to 20 batches of 100 files and yields after 45 seconds. Unacknowledged
requests retry after 2 to 32 minutes. A second empty sweep at least one minute
later retires the job. Check the function logs and cron job history if the
oldest job persists through repeated attempts.

Run `node --test tools/test_import_cleanup.mjs` and exercise
`supabase/tests/0543_import_cleanup_runner_contract.sql` in a disposable
database. For a hosted smoke test, disconnect a synthetic account, reconnect
immediately with the same filenames, and verify the old objects disappear
while the current objects survive.

## Personality photo snapshots (0544)

Apply [0544](migrations/0544_personality_photo_cutoff.sql) after 0542–0543,
restart the updated private worker and then distribute the updated app.
Existing clients retain the one-argument request. The new client uploads
the visible library independently while analysis uses the first accepted
set of ready photos for each Personality import.

Before enabling full-library uploads on a completed legacy import, verify
the original job, active receipt, saved `anchor.json`, ordered manifest and
object versions. Bind those exact items to that import in one transaction.
Set `old_revision` to the verified job revision and `cutoff_revision` to
the computed revision with those items pinned. Verify the same completion,
answers and question scope before committing. This is an upgrade step for
verified legacy results only. Leave both fields null for new snapshots.
The migration cannot reconstruct an earlier snapshot from a newer library.

Run the [cutoff contract](tests/0544_personality_photo_cutoff_contract.sql)
in a disposable database. Verify zero, partial and multi-page snapshots,
then add more files and retry the same import. Its evidence and job should
stay unchanged. See the [pilot runbook](../semantic/docs/INTERNAL_RECALL_TESTFLIGHT.md).

## Origin stamp (0545)

Apply [0545](migrations/0545_origin_stamp.sql) followed by 0546 before updating
the private worker. The current writer saves city and country together.
Include `tools/origin_evidence.py`, `tools/origin_match.py`, the updated
observation reader and the artwork files below.
The worker uses the system ISO country codes in `/usr/share/zoneinfo/iso3166.tab`.
If the file is unavailable, it skips the optional inference. Existing apps
ignore the optional city on the owner’s review.

Run the [rollback contract](tests/0545_origin_stamp_contract.sql) in an
isolated test database. Use a fresh Personality reply with the updated app to
test agreement, disagreement and a missing city. Reopen the notebook after
a correction and verify that it no longer shows a withdrawn suggestion.

## Landmark artwork (0546)

Apply [0546](migrations/0546_origin_art.sql) after 0545. Run the
[rollback contract](tests/0546_origin_art_contract.sql) in a disposable
database and run `tools/test_finish_origin_art.sh` from the repo root on
the Mac. The 0546 Mac watcher uses Swift and the existing private database connection.
The updated standalone workers require 0548 and can also use the portable finisher.
Only the privileged worker can lease, finish or fail an artwork job. The
app can read the edition for its owner's current review.

Keep the directory layout when copying the worker. Include
`tools/origin_art.py`, `tools/origin_art_worker.py`, `tools/origin_print.txt`,
`tools/finish_origin_art.swift`, `Written/Resources/origin-art.json` and the
referenced `Written/Assets.xcassets/GardenStamp*.imageset` directories.
The manifest identifies the approved style reference and optional offline
editions. Unlisted cities need no app update.

For the campus rollout, leave the Mac artwork consumers off. Supply
`WRITTEN_ORIGIN_API_KEY` only to the dedicated AWS city worker as described
in the [staging instructions](../aws/stickers/README.md#prepare-staging).
The reader needs web search, vision and structured output. The default
models are `gpt-5.4` and `gpt-image-2.5-sunburst`. Override them with
`WRITTEN_ORIGIN_READER` and `WRITTEN_ORIGIN_ARTIST` in the worker environment.

Test a fresh agreement for an unbundled city. Verify the skyline gives way
to a correctly lettered local landmark and a second agreement reuses it.
The private cache groups NFC-normalized, lowercased city names by country
and style. Each edition gets up to three 15-minute leases with delays of
5 and 30 minutes after failure or expiry. Rejected renders can still incur
charges. Investigate the cause before resetting an exhausted edition.
For a new style, change `STYLE` in the worker and `private.origin_art_style()`
together and refresh the bundled artwork.

## Memories hometown (0547)

Apply [0547](migrations/0547_memory_hometown.sql) after 0546 and before
shipping the new Memories screen. It seeds only valid, current agreements
and fills a missing row when the worker publishes an agreed place. Old
replies without a hometown still need a new analysis for suggestions.
An owner can set a city and country without a new analysis. A new artwork
job requires a current report and can incur generation costs.

The authenticated app reads `api.memory_hometown()` when Memories opens.
The response includes the supported ISO codes for the country picker.
`api.save_memory_hometown(p_city,p_country)` returns the saved choice.
Sending two explicit nulls records a clear that survives future analysis.
Neither RPC takes an owner ID. A disconnect deletes only inferred values.
Deleting the account removes the field.

Run the [rollback contract](tests/0547_memory_hometown_contract.sql) in a
disposable database. The [offline checks](../tools/test_memory_hometown.swift)
include failed writes and an account switch during token renewal. Before
release, confirm a suggested city on one device and reopen Memories and
the Origin sticker on another. Edit the city and then clear it. Check that
the dating location does not move and another analysis respects the clear.

## Pet watercolors and portable city stamps (0548)

Apply [0548](migrations/0548_sticker_art.sql) after 0547 before switching the
art workers. Keep 0537–0539 separate from this change. The [runbook](../aws/stickers/README.md)
covers role grants, the [pet-archive function](functions/pet-archive/index.ts),
environment, ECS startup, tests and rollback. The [database test](tests/0548_sticker_art_contract.sql)
requires a disposable database. Check both the mobile `api` schema and the
service-only RPC in `public` on the staging project. Never expose `private`.

The internal client calls `api.pet_sticker` to check availability, approve
the current inputs or remove the result. It needs a fresh build after 88.
Keep the pet consumer off until the broker is deployed and the permission
flow is verified. The city consumer checks continuing demand before each
external call. The two workers can be enabled separately.

**Written pilot, 25 December 2026.** Applied only 0548 over 0547 in one
guarded transaction. The ledger returned 0548 with the owner and broker
RPCs present and zero pet jobs. Privileges, row-level security and both
cleanup triggers passed checks before commit. Deployed `pet-archive` with
its own ticket authorization. A well-formed synthetic ticket with no lease
returned HTTP 403. A valid live download still needs a consented test.
No background art service was started.

## Scheduled sticker dispatch (0549)

On 26 December 2026 the Written pilot received only
[0549](migrations/0549_sticker_dispatch.sql) over 0548. The recorded SQL
matched the local SHA-256. Its migration version was aligned to `0549`.
The configuration table has RLS and zero grants to app roles. Only `anon`
among the three API roles can call the dispatch function. A well-formed
unrecognized token was denied. The heartbeat trigger is installed.

The pilot configuration is empty. The [AWS scheduler](../aws/campus/dispatch/README.md)
has no pilot dispatch window. Provision and check the pilot workers and
review queued work before enabling one. A written-replay test uses its own
credentials, jobs and schedules.

## Grow completion alerts (0550)

On 26 December 2026 the Written pilot received [push](functions/push/index.ts)
version 34, then [0550](migrations/0550_grow_notifications.sql). The deployed
function matched the checked-in source. Database webhooks still authenticate
with the existing push secret. The recorded migration matched the local SQL
SHA-256 before its version was aligned to `0550`.

The report trigger is enabled. RLS is on and the three API roles have no direct
table access. Only authenticated callers can set a device's interest and only
the service role can claim a delivery. A pg_net call through the configured
webhook with a nonexistent delivery returned HTTP 200 and zero sends. This
checked the database and Edge path without contacting a phone. Build 89 and
real-device checks are still required for delivery and foreground suppression.

## Closed campus deployment after 0550

The pilot-only [transaction](../aws/campus/profile/closed_install.py) was recorded as
`20261226132924_campus_pilot_closed` on 26 December 2026. Keep it outside the
numbered replay chain. It includes the sticker gate. Never replay it as a
second numbered migration. All nine [checks](../aws/campus/profile/closed_readiness.sql)
passed. The [archive function](functions/profile-archive/index.ts) version 1
requires an exact project publishable key plus an active, scoped ticket.
A missing key returned 401 and an unknown ticket returned 403. Neither returned
file bytes. The [release record](../aws/campus/pilot-closed.json) lists open checks.

### Digital-only campus accounts

On 27 December 2026, [checkout](functions/sticker-checkout/index.ts) version 13
and [the order guard](../aws/campus/profile/digital_notebook.sql) were deployed
as a handler update and migration `20261227084847_campus_digital_notebook`.
Do not replay the migration. Routed owners cannot create paid or free orders
even on legacy clients or after their routes expire. Old complimentary receipts
remain visible. The private implementation is inaccessible directly to app roles.
Both deployed source files matched the local versions. All ten closed checks
passed with no active routes or processing windows. Before enrollment,
reconcile any existing sandbox intents and verify a routed staging account.
