# Written artwork workers

The pilot has 0548, the pet-archive broker and 0549 with dispatch off. Build 88 predates the pet control. Mac artwork remains inactive. The [automatic dispatch test](../campus/dispatch/README.md) uses a separate project, short-lived test accounts, verified worker sources in a pinned Fargate test image and one-minute demand checks. The phone uses ordinary authenticated Supabase requests. Pet photos come from linked Chewy or PetSmart profiles. Keep the pilot unchanged until 0549, the production worker image, broker, activation checks and signed iPhone have passed together on a matching staging app stack.

## Where the work runs

| Sticker | Input and work | Reuse |
|---|---|---|
| Toon | The phone selects Gunner or Nomad using the existing draw. | Bundled art |
| Music | The phone chooses a supported genre from recordings and renders the lettering. | Local |
| Hobby | The phone chooses an eligible activity and renders its label. | Local |
| Origin | The synced home city resolves a bundled or approved city print. On a miss, the worker researches a landmark, requests art, reviews the result and applies the perforated edge. | One edition per normalized city, country or territory code and style. The country helps locate the city. |
| Pet | The owner authorizes one abstract watercolor from an eligible Chewy or PetSmart profile. The worker selects a linked portrait first, otherwise a sufficiently detailed description. | Private to one owner and current input. A changed report or capture needs fresh permission. |

The [pet artist](../../tools/pet_artist.py) uses the approved version 2 abstract watercolor for every species. There is no sample image in the worker. A photo guides likeness and pose. A specific description yields a representative painting labeled as such. Check a full-size 512 px cutout and the 112 px preview. Preserve real asymmetries without adding missing ear tips or marks. Purchase history, generic species labels and unverified profile sources do not qualify.

The finisher expands the painted silhouette by three pixels, rejects disconnected pieces and fills enclosed white reserves with paper. Only the paper edge controls final transparency. The exterior stays transparent around open contours, including between the ears. Both review views show this finish against gray. A connected shape still needs all five independent review checks to pass.

The [phone retry](../campus/joint/phone-live-verified.json) failed only the cutout review. Its original pixels and the specific reason are unavailable. An earlier [approved synthetic corgi](../campus/joint/verified.json) had 197 detached pixels at alpha 1–3 of 255. An offline replay of a separate description-only tabby draft reproduced faint exterior specks with the old finisher. The new output had no detached pixels at either size. These observations establish a rendering defect without establishing why the reviewer rejected the phone result. The [offline tests](../../tools/test_pet_artist.py) cover a translucent wash, open ears, a white reserve, isolated marks and review refusal.

The [27 December artist rehearsal](../campus/joint/pet-rehearsal-verified.json) passed all five checks on one fresh fictional corgi. The isolated Fargate task verified a transparent 512 px PNG and discarded it. Phone delivery and the success rate across different pets remain unverified by this run.

The [artwork queues](../../tools/sticker_worker.py) run independently of profile inference. Deploy separate ECS Fargate services for private pet art and shared home-city stamps. Each service calls external model APIs. Give each task its own database credentials and provider key through AWS Secrets Manager. Keep both artwork keys off the Mac.

## Prepare staging

1. Use an isolated project with the pilot schema through 0547, both `public` and `api` exposed to their intended Data API roles, and `private` unexposed. Review and apply only [0548](../../supabase/migrations/0548_sticker_art.sql) to that baseline. The pilot has gaps in its ledger. Run the [contract](../../supabase/tests/0548_sticker_art_contract.sql) in a disposable database.
2. Deploy the [archive broker](../../supabase/functions/pet-archive/index.ts) to the matching staging ref with `supabase functions deploy pet-archive --project-ref "$STAGING_REF" --no-verify-jwt`. The endpoint authenticates a short-lived ticket against the current grant and exact owner capture on every file fetch. Keep the service key in the function. Redact request headers, paths, bodies, DB parameters and provider errors from logs.
3. Provision two independent non-admin login roles without table access or role inheritance. Use a secret manager for credentials. Grant only the following worker functions, then check the roles cannot read private tables or execute the other queue's functions.

```sql
grant usage on schema private to written_origin, written_pet;
grant execute on function private.lease_origin_art(), private.origin_ticket_current(uuid),
    private.finish_origin_art(uuid,text,bytea), private.fail_origin_art(uuid) to written_origin;
grant execute on function private.lease_pet_art(), private.pet_ticket_current(uuid),
    private.finish_pet_art(uuid,text,bytea) to written_pet;
```

4. Each process takes `SUPABASE_URL=https://<ref>.supabase.co`, its own `WRITTEN_DATABASE_URL` for the same project and **one** dedicated provider secret. Set `sslrootcert` to the mounted trusted CA if the system root store lacks it. The worker uses TLS hostname verification, supports the transaction pooler and releases connections between steps. Keep secrets out of the image, phone, source and launch plist.
5. Build the updated internal iOS client with `WRITTEN_INTERNAL_RECALL` for a staging account. Keep the flag off in public builds. Confirm content permissions, provider retention and a spend limit before live calls. The watcher can pick up **existing** eligible home cities as soon as the Origin key is enabled.

| Service argument | Provider key | Defaults | Work per new request |
|---|---|---|---|
| `origin` | `WRITTEN_ORIGIN_API_KEY` | `gpt-5.4`, `gpt-image-2.5-sunburst` | Web search, edit and independent review. No model calls for a bundled or cached print. |
| `pet` | `WRITTEN_PET_API_KEY` | `gpt-5.4`, `gpt-image-2.6-sunburst` | Screen the reference, edit or generate a transparent image and separately review likeness, watercolor technique, abstraction, cutout and thumbnail readability. |

## Verify the AWS sticker workers

Run the [worker image](Dockerfile) as a one-off ECS task with the staging pet service's network and secrets. Override the container command with `["pet", "--check"]`. The image already specifies the Python entry point. This checks database grants, rejection of a fictional archive ticket and access to both model records. It does not lease work or advertise availability. Reserve `--once` for a live worker because even an empty poll advertises availability for up to 16 minutes.

With the matching Origin task and its dedicated credentials, use `["origin", "--check"]`. It verifies the four stamp functions, checks that the role cannot lease pets and reads both model records. Both probes reject any grants to the other worker’s ticket functions. Neither creates an image or leases a job. The separate [release task generator](../campus/dispatch/release_workers.py) renders both definitions offline with no schedule.

A successful check cannot confirm image generation, budget, or a valid archive download. In the isolated staging project, enable the pet worker and exercise the updated internal app with two synthetic accounts. Use a matched photo for one and a specific description for the other. Verify the two private results, an idempotent repeat request, cancellation, removal and a denied cross-account read. Measure elapsed time and provider charges. Test a previously unseen home city separately and verify a second request reuses its print.

An eligible owner opens the notebook sticker page and selects **Make my pet sticker** and **Allow and create**. A network retry never repeats an opt-in or a removal. A failed portrait capture or the same photo assigned to different animals requires a corrected import.

## Run one queue per process

Build from the repository root using the [pinned dependencies](requirements.txt) and the [image manifest](Dockerfile). The Linux worker uses the [portable finisher](../../tools/finish_origin_art.py) for city art. Independent model review must confirm the lettering.

```sh
docker build --platform linux/amd64 -t written-stickers -f aws/stickers/Dockerfile .
docker run --rm --network none --entrypoint python \
  -v "$PWD/tools/bench_sticker_finish.py:/app/tools/bench_sticker_finish.py:ro" \
  written-stickers -B tools/bench_sticker_finish.py --rounds 3
```

For [automatic dispatch](../campus/dispatch/README.md), deploy one immutable task definition per lane with `["origin", "--drain", "1"]` and `["pet", "--drain", "1"]`. A task exits on an empty queue and processes at most the configured number of leases. The dispatcher admits pets only after a successful service check and a recent heartbeat. Verify the pooler certificate with `sslrootcert=/app/aws/ingestion/supabase-ca.pem` in the database connection string. The older commands without `--drain` continuously poll and incur idle compute charges. Do not run both modes at once on the same queue.

## Check the handoff and rollback

- Run `PYTHONPATH=tools python -B -m unittest test_pet_reference test_pet_artist test_sticker_worker test_origin_art test_origin_finish`, `node --test tools/test_pet_archive.mjs` with Node 24 and `python -B tools/bench_sticker_finish.py` without credentials. On macOS also run the Swift checks in [test_term_policy.sh](../../tools/test_term_policy.sh).
- Test a bundled city, one unseen city shared by two accounts, an ambiguous place, a spelling error and a change or clear during generation. The lettered skyline remains available while a new edition is pending. A clear suppresses the stamp. Another current requester can still justify finishing the shared edition.
- Test a matched portrait, a description, purchases alone, a wrong pet, an interrupted archive, a repeated request, a changed capture, another account and a disconnect mid-job. The [selector](../../tools/pet_reference.py) checks hashes and profile identity. It accepts JPEG, PNG or WebP references up to 8 MiB. A corrupt or rejected portrait cannot silently become a guessed likeness. The screening model sees a metadata-stripped photo before it can reject people or products. No order history goes to the artist.
- Verify the [notebook](../../Written/Views/GardenPetControl.swift) asks first, shows the source, restores the same sticker on another signed-in device and removes it on refresh after cancellation. Removal clears the stored watercolor and prevents a repeat on unchanged input. It cannot recall an external request or a previously exported image. No pet control appears for a new request until a configured worker polls. After its last poll the availability signal expires within 16 minutes.
- Both queues use 15-minute leases with up to three attempts. Explicit retry delays are 5 and 30 minutes. A worker crash can incur another provider charge even though only one result is published. Rehearse expiry and stale callbacks before launch. Stop the affected service and disable its key to halt new paid work. To close new pet requests immediately after stopping every pet worker, a database operator can run `delete from private.pet_art_service`. Leave existing receipts and removal available. Reconcile pending tickets and charges before restarting.
- Verify real art quality, latency and cost on authorized synthetic inputs before opening a cohort. Keep sales gated until order assets, approvals, deletion and physical proofs are verified.
