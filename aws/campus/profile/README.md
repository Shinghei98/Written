# Written profile worker

[profile_worker.py](profile_worker.py) handles one explicitly admitted import, then exits. [campus_profile.py](campus_profile.py) remains the earlier checkerboard rehearsal. The worker and its automatic dispatcher are deployed for an isolated synthetic rehearsal on written-replay. No production traffic is routed here. See the [AWS run record](dispatch-verified.json).

## Campus handoff

Use [PROFILE-DEPLOY.md](PROFILE-DEPLOY.md) for the gated pilot path after 0550. [Admission](admission.sql) binds a single import to a verified owner, approved sources, current route and finite budget. Its [hosted rehearsal](../joint/routed-verified.json) used real cloud workers and synthetic providers. [Operations](operations.sql) reports aggregate queue health. The existing pilot remains on the Mac until the controlled cutover.

## Execution

1. [The store](profile_store.py) connects to the Supabase transaction pooler over verified TLS. The database grants one lease per approved owner, import and revision. It pins the snapshot, limits paid attempts and checks the lease before each provider request. There is no open transaction during inference.
2. [The importer](profile_job.py) uses the [broker](../../../supabase/functions/profile-archive/index.ts) for the internal marker and 0544 photos. The broker checks ticket, owner, path and version before and after download. A text-only import needs no photos. A legacy decision, unsupported source or unfrozen photo collection blocks handoff. The internal marker alone cannot authorize AWS processing.
3. [Bedrock](bedrock_provider.py) signs each call with the ECS task role. Up to four readers handle batches of 25 distinct images. Sol gets one combined investigation and an optional independent hometown check. The output caps are 4,000 for Luna, 32,000 for Sol and 2,000 for the blind city check. Nonzero quotas are checked before submission. The pilot admission procedure reserves a worst-case call count. Actual provider capacity and the price per import still need measurement.
4. Written checks the published-name catalogue, previous confirmations, ordered evidence and citations. One transaction rechecks the current snapshot under lock, writes the report, questions, evidence and claims, updates the origin when appropriate and consumes the ticket. Temporary files are per attempt.
5. Normal failures hold the ticket. During an enabled window the [dispatcher RPC](dispatch.sql) requeues an expired lease only if the import remains eligible and no submission was recorded. Otherwise it holds the job. Assess provider outcomes before releasing a held job.

## Model selection

The trusted admission row and task must specify the same pipeline. Select it with `worker_task.py --pipeline`. Each process fixes the model before preparing requests, caches, claims or evidence. The store claims only matching jobs. Publication rejects missing or mismatched model labels. The two routes use the same restricted database role. Separate IAM policies restrict the AWS calls.

| Pipeline | Model targets | Applied limits checked in us-east-1 |
| --- | --- | --- |
| `campus-us-sol61` | Bedrock Runtime, `us.openai.gpt-6-luna` and `us.openai.gpt-6.1-sol` | Regional source quotas for US profiles, `L-AB39D760` and `L-8C5F762B` |
| `campus-v1` (default) | Mantle, `openai.gpt-6-luna` and `openai.gpt-6.2-sol` | Separate input and output quotas per model |

US processing may take place in Northern Virginia, Ohio or Oregon. The role grants no global profile. Both models use the Responses API with storage disabled. [Luna](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-openai-gpt-6-luna.html) returns one bounded JSON response for structured US requests. [Sol 6.1](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-openai-gpt-6-1-sol.html) streams structured output. The regional path remains unchanged. No automatic fallback is supported.

**Live access remains blocked.** The [synthetic Fargate probe](../inference/us-access.json) returned HTTP 403 for both US profiles after the permission update. Both cases now include the 403 evidence. Await AWS guidance before another live test. A positive service quota cannot verify access.

## Rehearsal

From the repository root, use Python 3.12 with the project dependencies. Set `WRITTEN_PGLITE` to the installed PGlite `dist/index.js`. [CI](../../../.github/workflows/semantic.yml) pins the distribution. Without PGlite, database contract tests skip.

```sh
export PYTHONPATH=.:tools:semantic/src:aws/campus:aws/campus/inference:aws/campus/profile:aws/campus/artflow:aws/campus/integration
python -B -m unittest discover -s aws/campus/profile
AWS_EXECUTION_ENV=AWS_ECS_FARGATE AWS_REGION=us-east-1 WRITTEN_PROFILE_MODE=campus-us-sol61 python -B -m unittest aws.campus.profile.replay.test_pgcmd
node aws/campus/profile/test_archive.mjs "$WRITTEN_PGLITE"
work=$(mktemp -d)
python -B aws/campus/profile/pack_worker.py --out "$work/worker.zip"
unzip -q "$work/worker.zip" -d "$work/context"
docker build --platform linux/amd64 -f "$work/context/aws/campus/profile/Dockerfile" "$work/context"
```

## Hosted synthetic rehearsal

1. Use [the replay generator](replay/pgcmd.py) only in written-replay. It installs the profile subset through 0547 in separate schemas. It requires a confirmed synthetic owner explicitly marked for this test. The owner, import and deadline are pinned before the request. Recreate an expired fixture with fresh synthetic identities in a clean test namespace. The scripts intentionally fail on collisions. Never push these fixtures as pilot migrations.
2. Use the exact JPEG from [the client](replay/client.py) for the frozen manifest and the client's embedded command. Apply the two-path policies from `storage_policies(owner)`. Deploy the output of `broker()` as `profile-archive` with `verify_jwt = false` and the replay project’s publishable key on `apikey`. Run [dispatch.sql](dispatch.sql) with only the `private.` qualifier replaced by `written_profile_replay.`. Store a digest of a fresh high-entropy token, the US pipeline, an expiry and a finite signal count. Store its matching token, project URL and publishable key only in the dispatcher secret. The worker has a separate limited database login and uses the matching publishable key.
3. Use [the build template](build_profile.py) with the allowlisted ZIP. Verify source checksum, non-root startup, offline SDK quota checks and Linux OCR. Pin the ECR digest in [the replay task definitions](replay_tasks.py). The worker can check quotas but has no model invocation grant. The [synthetic responses](profile_replay.py) require the exact project, pipeline and replay flag. The temporary client task has no runtime IAM role.
4. Deploy [the dispatcher](dispatch_task.py) with the worker revision and roles, two subnets, dedicated security group and a single secret. Verify the bindings before enabling the one-minute EventBridge rule. [Lambda](profile_dispatch.py) checks for an active worker first. The database returns one boolean. Each positive signal consumes one allowance even if launch fails. Only the database lease authorizes work. The rule and the database both need disabling after the test.
5. Use the client's submit, request, verify and cleanup commands. Check authenticated object readback, denial to a second account, exactly one receipt and stable owner readback. Remove files via the Storage API before revoking permissions. Revoke test RPCs, drop the three owner-specific Storage policies, disable the temporary login, remove synthetic identities and retire the client stack and client secret. Confirm no Fargate tasks remain.

This is a single-slot integration fixture. The RPC seeds synthetic evidence on first submission. The ordinary iPhone API has no automatic admission into this isolated schema. The separate pilot template adds lifetime limits, alarms and a watchdog. Staging uses its short-lived fixture window.

## Application staging prerequisites

Use a database matching Written through 0548 with the published ontology and no competing Mac supervisor. Keep the following scripts outside automatic pilot migrations.

- Apply [profile.sql](profile.sql), [catalogue.sql](catalogue.sql) and [archive.sql](archive.sql) in order. Install the broker as `profile-archive` with [gateway JWT verification disabled](../../../supabase/config.toml). The worker sends a project publishable key on `apikey`. The broker compares this value with the [runtime key map](https://supabase.com/docs/guides/functions/secrets) in `SUPABASE_PUBLISHABLE_KEYS`. An exact match still requires the short-lived ticket, filename and path digest. The broker checks the database again after download and rejects any revoked or changed object.
- Only the broker uses the server credential from `SUPABASE_SECRET_KEYS.default`, or the injected `SUPABASE_SERVICE_ROLE_KEY` on older projects. Never send either to the worker. A wrong or missing publishable key must yield HTTP 401. A well-formed request with an unknown ticket and the correct project key must yield HTTP 403 without returning bytes.
- Provision a dedicated short-lived `written_profile_job` login inheriting only `written_profile_worker`. Verify its four private worker functions and denial of direct access to the profile tables. Store its password and the matching publishable key separately in `written/staging/profile/password` and `written/staging/profile/anon`.
- [worker_task.py](worker_task.py) renders a one-shot Fargate task definition. Use `--help` for arguments. It expects the image digest in the staging inference repository, the dedicated account, project reference, us-east-1 pooler hostname, VPC and two secret ARNs. The execution role handles image pulls, logs and secret injection. The runtime role can check service quotas and invoke the two models on the selected route.
- For synthetic testing, an independent trusted process inserts one `private.campus_profile_runs` row for one pending job with the exact source list, approval expiry, matching pipeline and explicit call ceiling. For enrolled users follow the separate campus handoff above. Keep manual inserts confined to test fixtures. Verify the gateway, TLS, live model responses, IAM and provider retention settings.

The [earlier rehearsal](verification.json) predates automatic dispatch. Its hosted transaction used separate schema names, a synthetic reply and the worker's locally sealed output. Authenticated readback used a simulated database role. PGlite serializes competing calls. Real concurrent workers, a signed app and the live model path still need testing together.
