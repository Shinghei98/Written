# Ordinary campus profile deployment

[release_profile.py](release_profile.py) renders a single CloudFormation stack for Written's pilot in us-east-1. It performs no network calls. The stack has a dedicated ECS cluster, a Fargate worker that defaults to one job per task, isolated execution and task roles and a disabled one-minute rule. The renderer pins the US Sol 6.1 and Luna route. It cannot select a staging project, replay mode or arbitrary entry point.

**Leave the pilot unarmed until live model access is confirmed.** The [last US probe](../inference/us-access.json) received HTTP 403. Positive quotas alone do not establish access. Verify model access, costs, retention, routing isolation and consent with an authorized canary before opening enrollment.

## Installed pilot

The [release record](../pilot-closed.json) describes the deployed closed state. Do not rerun the installer on this project. The profile and sticker stacks are `written-campus-pilot-profile` and `written-campus-pilot-stickers`. [Sticker rendering](../dispatch/release_stickers.py) takes the two public subnets and the five pilot secret ARNs. Deployment metadata and rendered templates stay in the ignored operator directory `out/campus-pilot-build/deploy`.

The three database roles were paired on December 27 with current secret
versions and NOLOGIN. Skip the pairing step unless a controlled rotation
or credential change requires it. Verify the closed database checks after any change.
Authentication by the worker must wait for the authorized cutover.

**Digital notebook upgrade (6a).** On December 27 the shared backend received
[checkout](../../../supabase/functions/sticker-checkout/index.ts) version 13 and
[the digital-only guard](digital_notebook.sql) as migration
`20261227084847_campus_digital_notebook`. Both deployed source files matched
the intended versions. All ten [checks](closed_readiness.sql) passed with zero
routes. The new closed installer includes the guard. Do not reapply it.
SQL tests with simulated users and intercepted Stripe requests cover both
kinds of orders. Check the signed app and old clients against an authorized
staging account before inviting students.

The gate follows route ownership even after expiry or withdrawal. Existing
free receipts remain readable. Other accounts retain their sandbox checkout.
Drain and reconcile in-flight sandbox payments before assigning a route.
Keep the route in place when pausing analysis. To offer physical packs later,
review fulfillment and payments separately and release the client and server
changes together. Do not delete enrollment records to enable checkout.

For a new worker build, follow the [image checks](../WORKER-IMAGES.md).
The [deployed rebuild](../release-verified.json) uses the same source ZIPs as the [minimal candidates](../minimal-verified.json) and has its own verified digests.
Confirm the OCR dependency check, signed source versions and non-root permissions.
Before changing either task definition, compare each release manifest digest
with its reviewed digest and check fresh ECR results in the destination repository.
Stop if a scan is incomplete, critical or high findings return, or a digest
changes without a new review. Image review does not authorize dispatch.

1. Confirm the [database checks](closed_readiness.sql) all return true and both EventBridge rules are disabled. Confirm the image digests, review outstanding registry findings, and inspect active task counts. Check Bedrock with an approved synthetic request before assigning any owner.
2. On a trusted operator host with authenticated AWS SDK access to the three database secrets, psycopg 3 and the pilot admin connection supplied privately in `WRITTEN_PILOT_ADMIN_DSN`, run `python3.12 -B aws/campus/profile/pair_workers.py --account "$PILOT_ACCOUNT"`. It verifies the project, pairs the passwords with libpq under a lock and retains NOLOGIN. Credentials must never enter SQL history, shell arguments or committed files. Verify all closed checks again. Only a separate cutover can enable logins. Keep artist keys and artwork grants independent of the profile test.
3. Use `--arm --shared-pool` for this account after approval. Reserved capacity is unavailable under the current regional quota. The alternative uses a single conditional DynamoDB write on a fixed key per dispatcher to serialize overlapping invocations. A conditional conflict skips the tick. Other lock failures abort dispatch. Both renderers keep the schedules disabled. Default renders remain closed with no lock or launch permissions. Do not submit the armed templates before approval.
4. Drain and update the legacy supervisor before creating the first route. Confirm the legacy worker excludes cloud owners. Check alert delivery, worker ACLs and the no-lease probes. Run the [campus build](../../../semantic/docs/INTERNAL_RECALL_TESTFLIGHT.md) on one designated iPhone with a fresh import, current consent, a bounded deadline and one owner. Validate the receipt, foreground silence, background delivery and withdrawal before expanding.

## Build and prepare

1. Build the Linux amd64 image from the reviewed [pack_worker.py](pack_worker.py) archive using the [worker recipe](README.md#rehearsal). Verify the image contains GNU `/usr/bin/timeout`, passes its offline OCR and credential checks, and uses the approved worker source. Use an immutable private ECR repository named `written-campus-pilot/profile`. Record the registry manifest digest and the source archive digest separately.
2. Prepare two public subnets in separate availability zones in the same VPC, with internet gateway routing, no inbound rules and outbound HTTPS and TLS pooler access. Use only this stack's cluster and task roles. The closed stack reserves no Lambda slots. See the shared-pool option below for the current low-concurrency account.
3. On a matching 0550 database with a published ontology, verify legacy art is stopped and no active tickets or windows remain. The [closed installer](closed_install.py) prints one transaction including the profile, consent, archive, dispatcher, worker grants, artwork and digital notebook overlays. It preserves existing access to six older private routines. Apply it only once. Deploy [profile-archive](../../../supabase/functions/profile-archive/index.ts) with the configuration in this repository. It checks the project publishable key and a live ticket. Verify an unknown ticket returns 403. No service key belongs on a worker.
4. Provision three independent Secrets Manager secrets under `written/pilot/profile/` in the pilot account. The `password` secret holds only the restricted login password. The `anon` secret holds the project's active publishable key for the broker. The `dispatch` secret holds JSON with exactly `url`, `key` and `token`. Use the pilot HTTPS origin, publishable key and an independently generated 64-character lowercase hexadecimal capability. The dispatch table receives only the SHA-256 digest of its UTF-8 text.
5. [The alert stack](pilot_alerts.json) provides the same-account SNS topic and a private encrypted SQS inbox. Confirm the on-call operator monitors the inbox. On 27 December a [synthetic alarm](../pilot-closed.json) reached the inbox. Only the matching test message was removed and the temporary alarm was deleted. The closed template has no permanent alarms. Check the real alarm actions before enrollment. The failure rule sends a fixed message and omits job data.

## Render offline

Replace the example account, VPC, subnets, digest and secret suffixes with actual deployment identifiers. Keep the metadata and rendered templates outside the repository. No password, API key or token belongs in the metadata.

```json
{
  "account": "111122223333",
  "project": "fwnezkbesjoazlpaflbq",
  "vpc": "vpc-11111111111111111",
  "subnets": ["subnet-aaaaaaaaaaaaaaaaa", "subnet-bbbbbbbbbbbbbbbbb"],
  "image": "111122223333.dkr.ecr.us-east-1.amazonaws.com/written-campus-pilot/profile@sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "secrets": {
    "password": "arn:aws:secretsmanager:us-east-1:111122223333:secret:written/pilot/profile/password-aBc123",
    "anon": "arn:aws:secretsmanager:us-east-1:111122223333:secret:written/pilot/profile/anon-dEf456",
    "dispatch": "arn:aws:secretsmanager:us-east-1:111122223333:secret:written/pilot/profile/dispatch-gHi789"
  },
  "alert_topic": "arn:aws:sns:us-east-1:111122223333:written-pilot-profile-alerts",
  "max_active": 1,
  "max_minutes": 45
}
```

```sh
python3.12 -B aws/campus/profile/release_profile.py < "$work/metadata.json" > "$work/closed.json"
python3.12 -B aws/campus/profile/release_profile.py --arm < "$work/metadata.json" > "$work/armed.json"
```

The default template omits model, task launch, credential read and EventBridge invocation grants. The CLI-only `--arm` flag renders those grants against the stack's exact task revision and roles, along with failure alerts. Both templates leave the scheduled rule disabled. Validate the selected change set in the intended account and region with IAM capability. Review application and worker versions together. Do not replace a revision while its tasks are active.

## Controlled activation and recovery

- Keep the admission budget and route list closed while verifying permissions and alarm delivery. Use one bounded `campus-us-sol61` dispatch window. Enable the rule separately and confirm a fresh dispatch tick before opening the approved budget and owner routes. Keep all three expiry times finite. The app must collect the exact connected sources and policy for each import.
- The first cloud grant for a photo import must create its own visible-photo snapshot. If a prior workflow already froze photos for that import, use a fresh import and consent. Retrying an existing cloud grant only returns status. Completion requires the current source revision, sealed receipt and matching claim report. Stale reports return `held` on status, retry and withdrawal.
- A positive demand check spends one launch signal even if ECS subsequently fails. The dispatcher launches at most one worker per minute. The active-task setting accepts 1–4, defaults to 1 and uses ECS inventory, which can lag. The database separately enforces one-use tickets, consent, submission reservations and retry ceilings. A saturated pool refreshes the heartbeat without spending a launch.
- Set the budget's `seconds_per_start` from measured throughput. The default of 60 seconds is the fastest scheduled cadence. Raise it for slower workloads. Admission serializes with launch debits and counts each unexpired queued or running profile against the available time. It reserves a further interval for processing before the earliest route, dispatch, budget or two-hour deadline. It also checks that remaining launch signals can cover queued work and active attempts with no recorded send. At 60 seconds this admits at most 119 outstanding jobs in a fresh two-hour window. At 180 seconds the ceiling is 39. These are estimates, not completion guarantees.
- A full queue returns `unavailable` before creating consent or debiting the budget. Retry only with the owner's approval. The [admission tests](test_admission.py) cover serial transactions. The [1,000-client rehearsal](ADMISSION-REHEARSAL.md) covers synchronized requests, withdrawal, retries and interrupted leases. Measure hosted database behavior and actual Fargate throughput before increasing enrollment.
- Worker lifetime accepts 15–90 minutes and defaults to 45 minutes. GNU timeout requests termination, then forces exit after another 110 seconds. During scheduled operation the dispatcher also stops at most one matching task per tick when its age from creation exceeds the configured lifetime by five minutes. It raises a fixed error to alarm and skips the launch. Check dispatch errors, throttling, event delivery errors, abnormal ECS exits, stale ticks and the remaining budgets.
- The database may retry an eligible expired lease only before any provider submission and within the three-start ceiling. An uncertain provider outcome requires reconciliation against the sealed receipt and provider usage. Never reset paid counters or substitute a new identity to force a retry.
- For a controlled stop, close admissions, drain authorized work, then close the dispatch window and disable the rule. For an emergency, close the dispatch window immediately, pause routes, disable the rule and stop outstanding tasks. Confirm zero active tasks and reconcile any remaining leases before removing grants or rotating credentials. Keep route ownership in place until any desktop handback has been reviewed.

## Check operations

Before routing any account, run `python3.12 -B aws/campus/profile/check_mac_agent.py`
on the Mac that runs the old supervisor. The [read-only check](check_mac_agent.py)
examines the current user's launch agent and compares the installed selector and
publisher to the repository. It returns zero only if launchd confirms the agent
is absent and no plist remains. With a retained supervisor, drain it, verify a
controlled restart using the reviewed code and confirm that both selection and
publication exclude cloud owners. Matching files alone cannot prove a running
process picked up a change. Check for separate manual watchers and stop legacy
art consumers before opening artwork.

For the existing 0547 installation, [prepare the route changes](prepare_mac_routes.py)
in a separate directory. This operation requires local git history for
`26bb8fd` and its parent. It accepts only the known 0547 files and the two
reviewed output hashes. It preserves the local hometown changes and leaves
the legacy city consumer unchanged. It does not add a Mac pet consumer.

```bash
scratch=$(mktemp -d)
python3.12 -B aws/campus/profile/prepare_mac_routes.py \
    --installed ../work/worker-0547-8021917 --out "$scratch/guards"
```

Preparation does not replace any code. For an authorized cutover, leave
both dispatchers closed and drain existing legacy jobs before unloading the
KeepAlive agent. Back up both originals together. Install both verified
scripts while unloaded, preserve the launch configuration and confirm a
fresh process. Rerun the agent check and verify the route exclusions.
If either script fails validation, leave the agent unloaded. Never restore
the old pair while any cloud owners remain assigned.

The [monitoring stack](../monitoring.py) is independent of both worker
stacks. It monitors Lambda errors, throttling, event delivery failures and
the age and backlog of the private alert inbox. Only the two Heartbeat
rules schedule processing. Leave them disabled while waiting for approval.
The other two rules match failed ECS task stops and emit fixed text.
When changing the worker stacks, refresh the monitoring bindings from
their physical resource names and avoid duplicate task alerts.

The [budget](pilot_alerts.json) sends a notice above USD 25 of actual
account-wide monthly AWS spend. It cannot stop charges. Monitor the
encrypted inbox directly. Its own two SQS alarms are console-only to
prevent a notification loop. An inbox operator is still required.

Run [operations.sql](operations.sql) in an operator session after 0549 and the profile install. It reads only aggregate queue health and allowances. A fresh tick confirms scheduler contact. It cannot prove ECS startup or model access. Investigate expired leases and held submissions before changing a limit. Never refund an unknown provider submission automatically. The budget counts calls, so configure separate provider billing controls as well.

The oldest queued grant includes time spent on prior attempts. Retained call
and retry totals span consent records, including withdrawals. Use provider
receipts for billing. After the sticker gate is installed, the
[artwork check](../dispatch/operations.sql) reports the two independent caps,
unresolved pets and expired leases. Due counts follow the current gate and
deduplicate shared cities. A stale tick can hide eligible demand, so check
gate flags and inventory together. Both queries support read-only sessions
and neither triggers an alarm or claims a job.

Install the [pilot sticker gate](../dispatch/pilot_art.sql) before opening either artwork lane. Keep the database caps at zero until worker credentials and alarms pass. A profile grant alone does not authorize a pet portrait.

## Scheduled event pool

The [profile image and dispatcher](../pool-release-verified.json) are installed with no event ID and scheduling disabled. The default remains one job per task. Database migration `20261227152417` installed the controls on December 27. On this installation skip the migration steps below and use [pool_readiness.py](pool_readiness.py) for all 15 closed checks. The Lambda concurrency lock named `--shared-pool` is independent of profile reuse.

1. Keep all access closed. For a reviewed upgrade use [upgrade_admission.py](upgrade_admission.py) against its pinned predecessor. Check the original [closed snapshot](closed_readiness.sql) before installing [spending](../budget/spending.sql), then [pool claims](warm_pool.sql) and [pool dispatch](warm_dispatch.sql) once, in order. Review the SELECT from [pool_readiness.py](pool_readiness.py) and require all 15 flags. An absent overlay must fail this check.
2. For a separately approved rehearsal, build and scan the worker, then bind one fresh nonzero canonical UUID as `pool_id` in the renderer input. Match `max_active` (1–16) to the database event and set `max_minutes` (45–90) for each task. Omitting the ID preserves single-job behavior. Both template variants leave scheduling off. Never run an older dispatcher against the pool.
3. Set an explicit event end, finite task launch allowance, job allowance, per-minute pace, rates, and spend limits before opening. Prewarm about 15 minutes ahead, with a maximum lead of 20 minutes. A capacity mismatch stops the dispatcher before it consumes a launch credit. Stagger worker replacement so that all slots do not enter the drain interval together. The dispatcher requests at most eight starts per tick. Unknown launches consume capacity. Inventory can lag. The database separately fences active claims and spaces them globally. A launch or heartbeat alone cannot admit a profile. Verify healthy slots and actual headroom before opening invitations.
4. A worker polls every two seconds and uses a fresh child for each job. No new claims in the final 15 minutes of an event or task. During event drain the scheduler must hold unclaimed work and expired pre-send leases after the retry trigger runs, while an active lease may finish. Verify the [regression cases](../joint/test_warm_dispatch.py) after a scheduler change. After the last job, the slot retires. The task timeout is the backstop. A pause blocks new claims. Shortening or removing the event also cuts existing authorization. In an emergency stop new admissions and sends, disable the rule, stop tasks, verify zero pending and running, and reconcile every possibly submitted attempt before restarting. Do not reissue a ticket or refund a missing response.
5. Run [the contention rehearsal](../recovery/pool_race.py) through [the operations suite](../../../tools/test_campus_operations.sh). Independently measure hosted worker startup, real model throughput, throttling, drain and zero idle compute before selecting capacity.
