# Recovery drills · 7c and 7d

On December 27, 2026 both [recovery tests](test_recovery.py) passed locally against the campus profile and sticker SQL from `ab23813`. The 38 admission, dispatch and worker checks, 12 pilot artwork checks and 13 provider transport checks passed separately in their respective test configurations. No pilot access, provider calls or real records were used.

## Reproduce

Use Python 3.12 with the profile test dependencies and Node with PGlite 0.3.15. Set `WRITTEN_PGLITE` to the local package's `dist/index.js`. Run from the repository root before adding the dispatch directory to the import path.

```sh
export PYTHONPATH=.:tools:semantic/src:aws/campus:aws/campus/inference:aws/campus/profile:aws/campus/artflow:aws/campus/integration
AWS_EXECUTION_ENV=AWS_ECS_FARGATE AWS_REGION=us-east-1 WRITTEN_PROFILE_MODE=campus-us-sol61 \
  python3.12 -B -m unittest discover -v -s aws/campus/recovery
```

Expect two passes. The simulated failures log rejection, timeout and incomplete output. The [database bridge](snapshot.mjs) creates a fresh in-memory database and takes no connection string. All database and archive copies disappear when the processes exit.

## What passed

- Missing archive bytes before a submission allowed a safe retry. Throttling, a timeout and an incomplete response each left one submission on hold without publishing or retrying. A second worker could not take the same lease.
- Closing new admissions let an accepted profile drain. An emergency stop denied profile and artwork leases. Five stale profile tickets lost access to renewals, archive reads and new sends. A city ticket was denied immediately and the drill accelerated its expiry before resumption.
- The drill restored a compressed PostgreSQL data directory into a new PGlite instance. It rejected a mismatched backup digest. It restored a separate ZIP of synthetic object bytes against an owner, version, size and digest inventory. Missing, corrupted and deleted files failed the inventory check.
- The first transaction after restore closed dispatch and paused all routes. The drill replayed an account deletion and a withdrawal twice. It restored 10 of 14 object files, excluding both affected accounts. One old receipt remained readable. Only one verified pre-submission grant resumed, producing one new receipt. Both owners were denied access to each other's claims. Final launch and call allowances were zero.

## Hosted synthetic exercise

On December 27 [the isolated Supabase run](hosted-verified.json) used private test schemas, synthetic jobs, the profile spending trigger and selected functions from [spending.sql](../budget/spending.sql). Seven three-unit reservations filled the 21-unit budget. Student and total limits, optional art reserve floor, pause, receipt deduplication and conflict rejection all held. No provider was called.

We exported the seven records and the reservation ledger, recorded separate evidence after the snapshot, then restored into a different private schema with all access disabled. One final two-unit receipt replaced a three-unit reservation. The ledger matched all seven source entries at 20 units of exposure. Two uncertain attempts remained on hold. The restored profile and file inventories both excluded deletion and withdrawal. Anonymous file download was denied. Wiping, restoring and reading back five of seven private synthetic objects took 116.51 seconds. All five matched their original bytes. Verified zero temporary schemas, buckets and files afterward.

This covered logical recovery on hosted infrastructure. It did not test full project replacement, platform backup availability, provider receipts, a paid restart or production recovery time.

## Recovery limits

**A snapshot can show zero submissions after a call has already left the worker.** One simulated submission happened after backup. The restored row showed zero while the retained incident ledger showed one. Both this import and an earlier uncertain submission stayed on hold. Require independent evidence covering the entire rollback interval before retrying any job.

Before relying on a full restore, verify the platform backup and restart procedure in a separately authorized recovery environment. Keep client and worker access closed until deletions and withdrawals have been replayed from a separate durable record, inventory verified and provider usage reconciled. The original local drill used an in-memory incident ledger, synthetic account deletion, serialized SQL, simulated provider replies and accelerated lease clocks. It cannot establish hosted backup availability, real concurrency, cloud rollback timings or recovery targets. Follow the [profile recovery steps](../profile/PROFILE-DEPLOY.md#controlled-activation-and-recovery) and [artwork stop procedure](../dispatch/README.md) for an authorized exercise. Keep the pilot disabled.

## 7e · Admission and reconnect rehearsal

With the same environment, run [cohort.py](cohort.py) from the repository root.

```sh
AWS_EXECUTION_ENV=AWS_ECS_FARGATE AWS_REGION=us-east-1 WRITTEN_PROFILE_MODE=campus-us-sol61 \
  python3.12 -B aws/campus/recovery/cohort.py --pglite "$WRITTEN_PGLITE" --compare-spending
```

For 16 independent PostgreSQL sessions use `--pg-bin "$(pg_config --bindir)"` instead of `--pglite "$WRITTEN_PGLITE"`. The [local database runner](../profile/rehearse_admission.py) creates a temporary cluster listening on a private Unix socket. Use an unprivileged user and no PG environment settings. [The operations suite](../../../tools/test_campus_operations.sh) now runs the comparison in both modes.

The native and PGlite operations runs use `--compare-spending --repeat-pairs` to retain three fresh trials per configuration. Order reverses on the second pair. Each result includes end-to-end admission p95, time waiting for a connection and time using it. The two component percentiles cannot be added. All misses remain visible even when correctness tests pass.

[Hosted results](hosted-verified.json) are separate. Invoker-only copies of the admission routines used synthetic identities within rolled-back transactions. A single session admitted 119 of 1,000 text requests on the first pass. All 1,000 were admitted and withdrawn over nine waves. For 100 owners with spending and 2,500 modeled photo records, all reconnects preserved the reservations and all foreign reads returned absent. The per-call p95 was 11.609 ms in series. These timings exclude client queuing, upload and network latency.

Each of two waves submits 50 simultaneous requests for 25 synthetic photo records per owner. The test repeats the same 100 accounts in a fresh database with [spending controls](../budget/spending.sql) installed before seeding. The fixture has exactly three arbitrary accounting units per student. Retries and withdrawal must leave one unsettled reservation per student, 300 reserved calls, 2,500 frozen records and no submissions. All 100 cross-account reads must return absent.

The previous native PostgreSQL run on `8f6db03` measured 751 and 437 ms p95 against the proposed 500 ms target. In the new source, [admission and withdrawal](../profile/admission.sql) check that a valid reply exists without computing a full input revision before the photo selection is frozen. The job still pins the final revision. The [next native run](https://github.com/Shinghei98/Written/actions/runs/52120207193) measured 307 and 176 ms with spending, versus 449 and 809 ms without. Recheck variation across fresh clusters before considering the latency target stable.

| 27 December local PGlite 17.5 run | First 50 p95 | Second 50 p95 |
| --- | ---: | ---: |
| Updated eligibility check | 215 ms | 155 ms |
| Same check with spending controls | 268 ms | 205 ms |

Three additional comparisons rotated the order of the original, optimized and optimized-with-spending runs in fresh databases. The median of their first-wave p95 results was 517, 245 and 228 ms respectively. Second-wave medians were 468, 157 and 173 ms. Small timing differences between the optimized variants can reflect run-to-run variation.

This is a serialized, single-connection test with simulated metadata. It cannot establish multi-session or hosted latency. In the separate [1,000-owner overload](../profile/ADMISSION-REHEARSAL.md) the first burst took 766 ms p95. It admitted 119 and returned unavailable to 881. All were eventually admitted over nine waves as earlier accounts withdrew. This measures admission only.

### Prewarming decision and rehearsal

The [event plan](../../../docs/CAMPUS-AWS.md#capacity-and-admission-control) calls for ready workers before scheduled arrivals. The [offline reuse test](test_warm_pool.py) starts eight threads before queuing 25 simulated imports, with fresh worker state for each job. It checks one reservation and receipt per account, replay of lost acknowledgments, access isolation and retirement of tickets. Only the previous dispatch signal timestamp is accelerated. The worker authorization, consent, lease and spend checks remain active. No live models or ECS tasks are used.

Run the [queue model](warm_capacity.py) with and without a global start limit.

```sh
python3.12 -B aws/campus/recovery/warm_capacity.py
python3.12 -B aws/campus/recovery/warm_capacity.py --starts-per-minute 1
```

With the older planning assumption of 537 seconds per profile, eight ready slots and 25 evenly spaced imports in 30 minutes yield zero simulated p95 queue time. With 25 simultaneous imports and sixteen slots the projected p95 wait is 537 seconds. With a one-start-per-minute limit, even sixteen ready slots and 45-second jobs give 1,128 seconds p95 for 50 evenly spaced arrivals in 30 minutes. The extra 60 seconds in the one-shot baseline below comes from missing the first tick. These scenarios assume no provider stalls, retries or task rotation. The live worker still exits after one attempt.

**Pacing decision.** The [proposed targets](../../../docs/CAMPUS-AWS.md#proposed-release-gates-and-response) include 120 seconds p95 to start and 900 seconds p95 to finish. At one signal per minute, even a simulated 45-second worker puts the 50-in-30-minute queue at 1,188 seconds p95. With one slot and a 90-second worker, spacing 25 arrivals two minutes apart yields 60 seconds p95 to start and 150 to finish. A 150-second worker needs three minutes between starts. These projections use regular arrivals just missing coincident ticks and no launch failures. Delays past the consent deadline would fail in practice. Pace by actual slot availability and measured occupancy, including startup and shutdown. Neither the script nor this estimate changes live settings.

Still measure hosted service timings, true concurrency, sign-in on shared Wi-Fi, foreground navigation and chat, sticker bursts, real uploads, provider limits and backlog recovery before selecting a rollout rate.
