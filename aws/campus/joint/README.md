# One profile and two stickers on AWS

## Ordinary campus admission rehearsal

The [26 December run](routed-verified.json) used the [tagged fixture](routed.py). A Fargate client sent two owner uploads through Supabase Auth and Storage. The signed-in wrapper supplied the synthetic connected records and submitted the actual campus grant twice. The ordinary RPC reserved one job and three calls. A single profile task published the result with two simulated model submissions. The client then saved a hometown, opted in to description-based pet art and retrieved both finished PNGs under the same receipt. No Mac worker ran. The second account could neither access the private result nor remove the painting.

The fixture uses one additional synthetic broker login, limited to two paths on a current lease, so it requires no persistent Edge deployment. Its test account, access, storage and infrastructure are retired. This run used the existing 0549 test artwork queues. The additional [pilot sticker restrictions](../dispatch/pilot_art.sql) were tested separately in disposable PostgreSQL.

Run the offline version with the US worker environment, local PGlite and `python -B -m unittest aws.campus.joint.test_phone.Routed`. Reopening hosted access requires a new isolated window. Never install this fixture on the pilot.

For the separate iPhone client, see [Written Staging](PHONE.md) and the
[physical device result](phone-verified.json). The first phone run used simulated
artwork. The [later iPhone test](phone-live-verified.json) and the Fargate
client run below used live artwork.

The [verified run](verified.json) used one database in written-replay. A signed-in
Fargate client submitted one synthetic import. The profile task created the
report. Both artwork jobs needed the same current report. A change to the report,
owner, import or revision blocked the handoff. No Mac worker participated.

**Scope.** The client uses Supabase Auth and Storage. The test RPC pins one owner
and one import and supplies synthetic source records on the first valid request.
A checkerboard JPEG exercises the private archive. The [profile worker](../profile/README.md)
uses simulated Luna and Sol 6.1 responses because AWS account access remains
unresolved. The profile task has no model invocation grant. The client saves
St. Louis through the hometown edit API and opts into a description-based
red corgi from a synthetic Chewy record. Both sticker tasks call the live OpenAI
API when explicitly armed. This run does not test an inferred city, a pet
photograph, an installed phone build, live Bedrock, a retailer sign-in or load.

## Database and task boundaries

- [database.py](database.py) projects the profile and artwork migrations through
  0549 into written_unified and associated app schemas. The single-use fixture
  combines the real publication, hometown, sticker and dispatch functions.
  There is no seeded review receipt. Public test entry points use the
  written_joint_ prefix. The worker may lease only while the current report
  matches the published receipt. A unique ledger entry caps each art lane at
  one attempt, including failed requests. This is a test budget.
- [infrastructure.py](infrastructure.py) renders six independent CloudFormation
  stacks. The client and the profile worker use the verified Linux profile
  image. The two art workers use the pinned hosted image plus checked source
  overlays. The two EventBridge rules start disabled. Their Lambda functions
  receive only demand and use pinned ECS revisions. No client holds a model
  key. No profile or artwork task holds a Supabase service key.
- [artwork.py](artwork.py) constrains calls to a screen or landmark check,
  one paint request, then review. Use `live=False` for offline checks. The
  optional [private samples](samples.sql) accept one unreviewed PNG from
  the matching live test login during its lease. There is no read path from
  this table into the app. The normal reviewers and finishers decide publication.
- [client.py](client.py) compares the signed-in claim receipt before and
  after user edits, verifies both PNGs, tests a second account, and repeats
  requests without issuing another paid lease. Compare its final hashes with
  the two published rows before removal.

## Rehearsal procedure

Keep the pilot and original replay schemas intact. Use an unused namespace
on the designated project. The current fixture is intentionally pinned and
will fail on name collisions. A subsequent run requires a fresh fixture.
Never add these files to automatic Supabase migrations.

1. Provision two temporary confirmed synthetic Auth users marked with
   `written_test=profile-v1` and unique joint-prefixed example.com addresses.
   Keep passwords in temporary secrets. Render `database.build(owner, import_id,
   photo)` with the exact JPEG returned by the profile replay client's
   `photo()`. Install `database.storage_policies(owner)`, optional samples.sql,
   and `database.broker()` as joint-profile-archive with JWT verification on.
2. Give short-lived logins written_joint_profile_job, written_joint_pet_job
   and written_joint_origin_job membership only in written_joint_worker,
   written_joint_pet and written_joint_origin respectively. Use the TLS
   transaction pooler on port 6543. Provision separate dispatch tokens and
   store only their digests and a bounded expiry in the two config tables.
   The US pipeline uses two simulated submissions. Set the profile dispatcher
   signal ceiling to three.
3. Render the four tasks and both launchers. Check the idle profile task and
   run both art tasks with `WRITTEN_TEST_CHECK=1`. Confirm zero paint calls,
   then set a short pet_checked_until window. Verify the cluster, project,
   targets, revisions, roles and secrets before enabling either schedule.
4. Run `submit` through the synthetic client. Wait for the real published
   receipt and a successful sticker dispatch heartbeat, then run `artwork`.
   Let both schedules handle all worker launches. Run `verify` only when
   both approved PNGs are present. A missing result must be investigated
   without spending another image.
5. Disable the two rules, run `cleanup`, and check that both uploads and
   sessions are gone. Use [close.sql](close.sql) in a transaction with the
   two synthetic identities set locally. Retire the six temporary stacks
   and test credentials. Keep persistent artist secrets separate.

## Offline tests

Use the installed project dependencies and the PGlite distribution pinned in
[CI](../../../.github/workflows/semantic.yml). Set WRITTEN_PGLITE to its
dist/index.js. The tests create their own in-memory database and mock network
requests. Run from the repository root.

```sh
export PYTHONPATH=.:tools:semantic/src:aws/campus:aws/campus/inference:aws/campus/profile:aws/campus/artflow:aws/campus/integration:aws/campus/hosted:aws/campus/dispatch
AWS_EXECUTION_ENV=AWS_ECS_FARGATE AWS_REGION=us-east-1 WRITTEN_PROFILE_MODE=campus-us-sol61 \
  python -B -m unittest discover -s aws/campus/joint
```
