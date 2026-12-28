# Written’s campus launch on AWS

**WashU · 27 December 2026 · AWS migration decision and proposed release criteria**

**Keep Supabase. Move profile inference and generated stickers to AWS.** The dedicated [AWS staging environment](../aws/campus/README.md) passed three one-off Fargate checks and a [connected import rehearsal](../aws/campus/integration/verified.json) with a disposable database. The rehearsal exercised real application code using synthetic model responses. The [hosted Supabase rehearsal](../aws/campus/hosted/verified.json) passed with synthetic outputs. The regional Luna and Sol 6.2 agreements are active. [Live Bedrock checks](../aws/campus/inference/access.json) returned HTTP 401 for both Luna and Sol after activation. The account has zero input and output tokens per minute for both models on Mantle. AWS Support received separate requests for account access and test quotas of 50,000 input and 10,000 output tokens per minute per model. The requested input quota is below the measured size of a typical full Sol call. Both cases were unassigned after the 26 December follow-ups with the 403 request IDs. On 26 December, the [US cross-region test](../aws/campus/inference/us-access.json) found nonzero quotas for Luna and Sol 6.1, but the final requests both returned HTTP 403. Resolve account access before any rollout. Staging has processed no student data. Keep the current pilot on its existing Mac inference worker until cutover. Leave both Mac artwork consumers off. [Live sticker tests](../aws/campus/hosted/stickers-recheck.json) passed for a description-only pet and St. Louis. Photo-based pet delivery remains open. Verify the [separate ECS services](../aws/stickers/README.md#verify-the-aws-pet-worker) against stable hosted connections before cutover. The phone keeps rendering Music, Hobby and bundled artwork.

Plan for 1,000 registrations over four weeks. For normal traffic, test starting workers as jobs arrive, with two profile slots, one shared city slot and one private art slot. Stop idle workers once the queue drains. The budget includes a conservative scenario with all four running continuously. For a planned event with 50 completed imports in 30 minutes, rehearse with 22 profile workers and two city workers. Use five private art workers if everyone gets a custom image. Confirm the quotas and performance below before inviting that many students.

The estimate is **$1,984 for the first cohort**, or **$2,416 with one private image per student** in addition to shared city stamps. Large libraries and frequent reruns can raise this to **$5,317**. These are planning scenarios, including a reserve. No production route or billing configuration changed. The [first deployment](../aws/campus/first-run.json) left private images, seven-day logs and an idle cluster. The account reported 30 on-demand Fargate vCPUs in us-east-1 on December 26. The three test tasks needed 1.5 vCPUs. Recalculate and obtain sufficient quota before the event rehearsal.

**[Open the editable capacity model](campus-capacity.html)** to change enrollment, activation, image demand, photo volumes, model sizes, budget and event timing. It runs offline. The [regression checks](../tools/test_campus_capacity.mjs) use the same code and defaults.

## What moves

| Work | Today in Written | Campus deployment |
|---|---|---|
| Sign-in, profiles, matches, chat, checkout, storage and database | Supabase, including access policies and phone-facing RPCs | Keep the existing contracts and system of record. Test app capacity alongside imports. |
| Personality and Memories | A [Mac supervisor](../tools/internal_testers.py) discovers work. The [worker](../tools/personality_worker.py) uses a local cache and [CLI model calls](../tools/run_sol_analysis.py). | A private queue in Supabase assigns work to Linux containers on ECS Fargate. Amazon Bedrock runs Luna for photos and Sol for profile analysis and a separate optional hometown check. |
| Music, Hobby, character cards and existing stamps | [Music](../Written/Services/GardenMusicSticker.swift), [Hobby](../Written/Services/GardenHobbySticker.swift), [local art](../Written/Resources/origin-art.json) and [notebook assembly](../Written/Services/GardenNotebook.swift) use the phone. | Keep local rendering and fallbacks. Reopening the book and reprinting an approved design should cost zero model calls. |
| Home city (Origin) | The [city worker](../tools/origin_art_worker.py) reuses approved editions. The dedicated city key passed a model lookup. Worker access and dispatch are disabled. | A CPU service researches and paints one missing landmark per city, country code and style. Keep the lettered skyline while it runs. |
| Pet watercolor | Build 88 needs a prepared file. The [private queue](../supabase/migrations/0548_sticker_art.sql) and [archive broker](../supabase/functions/pet-archive/index.ts) are live on the pilot. The [request flow](../Written/Views/GardenPetControl.swift) requires owner consent. The separate pet key passed a model lookup. Worker access and dispatch are disabled. | A separate CPU service uses one matched Chewy or PetSmart portrait or a specific visual description with owner permission. Reuse only for that owner and unchanged input. |

Supabase Pro lists 100,000 monthly active users, 8 GB database disk, 100 GB file storage and 250 GB uncached egress [at the published rates](https://supabase.com/pricing). Those allowances say little about concurrent requests. The near-term risks are shared-IP login limits, large uploads, long model calls and duplicate paid jobs. Moving authentication or rebuilding database access rules would consume launch time without addressing those risks. Revisit individual services if measured database saturation persists after query and compute tuning, a residency requirement changes, or several months of transfer costs justify a move.

### The path of a student request

```mermaid
flowchart TD
    P["iOS · opt in and upload"] --> S["Supabase · frozen import"]
    S --> W["AWS · profile worker"]
    W --> L["Bedrock · Luna and Sol"]
    L --> V["Validate and publish once"]
    V --> R["Memories and local stickers"]
    V --> C{"New art eligible?"}
    C -->|Shared city| A["AWS · city worker"]
    C -->|Private request| B["AWS · portrait worker"]
    A --> O["OpenAI · image API"]
    B --> O
    O --> F["Review and save under correct access policy"]
    F --> R
```

The app can open Memories before either art queue finishes. Inference uses managed models. A GPU fleet would add fixed expense and a different model validation problem. The proposed image path preserves the existing OpenAI provider from AWS. An AWS-only data boundary would require a separately tested artist, reviewer and retention agreement before enabling that feature. AWS lists [Nova Canvas](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-nova-canvas.html) as retired and [Stable Image Style Transfer](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-stability-ai-stable-image-style-transfer.html) as legacy. Neither is a dependable new launch dependency.

## Basis for the estimate

Only aggregate diagnostic measurements are reported. The local runs include replays and different prompt versions. They establish a scale for planning. They cannot estimate a campus distribution, a production p95 or Bedrock speed.

| Observed locally | Evidence and implication |
|---|---|
| Seven completed Sol fusion calls | Median 243,074 input and 11,053 output tokens. Input range 230,578–272,357. One exceeded 272,000. Repricing these calls gives $0.61–$1.58 each, mean $0.78, before photos and art. |
| Five timing records for the global investigation | 184–346 seconds, median 301. These records may overlap the calls above. A separate long replay needed about 464 seconds and exceeded the normal 420-second timeout. |
| Four Luna batches of 25 images | Median 33,353 input, about 605 output and 29.9 seconds per batch. Smaller batches, text limits or different image detail change the count. |
| 928 staged JPEG files | Mean about 174 decimal kB. Use 175 kB per photo. Re-measure upload traffic, stored bytes and worker downloads independently. |
| New sticker artwork | No production rate or timing measurements. Model $0.40 and 120 seconds for a complete job including lookup, generation and review. Replace both after a metered trial. |

For the model call sample, pair explicit model starts with completed turns and reader completion by run and reader in [workload diagnostics](../tools/sol_workload.py). Exclude unlabeled and incomplete calls. Count total returned output once, including reasoning. Use uncached rates. Measure uncensored attempts, timeouts, partial charges and failures in the new pilot. The older 16,000-input budget assumption would understate a typical full investigation by about 15× in input tokens. A compressed replay estimated at 261,697 tokens reached 272,357 on the provider meter. Give the price threshold a safety margin.

### What costs money between imports

Standard Bedrock inference is billed by input and output tokens. Students reopening saved results generate no new model charges. A retry or scheduled analysis can incur charges even when the app is closed. OpenAI bills separate image requests. The database, retained images, logs and stored secrets can cost money between jobs.

[Fargate](https://aws.amazon.com/fargate/pricing/) bills from image pull through exit, including time spent waiting for providers or polling an empty queue. Linux has a one-minute minimum. At Northern Virginia rates a 1 vCPU, 2 GiB Linux x86 task and [one public IPv4 address](https://aws.amazon.com/vpc/pricing/) cost about $0.009 for ten minutes or $39.69 for 730 hours. Four continuously running workers of the sizes below would cost $122.72 including addresses. The [calculator](campus-capacity.html) estimates $11.34 if each of 1,200 profile runs and 350 artwork jobs gets its own task with 60 seconds of startup. That saves an estimated $111.38 before dispatcher costs. This comparison sits inside the operating allowance, so the forecast below stays conservative. Staging runs single tasks that exit. It has no automatic campus dispatcher.

For gradual enrollment, use a durable Supabase job and an independent wake-up signal. A worker cannot poll when none are running. Let a dispatcher start a bounded number of tasks, recheck for missed notifications and reconcile expired leases. Measure startup delay and test jobs arriving just as the last worker exits. Prewarm only for planned bursts. Include dispatcher costs and retries in measured spending. The queue simulation below assumes warm capacity.

### Four-week cohort

Assume 1,000 students all activate, with one original profile each and 200 additional full runs across the cohort. That is 36 new registrations and 43 runs per day on average. The main example averages 1,000 uploaded photos per participating student and 500 photos available to each run. **These are sizing assumptions.** The current [uploader](../Written/Services/LibraryPhotoUploader.swift) can keep uploading every authorized still. A page of 500 is a pagination size. The [cutoff](../supabase/migrations/0544_personality_photo_cutoff.sql) fixes the first available set, including zero. Late uploads do not produce another investigation automatically.

| First cohort cost | Calculation | USD |
|---|---|---:|
| Sol investigation | 1,020 typical calls at 243k in and 11k out, 180 large calls at 300k in and 20k out | 965.71 |
| Blind hometown | Allow one 10k in, 500 out call per run, even if some are skipped | 33.00 |
| Luna vision | 24,000 batches at 33.5k in and 625 out | 96.69 |
| New art | 250 unique uncached city editions plus 100 private portraits | 140.00 |
| Model reserve | 20% on those four rows for variation and retries | 247.08 |
| Supabase photo overages | 75 GB over the 100 GB included at $0.0213/GB. 105 GB of downloads fits within 250 GB before $0.09/GB overage. | 1.60 |
| Operating allowance | Includes the warm workers, one base Pro project and room for bursts, staging, SMS, monitoring, network, secrets, recovery and other traffic | 500.00 |
| **Launch month** | **$1.98 per registration** | **1,984.08** |

Rates per million tokens in US dollars come from the Standard Mantle in-region cards for [Sol](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-openai-gpt-6-2-sol.html) and [Luna](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-openai-gpt-6-luna.html). Sol costs $2.20 input and $11 output up to 272,000 input tokens. Above that, the **entire request** costs $4.40 input and $16.50 output. Short Luna batches cost $0.11 input and $0.55 output. The Standard US cross-region rates for [Sol 6.1](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-openai-gpt-6-1-sol.html) and Luna match those planning rates. Token volumes and output quality still require actual comparisons. [Sunburst pricing](https://developers.openai.com/api/docs/models/gpt-image-2.5-sunburst) is token-based. Check the current model rates before each event. Track the [pet model](https://developers.openai.com/api/docs/models/gpt-image-2.6-sunburst) separately and record reader, search and verification charges. The base 100 pet requests are a sensitivity assumption. Measure connected pet profiles, eligible references and opt-in rates separately. The $0.40 per new image is a planning allowance for generation and review. At 250 missing cities and 100 pet requests, including a 20% reserve gives separate monthly estimates of $120 for city and $48 for pet. Shared city editions and unchanged private reuses require no new render. Compare actual charges and retry counts with these estimates before increasing limits.

Two 1 vCPU / 2 GiB profile tasks and two 0.5 vCPU / 1 GiB art tasks running 730 hours in Northern Virginia cost about $108.12 in [Linux x86 Fargate](https://aws.amazon.com/fargate/pricing/) compute and $14.60 for [four public IPv4 addresses](https://aws.amazon.com/vpc/pricing/). With $25 for Pro, that is **$147.72 inside the $500**. The default event adds about $1.12 per hour while prewarmed. An itemized quote for the remaining $352.28 is still needed. Price NAT or private endpoints separately if used. Check existing organization usage, paid compute, log volume, SMS geography, backup storage and network charges before approving a ceiling. Excludes printing, delivery, labor, taxes and payment fees. A four-week cohort is charged to one planning month. Storage that persists continues to accrue afterward.

| Sensitivity | Total | What changes |
|---|---:|---|
| Shared stamps plus one private image for everyone | $2,416 | 1,250 new images. No extra profile runs. |
| Three private images per student | $3,376 | 3,250 images including city art. Each extra private image for every student adds $480 including reserve. |
| Two full runs per student | $3,292 | 2,000 investigations with one private image each. A changed report requires fresh permission before another pet render. |
| Large libraries and more image retries | $5,317 | 5,000 uploaded, 2,000 analyzed, 1,500 full runs, all large, 400 shared and 1,000 private at $0.70. Storage 875 GB and downloads 525 GB. |
| One thousand people ready simultaneously | $1,984 | Same cohort volume as base. Queueing and quota needs spike. Extra fleet hours draw on the operating allowance. |

With one private image per student and 250 city jobs, the $3,000 reference leaves about $0.79 per image job before reserve. At the base mix an extra full run costs about $0.91 before reserve and any new art. A new hometown or notebook open must never trigger a full profile rebuild. The calculator’s $3,000 comparison is an editable reference. No spending limit has been approved. Track actual dollars per completed investigation, per accepted image and per activated student.

## Capacity and admission control

### Scheduled campus sessions · 7e

**Decision, December 27.** Prewarm AWS profile workers about 15 minutes before a scheduled pilot session. Confirm ready capacity before invitations. Aim to pick up each ready import immediately. Measure upload, admission, queue wait, inference and publication separately. At the end of the session, stop accepting new jobs, drain authorized work and return to zero. Use on-demand workers outside events.

The [disabled release](../aws/campus/pool-release-verified.json) defaults to one task per profile. It now includes an [optional event pool](../aws/campus/profile/PROFILE-DEPLOY.md#scheduled-event-pool), a [bounded dispatcher](../aws/campus/profile/profile_dispatch.py) and a [worker](../aws/campus/profile/profile_worker.py) that runs each job in a separate child process. The image passed its destination scan and an offline two-job test in CodeBuild. An isolated Fargate event rehearsal remains open. Before using it, verify the following.

- Set a finite event window, worker count, starts per minute and compute budget. Verify headroom for the actual 1 vCPU and 4 GiB [profile task](../aws/campus/profile/release_profile.py), database connections, and approved Luna and Sol quotas. The older 2 GiB examples above are cost scenarios.
- Count only ready workers. Wait without holding a user ticket. Require a fresh dispatcher heartbeat, per-job authorization and a spending reservation for each pickup. Use fresh per-owner storage and provider state. Pause on throttle or stale heartbeat. Reconcile expired leases even when the pool is full.
- Stop admitting work before task expiry. Prove drain, emergency stop and return to zero. Stagger starts if fewer slots are ready than the measured arrival rate needs.

The [offline rehearsal](../aws/campus/recovery/README.md) tests the first 25 students. Eight and sixteen slots are scenarios. Choose the final count from hosted measurements under the approved limits. No live resources or enrollment were authorized by this decision.

### Planning assumptions

Count **ready imports**, independently of registrations. Start the compute clock when the server accepts the snapshot. Track the time from tapping Connect to acceptance separately. At 175 MB per student, a steady 5 megabits/s upload alone takes about 4 minutes 40 seconds. Fifty such uploads spread across half an hour average about 39 megabits/s in aggregate, before overhead and retransmissions. A 5,000-photo library can take over 23 minutes on that link. The snapshot can finish earlier.

The [simulator](campus-capacity.html) schedules first-in, first-out jobs on the next free worker. Typical service is 15 seconds of preparation, five waves of four 25-photo batches at 30 seconds per wave, 300 seconds of Sol and a 45-second allowance for the optional hometown check and completion. A large call takes 480 seconds for Sol. Mixing 15% large jobs gives **537 seconds per run**. Two workers can sustain about 9.4 runs/hour at 70% utilization, versus about 5.4/hour if the daily volume is concentrated in eight hours. For sustained events, round up arrivals/hour × mean seconds ÷ 3,600 ÷ 0.70.

| Synthetic workload | Profile slots | p95 queue | p95 ready | Last finish from start |
|---|---:|---:|---:|---:|
| 50 over eight hours | 2 | 0 | 11.5 min | 8 h 2 min |
| 50 over 30 minutes | 2 | 181.8 min | 190.3 min | 3 h 50 min |
| 50 over 30 minutes | 22 | 0 | 11.5 min | 40.9 min |
| 50 at once | 22 | 17 min | 25.5 min | 28.5 min |
| 100 over 30 minutes | 22 | 9.1 min | 18.1 min | 49.4 min |
| 50 large libraries over 30 minutes | 22 | 11.6 min | 30.6 min | 60 min |
| 1,000 at once | 22 | 381 min | 392 min | 6 h 52 min |

These are deterministic nearest-rank percentiles with evenly spaced arrivals, the assumed mix, prewarmed tasks, no retries and sufficient provider quotas. Real arrivals cluster. The 1,000-at-once case is an overload drill. Keep registration open where possible, display a durable queued status, stagger admissions and notify on completion. Avoid promising instant results.

**Sticker stress test.** At 120 seconds per image a worker completes 30/hour at full utilization. For the 50-in-30 event the base case produces 13 city jobs and five portraits. Two city workers and one private worker give a modeled two-minute p95 after profile completion. If every student requests a portrait, one private worker gives a 67.2-minute p95. Five give two minutes and require up to three private job starts/minute plus city work. These times assume one successful attempt. Validate the image, web and review limits separately. Queue delays must leave the notebook usable. If charging for a physical sticker, wait for approval of the final printable asset.

### Limits to verify before any event

| Resource | 50 over 30 minutes | 100 over 30 minutes | How to respond |
|---|---:|---:|---|
| Sol admission / output tokens per minute | 771,600 / 52,200 | 2,407,200 / 104,400 | Smooth starts and hold excess work. Check partial outputs. |
| Luna admission / output tokens per minute | 1,620,000 / 27,000 | 3,600,000 / 60,000 | Reduce per-profile parallelism first. Keep photo work fair across accounts. |
| Fargate On-Demand vCPUs with 22 + 2 + 1 tasks | 23.5 | 23.5 | Verify regional headroom for other workloads and deployments. With five private workers the fleet needs 25.5 vCPUs. |
| Sustained profile slots at 70% | 22 | 43 | The 100-import event will queue with 22. Rerun the forecast if raising concurrency. |

The table holds the fleet at 22 profile slots for token peaks. [Mantle quotas](https://docs.aws.amazon.com/bedrock/latest/userguide/quotas-mantle.html) apply separately by model, direction and region. Input admission includes requested output capacity. Simulate rolling 60-second peaks with 32k reserved per fusion, 4k per vision request and 2k per hometown request, then add 20% headroom. Count outputs at completion as an approximation. Measure actual streaming, unused reservation refunds and throttling in staging. Set explicit output caps and reject incomplete JSON. A simultaneous 50-import start with 22 slots peaks at 7.47 million Sol and 7.92 million Luna admission tokens/minute including headroom in this model. Share a rate limiter across tasks and cap starts at the **lowest** of budget, token capacity, database capacity and available workers.

The [published Fargate default](https://docs.aws.amazon.com/general/latest/gr/ecs-service.html) is six On-Demand vCPUs. Check actual account values. Target at least 32 available for the 25.5 vCPU case with a rollout limited to 125% and no competing workload. Verify subnet addresses, launch rates and image pulls. Prewarm 15 minutes ahead of scheduled events and confirm all workers are healthy. Otherwise re-evaluate every minute from backlog, oldest job, observed duration and arrival rate. Compare immediate exit with a ten-minute idle window. Only stop workers that hold no active job. Freeze scaling on provider throttling.

**Database size and request volume.** The base case creates up to one million upload objects and 500,000 current snapshot rows across the cohort. The large-library case creates five million objects and two million snapshot rows. [Snapshot metadata](../supabase/migrations/0544_personality_photo_cutoff.sql) includes JSON and joins Storage by owner, path and version. At the [city stamp limit](../supabase/migrations/0546_origin_art.sql), 250 unique 1 MiB prints could occupy 250 MiB of database space before overhead. The current pet queue keeps one owner PNG in PostgreSQL, up to another 100 MiB at base demand or 1,000 MiB if everyone requests one. Include base64 response size and repeat reads in egress tests. Benchmark the full row counts in staging. Measure database size and per-table size including indexes before and after 100 representative synthetic imports. Project incremental bytes per student to 1,000 with 30% headroom, add existing usage and check disk, query plans, cleanup throughput and pool capacity. The calculator prices file storage separately and assumes other usage fits the operating allowance.

**Campus Wi-Fi.** [Supabase Auth defaults](https://supabase.com/docs/guides/auth/rate-limits) include 30 SMS messages per project per hour, 30 requests per five minutes per IP for individual OTP endpoints and a separate token endpoint limit with a burst of 30. Even 50 phone signups can hit the SMS ceiling. Check project and provider limits, test Apple and Google sign-in and OTP behind a shared campus IP, include resends and keep abuse controls. Use synthetic SMS in rehearsal. A hundred successful signups still say little about profile throughput.

### Unified staging result

The [combined rehearsal](../aws/campus/joint/verified.json) used one synthetic import in written-replay. The signed-in client, automatic profile worker and two independent art workers ran on Fargate. The profile worker used simulated Luna and Sol 6.1 replies. The same receipt authorized a hometown edit and pet request. Live OpenAI calls produced a new St. Louis stamp and a description-based corgi watercolor. Each passed on its first attempt. Both PNGs reached the authenticated owner and matched the database bytes. A second account was denied. Removal and cleanup passed. The [test setup](../aws/campus/joint/README.md) is intentionally single-use. Its timings do not estimate real model latency or campus capacity.

## Implementation order

### 1. Establish a safe release boundary

- **Release owner.** Build 92 reached internal TestFlight and denied unenrolled analysis on an iPhone. A later build is needed for external testing. The [release paths](../semantic/docs/INTERNAL_RECALL_TESTFLIGHT.md) reserve 91 for internal campus testing and 92 for the separate [student archive](../tools/student_archive.py). The student build excludes internal recall, replay, staging, timing probes and physical orders. Check both archives, verify server-side invitation and source controls, and exercise the remote stop. Complete external [TestFlight](https://developer.apple.com/testflight/) review or an App Store release before student distribution. No archive command opens access.
- **Product and privacy.** The [current public disclosure](../web/en-us/privacy/index.html) describes server photo copies for internal testers. Update the app, store disclosures and website together. Record a versioned, revocable choice per source, processor, purpose, region and retention period before transfer. Separate account creation, private analysis, connected pet portrait or description, city art, sharing, printing and optional training. Follow [Apple’s review guidelines](https://developer.apple.com/app-store/review/guidelines/) and each source’s permitted use. Withhold sensitive or unapproved data by default. Declining photos must still allow a text-only experience.
- **iOS and backend.** Propose a visible first-run photo selection and byte limit. Explain any omitted content and allow an explicit later import. The unreleased [app configuration](../Written/AppConfig.swift) disables the retired API Gateway. [Submission, queued replay and debug probes](../Written/Services/SemanticIngestionService.swift) leave that endpoint unused. Supabase archive uploads remain independent. Installed clients may still send eligible records and Supabase bearer tokens to the old endpoint. Verify the release on-device, retire affected builds and never redirect their queued data to staging. The [historical deployment notes](NEXT-STEPS.md) do not prove current state.
- **Operations.** Confirm the Supabase region, plan, schema, RLS, usage, auth settings and backups. Compare the live migration ledger against [deployment notes](../supabase/DEPLOY.md). The pilot records 0540–0550 and two campus overlays while 0537–0539 remain local. Apply only reviewed additive changes to a staging clone with synthetic fixtures first. Avoid an indiscriminate migration push.

#### Draft student disclosure for review under 8a

> Joining the Written campus pilot is optional. You can use text only. If you choose Photos, select up to 25 still images and tap Upload. Written saves smaller copies, up to 1 MB each, in private US storage with dates, favorite status and available place names. Granting full photo access does not select your whole library. Your previous uploads remain stored until removed. Use Disconnect all to remove your imports.
>
> Before analysis, review the list of connections in Grow. If you approve, Written sends your saved Personality reply, records from the listed connections, prior confirmations and eligible uploaded photos to Amazon Bedrock in the United States. The models can read text in photos. They prepare private Memories and questions and may suggest a hometown. A photo still uploading at the cutoff will not enter that analysis. Permission for the import lasts up to two hours. It does not set the retention period for saved files. You can stop pending analysis in Grow. Stopping cannot undo requests already sent.
>
> If enabled, custom stickers use a separate OpenAI service. A city stamp uses a place name and may be reused by others from the same city. A pet painting uses the eligible pet photo or description you approve. You decide whether to open a sticker draft in Instagram. Physical orders and free packs are unavailable in this pilot.

Before publishing, verify per-source permissions, permitted processing regions and
retention periods for each provider, stored inputs and derived output. Reconcile
the photo section, processor table and retention table in the
[public policy](../web/en-us/privacy/index.html) and the App Store disclosures.
Keep separate Health and Location connections out of the student import until
reviewed. Location labels in photo metadata require their own disclosure.
The picker limit is per selection. It cannot enforce a per-account spending limit.

### 2. Make work recoverable across machines

- Keep `private.personality_jobs` authoritative. Add private execution records keyed to job, owner, import, revision, snapshot digest and pipeline version. Store route, lease token, increasing attempt generation, expiry, next eligible time, attempts, progress and receipt. Enforce one active execution per revision. Update the Mac selector and publisher to honor route ownership **before** enabling AWS. A file lock or [process semaphore](../tools/incremental_sol.py) cannot coordinate the fleet.
- Claim one eligible job with an indexed, short [SKIP LOCKED transaction](https://www.postgresql.org/docs/current/sql-select.html). Commit before downloading files or calling models. Heartbeat every 30 seconds on a 120-second lease. Reject stale tokens on every write. Support cancellation and graceful draining. Use jittered backoff for transient failures, respect Retry-After, and quarantine after three attempts. Permanent consent, validation and authorization failures stop immediately. Use the existing city-specific retry policy below.
- Recheck owner, current input, access, deletion and consent before each paid step and again under the publication lock. Preserve [stable input checks and atomic publication](../tools/personality_worker.py) for claims, evidence, answers, cards, Origin and receipt. A stale job can never overwrite a new report or cleared hometown. Preserve the 30-distinct-card threshold. The phone must reopen the same receipt on retry.
- Checkpoint authenticated, encrypted results per owner, import, source revision, exact input, schema, model and prompt. Revalidate citations on reuse. Expire scratch space and cancel/purge derivatives on disconnect or deletion. Keep explicit hometown choices under [0547](../supabase/migrations/0547_memory_hometown.sql). One committed result is enforceable. A crash after a provider charges can still create a duplicate bill. Record request IDs and reconcile ambiguous outcomes before retrying. Add a transactional outbox and SQS only if measured database queue contention warrants it.

### 3. Move inference onto AWS

The [one-job worker](../aws/campus/profile/README.md) and automatic dispatcher ran in isolated AWS staging with hosted Supabase Auth, private Storage, a lease-checked archive broker and a scoped database login. The [26 December test](../aws/campus/profile/dispatch-verified.json) used a signed-in Fargate client and simulated model replies. After fixing an SDK preflight failure, one queued import reached a committed receipt in 27.4 seconds from the successful dispatch signal. This excludes time before dispatch and any real model latency. The [campus admission rehearsal](../aws/campus/joint/routed-verified.json) then verified signed-in approval, AWS processing and repeat sticker retrieval with synthetic data and simulated providers. The [pilot release procedure](../aws/campus/profile/PROFILE-DEPLOY.md) keeps the new route disabled. On-device release verification, live inference, measured capacity and multi-worker failover remain open.

- Package a pinned, non-root Linux x86 image in ECR. Use infrastructure as code for separate staging and production ECS services across two availability zones in `us-east-1`. Assign dedicated [task roles](https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task-iam-roles.html), separate image-pull roles, no inbound listeners, restricted outbound routes and verified TLS. Use Secrets Manager for narrowly scoped non-AWS credentials. Never ship a developer login, local cache key, project management token or blanket storage key to a task.
- Replace [local secret and storage discovery](../tools/private_storage.py) with a lease-checked broker for short-lived file access. Restrict each DB role to required functions with pinned search paths and explicit grants. Issue access only to the pinned manifest. Use [pooled connections](https://supabase.com/docs/guides/database/connecting-to-postgres), no session-dependent state in transaction mode, no open transactions during inference and a hard aggregate pool limit based on measured spare connections. Verify unrelated accounts cannot read each other’s data.
- Replace CLI execution behind the [existing wire validation](../tools/sol_wire.py) with signed, role-based Bedrock requests. After AWS confirms access, test the US Runtime route in the [worker instructions](../aws/campus/profile/README.md#model-selection). Separately verify the regional path `https://bedrock-mantle.us-east-1.api.aws/openai/v1/responses` with `openai.gpt-6-luna` and `openai.gpt-6.2-sol`, strict schemas, explicit output caps and [store disabled](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-responses-api.html). Verify all retention, abuse review, caching and logging settings. Do not assume zero retention. Preserve reasoning settings and blind separation. Test Linux OCR against the Mac path in [source preparation](../tools/prepare_internal_recall.py).
- Stream with separate idle and total deadlines. Start staging with a 12-minute Sol ceiling and a 45-second optional [hometown check](../tools/origin_match.py). Keep leases alive independently. If the blind check times out, leave inference blank and finish the profile. On a failed global call keep the previous valid result. Alert near 250k estimated input. Above the budgeted tier, queue for explicit admission or apply only validated, lossless compression. Never silently discard evidence to meet a cost target.

### 4. Ship sticker generation independently

The [artwork image](../aws/stickers/Dockerfile) and [dispatcher](../aws/campus/dispatch/README.md) support independently bounded workers. [Staging delivery](../aws/campus/joint/pet-delivery-verified.json) reached an iPhone with a description-based portrait after manual refresh. A [synthetic photo](../aws/campus/joint/photo-rehearsal-verified.json) passed server-side. The pilot now has 0549, 0550, the closed overlay, digital-only checkout restrictions and the [reviewed worker rebuild](../aws/campus/release-verified.json). Both artist keys are intentionally empty. Live retailer consent, automatic photo delivery and revocation on a signed iPhone remain open.

| Stage | Shared home-city stamp | Private pet watercolor |
|---|---|---|
| Eligibility | Use [0547](../supabase/migrations/0547_memory_hometown.sql) and a current report. Edits override suggestions. Clearing suppresses the sticker. | [0548](../supabase/migrations/0548_sticker_art.sql) requires a connected pet profile and an explicit grant for the current inputs. Purchases alone never qualify. |
| Generation | Reuse a bundled or shared edition first. Send only the place and approved style inputs for landmark research, illustration and review. A country code disambiguates places. Hold unresolved cities. | Verify the archived profile, screen one matching photo or a specific description, paint the pet and review the result at two sizes. The external screening step receives the sanitized reference. |
| Delivery | Check the spelling, landmark, style and paper edge. Publish a 384 × 576 PNG. Refresh while the notebook is open and on reopening. | Return a 512 × 512 PNG only through the owner's authenticated RPC. Label photo or description. Allow cancellation and removal. No shared portrait cache. |
| Reliability | Recheck demand before each paid step. Enforce a shared lease per place and style. | Recheck consent, current inputs and lease at each paid step and on publication. Disconnect or report replacement invalidates the grant. |

The [benchmark](../tools/bench_sticker_finish.py) measured median local CPU finishing of **71 ms per city** and **26 ms per pet** on the Mac, 12 samples each using bundled city panels and a synthetic silhouette. The portable path also reproduced all four bundled stamps pixel for pixel from their original panels. Neither measurement includes model calls, OCR, database or network activity. Keep the 120-second job allowance provisional. Re-run on Linux, check representative new art, and measure each external stage before adjusting worker counts.

Before campus release, verify the [OpenAI data controls](https://developers.openai.com/api/docs/guides/your-data) for search, images and review, record the applicable permission and retention terms, and test revocation across devices. Enforce per-account limits and an edit delay for new home cities, separate queue budgets, deletion reconciliation and a stop switch. The current attempt limits alone cannot cap spending across many new places or changed reports.

**Before taking money**, freeze the owner-approved printable asset, exact design version, digest and order ID. Verify dimensions against the printer’s trim, bleed, resolution and color requirements using a physical proof. A notebook preview or Story export cannot establish print readiness. Enforce a single fulfillment per confirmed payment or eligible complimentary order, including webhook and app retries. Never substitute a newer hometown or regenerated portrait after approval. The current [checkout](../supabase/functions/sticker-checkout/index.ts) uses sandbox payment settings. Keep live sales gated separately from digital stickers.

## Launch rehearsal and rollout

| Stage | Owner and execution | Evidence required to advance |
|---|---|---|
| Before the first cloud transfer | Release and infrastructure owners inventory live resources, region, prices, limits, signed build, legal disclosures, secrets and restore path. | A tested stop switch, a recorded budget decision, a verified data-flow inventory and a separate staging environment. |
| Synthetic staging | Backend runs two or more competing workers against one ticket. Exercise crash before and after each paid call, lost heartbeat, revoked consent, updated home, disconnect, duplicate upload, API 429, partial output and storage failure. | Zero duplicate publications, unauthorized reads, stale writes or recurring bills on baseline replay. Leases recover, partial outputs stay private and failures are visible. |
| Metered canary | After spend approval, use 20 synthetic profiles covering text only, 25, 500 and 2,000 photos, short and long Sol prompts. Include 20 genuinely new city editions, 20 repeated requests and 20 approved synthetic pet inputs. | Reconcile per-stage tokens, provider charges, peak memory, bytes, OCR, accepted images, retries and timings. Compare grounded claims, answer carryover, vetoes and playable cards with current fixtures. Record human review of every image. |
| Load rehearsal | With stub models, seed 1,000 synthetic owners. Run 50 ready imports/30 min, 100/30 min, 50 at once and 1,000 at once. Repeat with production-like timings, retries and provider caps. Use an approved small real-provider run to validate actual admission. | Publish the measured latency distributions, quota headroom, spend, backlog recovery time and restore drill. Never send 1,000 paid model requests as an unmetered load test. |
| Internal to campus | Start with 25 permitted testers. Move to 100, 250, 500 and 1,000 total students using a stable account cohort. Enable inference, shared art and private art with independent flags. | Observe at least a day and a complete busy window per step. Recalculate from observed libraries and usage. Hold expansion whenever a gate fails. |

During rehearsal add 100 concurrent foreground sessions browsing profiles, chat and Memories. Use a synthetic account per session, a profile read every 10 seconds and a chat send every 30 seconds. Exercise cold and warm caches, reconnects, push delivery and a simultaneous sticker drop. Rehearse shared Wi-Fi login separately. At the [current polling interval](../Written/ViewModels/DistillViewModel.swift), 50 pending devices mean about 8.3 status requests/s and 1,000 mean 167/s. Add jitter, back off while queued, suspend background polling and fetch the receipt on resume. Load-test the [photo uploader](../Written/Services/LibraryPhotoUploader.swift) with slow networks, app suspensions and 0, 501 and 5,001 assets. Bound per-device parallel transfers and measure memory before raising concurrency.

### Proposed release gates and response

- **Correctness.** Any cross-account delivery, consent bypass, lost answer, stale publication, wrong billed design or duplicate order stops the affected path immediately. Test old and new clients against the same additive schema. Confirm isolation through logs, object access and database contracts.
- **Experience.** During the 50-in-30 rehearsal target p95 queue ≤2 minutes, p95 accepted-to-profile ≤15 minutes and p95 new art ≤8 extra minutes. Track signup-to-acceptance separately. Require ≥99% terminal success for valid jobs over a meaningful sample, count failures individually in small cohorts, and report all rejected images. Measure first visible profile ≤2 seconds p95 on campus Wi-Fi and ordinary app RPCs ≤500 ms p95 with <1% server errors. In overload require durable acknowledgments, visible queueing and eventual reconciliation.
- **Operations.** Emit counts and histograms by stage, model and version. Monitor oldest work, queue depth, retries, token admission, cutoffs, paid attempts, cost, cache hits, storage, CPU, memory, DB pool, auth 429s and deletion lag. Keep raw inputs, signed URLs, identities, hometowns and model output out of logs. Alert on provider throttles >1%, app errors ≥1%, or CPU/pool use >70% sustained for five minutes. Assign a responder before opening the cohort.
- **Spend.** Once a budget is approved, reserve estimated worst-case dollars per job atomically before calling providers. Reconcile metered usage. Alert at 70%, pause optional rerenders and expansion at 85%, stop new paid work at 100% including reservations. Preserve account access, saved results, orders and deletion. Treat billing alerts as a second check. Check spending daily during rollout.
- **Rollback.** Stop admissions by queue or cohort. Fence the deployment by advancing the execution generation. Drain safe jobs or let leases expire, then reconcile receipts, provider IDs, outstanding orders and deletion requests. Restore the last verified container and routes with the same schema. Resume only uncommitted, still-authorized work for a small cohort. If no safe worker is available, stay queued. Never silently redirect campus data to a Mac. Rehearse stopping new paid calls within five minutes and resuming healthy work within 30 minutes.
- **Recovery.** Take and test database backups before schema changes. [Supabase database backups exclude Storage objects](https://supabase.com/docs/guides/platform/backups). Verify approved backup or regeneration of order assets and source objects separately under their retention policies. Restore into an isolated environment, reapply deletions and revocations first, then reconcile payments and report receipts. Propose ≤24 hours of potential loss for reconstructible data, reconciliation of every accepted order and a four-hour restore target. Require tested recovery or tighten backup frequency before sales.

### Verification and open decisions

Run `node tools/test_campus_capacity.mjs` from the repository root. It exercises both price tiers, rolling token windows, FIFO queues, the artwork bottleneck, zero-photo and inactive cases, all four presets and input validation. These are offline calculations. The live artwork samples establish feasibility only. Bedrock inference, campus network load and Supabase stress tests have yet to pass. Recheck prices and applied quotas immediately before purchase.

The [local queue rehearsal](../aws/campus/queue/README.md) passed stalled-worker recovery, isolation, stale-result rejection, withdrawal and bounded retries in a single in-memory database. The dispatchers passed a combined hosted rehearsal with a simulated profile provider. Next, verify normal app RPCs on a signed iPhone with exclusive routing and live model access. Kill one worker mid-run, confirm recovery and verify that the other queue continues delivering. Before enabling real users, record actual account quotas, permission scope, the approved monthly ceiling, the per-student photo policy and whether every student receives a private image. Treat missing approvals or failed gates as reasons to hold only the affected capability.
