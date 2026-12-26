# Ordinary campus profile deployment

[release_profile.py](release_profile.py) renders a single CloudFormation stack for Written's pilot in us-east-1. It performs no network calls. The stack has a dedicated ECS cluster, a one-shot Fargate worker, isolated execution and task roles and a disabled one-minute rule. The renderer pins the US Sol 6.1 and Luna route. It cannot select a staging project, replay mode or arbitrary entry point.

**Leave the pilot unarmed until live model access is confirmed.** The [last US probe](../inference/us-access.json) received HTTP 403. Positive quotas alone do not establish access. Verify model access, costs, retention, routing isolation and consent with an authorized canary before opening enrollment.

## Build and prepare

1. Build the Linux amd64 image from the reviewed [pack_worker.py](pack_worker.py) archive using the [worker recipe](README.md#rehearsal). Verify the image contains GNU `/usr/bin/timeout`, passes its offline OCR and credential checks, and uses the approved worker source. Use an immutable private ECR repository named `written-campus-pilot/profile`. Record the registry manifest digest and the source archive digest separately.
2. Prepare two public subnets in separate availability zones in the same VPC, with internet gateway routing, no inbound rules and outbound HTTPS and TLS pooler access. Use only this stack's cluster and task roles. The stack reserves one Lambda concurrency slot. Check available concurrency before deployment.
3. On a release-matched database with the published ontology, drain the desktop worker and install the route-aware version before assigning pilot owners. Apply [profile.sql](profile.sql), [catalogue.sql](catalogue.sql), [archive.sql](archive.sql), [dispatch.sql](dispatch.sql) and [admission.sql](admission.sql) once in order. Deploy [profile-archive](../../../supabase/functions/profile-archive/index.ts) with gateway JWT verification. No fixture scripts belong on the pilot. Verify the dedicated `written_profile_job` login inherits only `written_profile_worker` and cannot read the source tables. Do not grant it a service key.
4. Provision three independent Secrets Manager secrets under `written/pilot/profile/` in the pilot account. The `password` secret holds only the restricted login password. The `anon` secret holds the project's public anon JWT for the broker. The `dispatch` secret holds JSON with exactly `url`, `key` and `token`. Use the pilot HTTPS origin, publishable key and an independently generated 64-character lowercase hexadecimal capability. The dispatch table receives only the SHA-256 digest of its UTF-8 text.
5. Prepare the same-account SNS topic `written-pilot-profile-alerts` with a monitored subscription. Authorize CloudWatch alarms and the dedicated EventBridge failure rule to publish. Check delivery before opening the schedule. The failure rule sends a constant message instead of the full ECS event.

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
- A full queue returns `unavailable` before creating consent or debiting the budget. Retry only with the owner's approval. The [admission tests](test_admission.py) exercise 1,000 serial synthetic admissions across multiple waves of withdrawals. Measure concurrent database behavior and actual Fargate throughput separately before increasing enrollment.
- Worker lifetime accepts 15–90 minutes and defaults to 45 minutes. GNU timeout requests termination, then forces exit after another 110 seconds. During scheduled operation the dispatcher also stops at most one matching task per tick when its age from creation exceeds the configured lifetime by five minutes. It raises a fixed error to alarm and skips the launch. Check dispatch errors, throttling, event delivery errors, abnormal ECS exits, stale ticks and the remaining budgets.
- The database may retry an eligible expired lease only before any provider submission and within the three-start ceiling. An uncertain provider outcome requires reconciliation against the sealed receipt and provider usage. Never reset paid counters or substitute a new identity to force a retry.
- For a controlled stop, close admissions, drain authorized work, then close the dispatch window and disable the rule. For an emergency, close the dispatch window immediately, pause routes, disable the rule and stop outstanding tasks. Confirm zero active tasks and reconcile any remaining leases before removing grants or rotating credentials. Keep route ownership in place until any desktop handback has been reviewed.

## Check operations

Run [operations.sql](operations.sql) in an operator session after 0549 and the profile install. It reads only aggregate queue health and allowances. A fresh tick confirms scheduler contact. It cannot prove ECS startup or model access. Investigate expired leases and held submissions before changing a limit. Never refund an unknown provider submission automatically. The budget counts calls, so configure separate provider billing controls as well.

Install the [pilot sticker gate](../dispatch/pilot_art.sql) before opening either artwork lane. Keep the database caps at zero until worker credentials and alarms pass. A profile grant alone does not authorize a pet portrait.
