# Written campus staging

[Unified staging](joint/README.md) tested one synthetic user's import, published Memories, hometown edit and pet grant in the same hosted database. The [run record](joint/verified.json) covers signed-in readback of two new live OpenAI images. The US inference replies were simulated. The test used namespaced RPCs and a Fargate client. Both schedules are off.

The [profile worker](profile/README.md) and its one-minute dispatcher are deployed in isolated staging. A signed-in Fargate client submitted a synthetic photo import to written-replay. EventBridge and Lambda started the worker from zero, and the corrected image published one claim and one review question using simulated Luna and Sol 6.1 responses. See the [run record](profile/dispatch-verified.json) for the quota client failure, retry and cleanup. The one-off tasks below are separate.

Staging uses the dedicated Written account in `us-east-1`. Keep the pilot on its existing Supabase and Mac inference path. Leave Mac artwork off. Use this directory independently of the older serving, gateway, KMS and ingestion deployments.

| One-off task | Default check on ECS | Additional live check |
|---|---|---|
| Inference | Send a synthetic checkerboard and conflicting activity records through the Luna and Sol request builder, fixture responses and evidence checks. | One Bedrock Mantle request per model. Only the task role may invoke the two selected models. |
| Pet | Run the real transparent sticker and thumbnail finisher on a synthetic shape. | Screen a red and white corgi description, paint a watercolor, then review it. |
| Origin (home city) | Reassemble the bundled Tokyo stamp and compare the finished pixels. | Research an uncached St. Louis landmark, paint the panel and review the print. |

All checks have fixed inputs. The [art entry point](../../tools/staging_art.py) replaces the image's normal polling worker. The [inference entry point](inference/smoke.py) accepts no file inputs. These three tasks have no database URL or Supabase token. Their network permits outgoing HTTPS and has no inbound rules. Tasks receive a public IPv4 address for outbound access. These three tasks need no persistent service, scheduler, NAT gateway, GPU or load balancer. Images and seven-day logs remain billable. Outputs include status, elapsed time for artwork, sizes and call counts. These direct checks discard images. Use [independent sticker jobs](#independent-sticker-jobs) for delivery and readback.

## First deployment

On 25 December 2026, [all three offline Fargate tasks](first-run.json) exited with code zero. CodeBuild published both images under the same immutable source tag. The five encoded source objects and temporary build stack were removed. The base and offline stacks remain, with zero running tasks and zero ECS services at verification. AWS validated the templates. Local CloudFormation lint and Guard were unavailable, so no separate compliance evaluation was performed.

The new account reported six on-demand Fargate vCPUs. These tasks use 1.5 combined. Luna and Sol appeared in the regional catalog with authorization and entitlement, but both model agreements returned `NOT_AVAILABLE`. That initial check accepted no terms. The two dedicated artwork secrets were absent. See the live check below for subsequent access results. Keep the root account protected with MFA, use a non-root session and configure billing alerts. No budget was configured at the initial check.

## Connected AWS check

On 25 December 2026 the [integrated Fargate run](integration/verified.json) used a new non-root Linux container, a temporary PostgreSQL 17 database on a private Unix socket and no remote credentials. CodeBuild first ran the same check with networking disabled. The runner never needs a Mac launch agent, user files, Swift, local OCR, Codex CLI or owner key from a laptop. One task uses 1 vCPU and 2 GiB.

1. [Seed the test database](artflow/check.py) with synthetic owners and connections. Populate selected production functions from migrations through 0548 on top of a minimal database simulating Supabase. Call the actual analysis request function.
2. [Route only that revision](integration/leases.sql), race a second connection while the first holds the lock, expire the first lease and reassign it. Reject the first ticket and renew the replacement. This dispatch schema runs only inside the disposable test. The deployed pilot has no such dispatch schema.
3. [Prepare and analyze the database snapshot](profile/campus_profile.py) with a generated JPEG and fixed model replies. Check evidence, seal the report and prepare the question and supporting evidence. Guard completion in the transaction that publishes the receipt and claim. Confirm the same claim through the signed-in review function and deny access to another owner.
4. Run the real pet and Origin request, lease, preparation, finishing, storage and retrieval code against the fixture database. Exercise owner consent, a description, a matched synthetic portrait, a city edit, duplicate submissions, cancellation, changed inputs and late writes. The image fixtures test data handling. They cannot establish likeness, label accuracy or artistic quality.

The integrated run excludes hosted Auth, actual iOS uploads, remote Storage and archive HTTP downloads, question queue publication, OCR, automatic hometown inference, paid provider responses and cross-machine failover. It is a smoke test for a fixed import. The two-account permissions check and its latency do not demonstrate campus capacity.

To repeat the deployed integration run with boto3, verify the account and the recorded ECR digest. Supply a fresh batch token once per deliberate run.

```sh
digest=$(python3 -c 'import json; print(json.load(open("aws/campus/integration/verified.json"))["digest"])')
batch=$(python3 -c 'import secrets; print(secrets.token_hex(8))')
python3 -B aws/campus/run.py --account "$WRITTEN_STAGING_ACCOUNT" --batch "$batch" --integration "$digest"
```

For a rebuild, [integrated.py](integrated.py) renders the allowlisted archive with `--out <empty-directory>`. Supply `--account` to render the dedicated registry and build templates. The stack suffixes are `integration-images` and `flow-build`. After the ECR push, provide `--digest sha256:<integration>` to render the task definition for `integration-offline`. Use the same staging tag and network as below. Explicit `--bedrock` on both renderer and runner selects a separate `integration-bedrock` stack with two paid model calls. The image boundary stays simulated in both integrated modes. The independent artwork jobs below have separate provider keys.

## Hosted replay on Supabase

On 25 December 2026, the [hosted check](hosted/verified.json) published one synthetic result to Supabase. Two earlier attempts failed certificate validation before claiming the job. Pinning the Supabase root resolved the failure. Independent readback matched the claim and question digest and verified the 384 × 576 city and 512 × 512 pet PNG headers. A second completion and another claim both failed as expected. The test left one synthetic row, zero active leases, zero sessions and login disabled. The temporary secret was scheduled for deletion with a seven-day recovery window. The temporary builds and replay task stack were removed.

Use the separate `written-replay` project only. The [replay schema](hosted/schema.sql) is installed once on an empty project. It creates a private RLS table, two functions and a non-login role. The role can call the claim and completion functions and has no direct grants on the table. The schema is separate from the existing application tables. The [bridge](hosted/bridge.py) requires an exact synthetic snapshot. It runs with simulated providers, enforces a four-minute deadline and submits the claim, question, review item and two finished PNGs in one transaction. A second completion must fail.

**How to repeat the test**

1. Verify the dedicated account, project and session pooler against the Supabase dashboard. Supply only a new job UUID, owner UUID and import UUID with the two exact [fixture records](profile/campus_profile.py). Never enable this schema on the pilot.
2. Use [linked.py](linked.py) to build the five-file overlay on the pinned integration image. Upload the Base64 archive as a single text object at `context/part0`. Check the archive checksum, the offline run and the pushed digest. The [public Supabase root](../ingestion/supabase-ca.pem) must match the pinned fingerprint. Rotate it before April 26, 2031. Use [full TLS verification](https://supabase.com/docs/guides/platform/ssl-enforcement) for the pooler.
3. Grant the dedicated role temporary login with a random password, an expiry of at most 30 minutes and no new permissions. Put only that password in an ephemeral secret named `written/staging/replay-<first 16 job hex digits>`. Pass the ARN to `linked.task`. The execution role reads that single secret. The container has no AWS task role. The additional security group allows outbound TCP 5432 and 443 with no inbound access.
4. Verify the digest, task definition and group before running once in the staging subnets. Check the exit status, the `check/integration/<task-id>` log and the saved row independently. Check the claim and receipt digest, review fields, PNG sizes, cleared lease and rejection of a duplicate submission. Never log the password, ticket or imported records.
5. After exit, disable login, clear the role password, check for active sessions, retire the temporary secret and delete the task and build stacks and temporary source object. Keep only sanitized evidence and synthetic results. Confirm zero tasks and services. A separate deployment is needed for live providers and the phone-facing application.

## Repeat a check

Use a temporary non-root operator session in the confirmed staging account. Require the expected 12-digit account number independently. Do not derive it from whichever session happens to be active. Use Python 3.11+ with boto3 for [run.py](run.py). From the repository root, set `WRITTEN_STAGING_ACCOUNT` and run the following.

```sh
python3 -B aws/campus/run.py --account "$WRITTEN_STAGING_ACCOUNT" --batch "$(python3 -c 'import secrets; print(secrets.token_hex(8))')"
```

This starts three billable Fargate tasks with no model calls. Use the same batch token for an immediate retry of an uncertain launch. Inspect task history first. ECS idempotency expires. A new batch is a new request. Check exit codes and the exact CloudWatch streams `check/<lane>/<task-id>` in the stack output log groups. The runner stops waiting after 16 minutes. Check for remaining tasks before relaunching.

## Rebuild

Run the offline suites first. CI also builds both Linux images, runs the checks without network access and exercises the [local database rehearsal](queue/README.md).

```sh
export PYTHONPATH=tools
python3 -B -m unittest discover -s aws/campus
python3 -B -m unittest discover -s aws/campus/inference
python3 -B -m unittest test_staging_art test_origin_finish test_pet_artist
stage_dir=$(mktemp -d)
python3 -B aws/campus/stage.py --account "$WRITTEN_STAGING_ACCOUNT" --out "$stage_dir"
```

1. [stage.py](stage.py) renders the [base stack](stacks.py), [temporary CodeBuild stack](build.py) and only the 21 allowlisted build files into a new empty directory. Record the printed tag and SHA-256. The tag is derived from the archive. Reuse a verified immutable build when both digests already exist.
2. Verify the account, region and ownership tag `WrittenPurpose=campus-synthetic-v1` before any update. Review and validate each template in CloudFormation. Deploy `base.json` as `written-campus-staging-base`. Require two available zones. The remaining stacks need `CAPABILITY_IAM` for service roles. Use the same ownership tag on each stack.
3. Deploy `build.json` as `written-campus-staging-build`. Upload the exact archive as `source.zip` to the output bucket with checksum verification. Start only the output project. For a text-only transfer, [build.py](build.py) also supports five sequential base64 parts with a required whole-archive SHA-256 check before extraction. The role can read only the specified input keys. Remove the temporary objects and build stack after confirming both private ECR digests against the successful build.
4. Rerun the renderer with a fresh output directory and `--digests sha256:<inference> sha256:<art>`. Deploy `offline.json` as `written-campus-staging-offline` and repeat the check. The renderer accepts only the two dedicated repositories and digest references. Default tasks have no runtime IAM role or secrets.
5. Keep AWS billing alerts and separate provider spending limits in place before any live call. This test does not measure capacity. Check [the launch plan](../../docs/CAMPUS-AWS.md) for quota and rollout targets.

## Live checks

On 26 December the [US Bedrock Runtime test](inference/us-access.json) used the [fixed checkerboard and chess probe](inference/check_us.py) in the pinned integration image on Fargate. Sol 6.1 had an active Marketplace agreement and 2 million tokens per minute. Luna had 4 million. The first task received 401 for Sol and 403 for Luna. After adding the missing Sol invocation permissions, both returned 403. The error keywords indicate an OpenAI account access restriction on Bedrock. Both request IDs are in the record. No model produced output. The temporary stack was deleted and the cluster returned to zero. Account eligibility needs AWS confirmation before another test.

### Earlier regional checks

On 25 December 2026 the first Marketplace agreements failed with `INVALID_PAYMENT_INSTRUMENT`. A second pair terminated while the card was selected and the previous default was still in effect. After saving the new default, both usage-based agreements became active. Bedrock reported available region, entitlement and agreements plus authorized access. The earlier signed catalog request had listed both models.

The [metered Fargate retry](inference/access.json) still returned HTTP 401 for Luna and Sol. Sol received independent synthetic evidence after Luna returned no output. Neither call returned usage. The task discarded provider error bodies and did not connect to Supabase, use real student data or invoke image providers. The temporary stack was deleted. The revised [meter](inference/meter.py) adds explicit account and authentication failure categories and retains only UUID-shaped request IDs for diagnostics. That revision has only run offline.

All four applied `us-east-1` Mantle limits were zero. AWS documents HTTP 429 for [input quota throttling](https://docs.aws.amazon.com/bedrock/latest/userguide/quotas-mantle.html). The 401 responses therefore also need an [account access check](https://docs.aws.amazon.com/bedrock/latest/userguide/model-access.html). [run.py](run.py) now checks agreement availability and positive applied input and output limits before starting either live inference path. The operator needs `servicequotas:GetServiceQuota` for the four Bedrock quotas. Recheck model access, applied limits and approval before another metered run.

**AWS Support follow-up**

On 26 December 2026 at 04:00 UTC, both case timelines showed the follow-ups with the [US test record](inference/us-access.json) request IDs. The Luna reply included both 403s. The Sol reply identified the 403 as a separate Sol 6.1 Runtime test and retained the original Sol 6.2 Mantle request. Both asked the Bedrock team to trace the errors and confirm any account verification requirements. Both were unassigned with no agent response visible.

AWS confirmed two service limit cases, one per model, under Basic Support on 25 December 2026. Each requests a review of the HTTP 401 and an increase from zero to 50,000 input and 10,000 output tokens per minute for internal tests. No capacity was purchased. Both were unassigned at submission. Check the [support case history](https://support.console.aws.amazon.com/support/home#/case/history) for the respective Bedrock Mantle subjects before considering another request.

| Model | Input quota | Output quota |
| --- | --- | --- |
| GPT-6 Luna | `L-2BB94F7C` | `L-C587712D` |
| GPT-6.2 Sol | `L-90349BF7` | `L-E07C0CD5` |

Recheck the applied account limits in `us-east-1` after AWS responds. A positive limit alone does not establish access. Confirm both signed requests and the integrated claim readback before routing any real data. Use the [campus plan](../../docs/CAMPUS-AWS.md) to size a separate load test.

## Independent sticker jobs

The [scheduled sticker dispatcher](dispatch/README.md) now covers the authenticated client path. It detects requests from Supabase and starts bounded ECS tasks on demand. The earlier [independent live tests](hosted/stickers-recheck.json) below used isolated worker tickets and a disposable application database. They remain useful for testing the reviewers alone. Keep the credentials, budgets and jobs of the two paths separate. No Mac worker or Bedrock agreement is needed for artwork.

The [private queue](hosted/stickers.sql) on `written-replay` stores the job type, mode, lease and PNG. Each worker login can claim a job, check its ticket, retain a private synthetic preview and publish the approved result within that schema. It cannot read the table or issue another login. The [task](hosted/sticker_job.py) verifies its job before each provider call and commits the PNG once. Each [worker](hosted/sticker_lane.py) runs production application functions on synthetic records in task-local PostgreSQL 17. The live pet test uses a synthetic red-and-white Pembroke Welsh Corgi with a white blaze, chest and paws. The pet test requests a corgi by description, checks duplicate opt-in, reads the private result and removes it. The home-city test edits the city to St. Louis, reads the result in claim review, verifies reuse and clears it. Both reject another owner. Removal and clearing affect the temporary app database. The private replay table retains the two synthetic results for inspection.

The [preview migration](hosted/sticker_preview.sql) runs after the queue migration on the isolated replay project only. Save one original PNG per live synthetic job before review. The function checks the active ticket, lane, role, file signature and dimensions. The worker cannot read it back. The private column never sets the finished timestamp or supplies artwork to the app. Treat previews as unapproved. Do not extend this retention to real users.

The [pooler and city review migration](hosted/sticker_recheck.sql) serializes login changes per worker and requires zero remaining database sessions before either disabling or reopening its login. The [pet review migration](hosted/sticker_pet_recheck.sql) permits a replay of one known synthetic painting. Both review functions require the matching worker, a live ticket and the recorded file digest. They do not accept a caller-selected source. Only use the replay project for these tests.

1. Install the queue, preview, pooler and pet review migrations in that order on the isolated replay project only. Confirm the staging account, empty Auth and Storage, and the [hosted image](hosted/verified.json) digest. Choose one new UUIDv4 for each job. Use `fixture` with no artist secret for synthetic responses, or `live` with that lane’s dedicated secret for approved real generation.
2. As the replay operator, call `written_campus.sticker_open(job, lane, mode)` for `pet` or `origin`. Pass the returned random password directly to Secrets Manager in memory without displaying or logging it. Name the temporary secret `written/staging/sticker-<lane>-<first 16 UUID hex digits>`. The login expires after 30 minutes. A job can be claimed only once within 12 minutes and the ticket lasts 15 minutes.
3. Render [sticker_tasks.task](sticker_tasks.py) with the verified image, project ref, job, lane, VPC ID, temporary secret ARN and optional artist ARN. Deploy the tagged stack `written-campus-staging-stickers-<lane>` using the staging base VPC. Validate the returned task definition with `sticker_tasks.request`, using the base outputs, lane stack outputs and a unique 16-digit lowercase hex batch. Start one Fargate task without overrides. Live mode permits one image and two reader calls. A task failure after a provider request requires reconciliation before another job.
4. Verify exit 0 and one sanitized log report. Compare `encode(sha256(png),'hex')`, PNG dimensions, byte length, completed timestamp and cleared ticket on the corresponding hosted row with the report. Compare the private preview length and digest separately. A missing final PNG is a failed delivery even if a private preview exists. Keep live and fixture evidence separate. The fixture pet is a shape and the fixture city is a sample print. Neither establishes artistic quality.
5. On every outcome confirm the task has stopped and record its result and claim state. Commit `select written_campus.sticker_drain(job)` on its own to cancel the lease. Poll until true, allowing the pool to disconnect naturally. Never terminate the pooled backend or rotate credentials while it is connected. Then commit `select written_campus.sticker_close(job)` to disable login and clear the password. Retire the temporary secret and delete the verified lane stack. Confirm zero remaining test sessions, tasks and services. Keep the persistent artist secrets and base stack.

The worker waits 125 seconds once for a transient connection failure when time permits. It never retries an invalid password, submitted SQL or a model call. An ambiguous failure needs manual reconciliation. Check the hosted job before draining it because draining fills the start timestamp of an unclaimed job.

**Optional review tests**

Live tests supply a digest-checked copy of the selected artist module in the Fargate task command. Compare its recorded digest to the production source. Rebuild the worker image before deploying a polling service. The pinned base image alone still has the earlier prompts.

- For a live origin job, `controls=True` adds two reader calls before normal generation. The replay operator must have loaded the recorded synthetic St. Louis source into the private control table. The reviewer must reject the Arch for Union Station, accept it for the Gateway Arch, and reproduce the recorded finished PNG byte for byte. The control does not publish a city edition.
- For a live pet job, `controls="pet-recheck-v1"` screens the same synthetic description, reuses the exact stored painting and reviews the finished sticker again. The test makes two reader calls and zero image calls. Missing or changed bytes stop the test. Use the same option for both the template and request validators.

The [live reports](hosted/stickers-live.json) distinguish attempts. Both initial requests stopped before painting with no available API credit. After funding, the first pet stopped after screening and the first city stopped after image review. Neither produced a published PNG. That version did not retain previews or log review flags. Only fixed failure categories and boolean review flags may be added to reports. Do not log model text, images, raw provider errors or credentials.

**Isolated S3 delivery**

When the connection pool is unavailable, end the hosted test first. Verify both roles are disabled, no sessions remain, and no job was claimed or reached a provider before closing it. Closing a job marks an unclaimed row started, so check before closing. Never move a paid or ambiguous attempt to S3 without reconciliation.

Use [the S3 entry point](hosted/sticker_s3.py) only with synthetic records. Pass `s3=True` to both task rendering and request validation. The container receives its single artist key and a temporary secret containing three 15-minute, conditional PUT URLs for its own claim (`claim-text` for the description test and `claim` for the city), `source.png.b64` and `sticker.png.b64` keys under the lane prefix. Keep URLs out of logs and task definitions. Block all public bucket access, use encryption and expire test objects after one day. Permit only outbound HTTPS, with no database credential or task role. Never reuse a bucket prefix for a new run.

The worker must create the claim before any paid request. It stores a private unapproved source before checking the artwork. Only a reviewed and finished sticker that passes the application readback checks can be written to the final path. Verify the decoded PNG digest and length against the worker report. Remove temporary resources after readback. This path cannot demonstrate hosted queue delivery.

**Earlier S3 results and private proofs**

The 26 December retry hit Supavisor authentication timeouts before any provider request. The alternate S3 path used one conditional claim per attempt. A text-only pet screen originally marked a detailed description unusable. An explicit description-only brief then passed all four source checks, a single watercolor generation, five review checks and the real app readback, removal and isolation checks on disposable PostgreSQL. The current pinned container needed a task-level prompt change. Rebuild with the shared prompt before deploying the polling service.

St. Louis passed the clean-print check but failed landmark and same-series review. No application result was published. For a separate [private proof](hosted/sticker_proof.py), render with `proof=True, s3=True, artist=None`. Inject only an expiring GET for the recorded source and a conditional PUT for a separate proof, pinned by source SHA-256. Supply the visually transcribed label only after checking it. A proof cannot call the model, access the database or publish an edition. Do not use the proof as a successful hosted delivery test.

**Sticker access**

The two staging keys expire on 24 January 2027. Rotate them before the next test if needed. Give pet and Origin separate restricted OpenAI project keys stored as raw secret strings with the default Secrets Manager key in this region. Use names `written/staging/pet` and `written/staging/origin`. Never paste their contents in commands or chat. Use the secret **ARNs** from DescribeSecret when rendering the live stack.

Add `--live inference pet origin --pet-secret-arn <arn> --origin-secret-arn <arn>` to the digest command. Deploy only the selected workloads in `live.json` as `written-campus-staging-live`. A subset is valid. Omit keys for unselected workloads. Supply the same selection after `--live` to the runner only when paid checks are authorized. Inference allows two calls total. Each art task allows three top-level calls, including at most one image, with up to two web tool calls for city research. These limits do not guarantee a dollar ceiling. Do not automatically retry ambiguous provider responses.

Before routing real imports, exercise leases and storage in a separate synthetic Supabase project. Test two owners, stronger privacy checks, duplicate requests, interruption between calls, withdrawal, deletion and city reuse. Repeat the concurrent import and sign-up scenarios. A successful one-off task cannot establish campus readiness.

## Stop and remove

Stop any remaining task by its exact cluster and task ARN. There is no service to restart it. For full teardown, verify the account and tag, remove the integration, live and offline task stacks, empty only the verified temporary build buckets and remove their stacks if present. Delete the integration image stack and base stack last. Its disposable ECR repositories empty on deletion. The stacks never own external provider keys. Retire those separately when no longer needed.
