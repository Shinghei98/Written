# Offline recovery drill · 7c and 7d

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

## What still needs a hosted rehearsal

**A snapshot can show zero submissions after a call has already left the worker.** One simulated submission happened after backup. The restored row showed zero while the retained incident ledger showed one. Both this import and an earlier uncertain submission stayed on hold. Require independent evidence covering the entire rollback interval before retrying any job.

Test actual Supabase database and Storage recovery in an isolated environment with synthetic accounts. Keep client and worker access closed until deletions and withdrawals have been replayed from a separate durable record, inventory verified and provider usage reconciled. This drill used an in-memory incident ledger, synthetic account deletion, serialized SQL, simulated provider replies and accelerated lease clocks. It cannot establish hosted backup availability, real concurrency, cloud rollback timings or recovery targets. Follow the [profile recovery steps](../profile/PROFILE-DEPLOY.md#controlled-activation-and-recovery) and [artwork stop procedure](../dispatch/README.md) for an authorized exercise. Keep the pilot disabled.

## 7e · Admission and reconnect rehearsal

With the same environment, run [cohort.py](cohort.py) from the repository root.

```sh
AWS_EXECUTION_ENV=AWS_ECS_FARGATE AWS_REGION=us-east-1 WRITTEN_PROFILE_MODE=campus-us-sol61 \
  python3.12 -B aws/campus/recovery/cohort.py --pglite "$WRITTEN_PGLITE"
```

For 16 independent PostgreSQL sessions, substitute `--pg-bin "$(pg_config --bindir)"` on a host with PostgreSQL 16 or 17 binaries. The [local database runner](../profile/rehearse_admission.py) creates a temporary cluster listening on a private Unix socket. Use an unprivileged user and no PG environment settings. This new test ran here with serialized PGlite 17.5 on December 27. Native execution remains unverified for this script.

Both local runs accepted two synchronized waves of 50 clients. Each requested 25 photos, represented by metadata declaring 1,000,000 bytes each. The 100 reconnect attempts left exactly 100 grants, 300 reserved calls, 2,500 frozen rows and zero submissions. All 100 attempts to read another import returned absent. All withdrawals drained. The measured growth of selected tables and indexes was 2.43–2.44 MB over 100 existing synthetic accounts. This excludes image bytes, original account creation and later model outputs.

| Local SQL request | 95th percentile across two runs |
| --- | ---: |
| First 50 admissions | 487–498 ms |
| Second 50 admissions | 462–468 ms |
| 100 status reads together | 215–242 ms |
| Same reads spread across one second | 8–9 ms |
| 100 reconnect submissions | 228–259 ms |
| Separate 1,000-owner text-only burst | 1,370–1,543 ms |

Times include local connection waits. The poll spread excludes the intentional delay before making each query. The [1,000-owner fixture](../profile/ADMISSION-REHEARSAL.md) admitted 119 on the initial burst, returned unavailable to 881 and admitted everyone over nine waves as prior owners withdrew. This measures admission rather than completed work.

**Pacing decision.** The [proposed targets](../../../docs/CAMPUS-AWS.md#proposed-release-gates-and-response) include 120 seconds p95 to start and 900 seconds p95 to finish. At one signal per minute, even a simulated 45-second worker puts the 50-in-30-minute queue at 1,188 seconds p95. With one slot and a 90-second worker, spacing 25 arrivals two minutes apart yields 60 seconds p95 to start and 150 to finish. A 150-second worker needs three minutes between starts. These projections use regular arrivals just missing coincident ticks and no launch failures. Delays past the consent deadline would fail in practice. Pace by actual slot availability and measured occupancy, including startup and shutdown. Neither the script nor this estimate changes live settings.

Still measure hosted service timings, true concurrency, sign-in on shared Wi-Fi, foreground navigation and chat, sticker bursts, real uploads, provider limits and backlog recovery before selecting a rollout rate.
