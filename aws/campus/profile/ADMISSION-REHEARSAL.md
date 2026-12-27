# Campus admission and interruption rehearsal

[rehearse_admission.py](rehearse_admission.py) releases 1,000 asynchronous clients from a common barrier. Each request gets a distinct transaction with a local authentication claim and role. The fixture supplies synthetic ChatGPT records, a three-hour operator window, 1,000 job reservations, 2,000 call reservations and the normal 60-second start interval. Each admission is still limited to two hours. The script uses the checked-in admission, queue, dispatcher, consent and worker RPCs.

## Verified on December 27, 2026

The [native result](admission-verified.json) used 16 PostgreSQL 16.16 sessions inside one CodeBuild container. The burst queued 119 owners and returned `unavailable` to 881. Elapsed times were 1.432 seconds at the median, 2.302 seconds at the 95th percentile and 2.386 seconds maximum. The two-hour admission horizon limits how many users can enter at once.

All 1,000 owners obtained one grant across nine waves with 2,000 call reservations and zero live calls. The run verified 135 duplicate submissions, 357 cross-account requests and eight competing worker claims for three distinct tickets. Owners withdrew 998 grants and two remaining jobs were held. Zero live tickets remained. The same counters passed locally with PGlite 17.5. The local tests passed 28 admission, dispatch and build checks and nine Swift-to-SQL cases.

One oversized template failed before the project could run. Two subsequent builds stopped during setup, including the PostgreSQL 16 compatibility issue described below. The corrected build passed. All temporary stacks were deleted. The final project, role and log group were individually confirmed deleted.

## Reproduce

From the repository root, use the Python 3.12 environment with the profile test dependencies. No database URL, cloud access, user archives or model keys are required.

```sh
export PYTHONPATH=.:tools:semantic/src:aws/campus:aws/campus/inference:aws/campus/profile:aws/campus/artflow:aws/campus/integration
export AWS_EXECUTION_ENV=AWS_ECS_FARGATE AWS_REGION=us-east-1 WRITTEN_PROFILE_MODE=campus-us-sol61
python3.12 -B aws/campus/profile/rehearse_admission.py --pg-bin "$(pg_config --bindir)"
```

Native mode requires a non-root user with PostgreSQL server tools and a clean environment without `PG*` variables. It initializes an empty cluster in a private temporary directory, listens only on a Unix socket, verifies 16 distinct backend PIDs, then stops the cluster and removes the directory. For a serialized SQL check, set `WRITTEN_PGLITE` to the installed PGlite distribution's `dist/index.js`. The Swift checks run on macOS.

PostgreSQL 17 supports the original fixture. On PostgreSQL 16, the temporary setup substitutes the built-in `C` collation for the two `pg_c_utf8` references in the separate 0547 city-name validator. There are no city inputs in this test. Admission, dispatch and worker SQL are unchanged. Do not use this compatibility fixture to validate city handling.

```sh
python3.12 -B aws/campus/profile/rehearse_admission.py --pglite "$WRITTEN_PGLITE"
python3.12 -B -m unittest test_admission test_dispatch_sql test_admission_build
bash tools/test_campus_profile.sh --sql
```

[admission_build.py](admission_build.py) renders the disposable CodeBuild template without deploying it. It packages the test runner and synthetic SQL, verifies the bundle digest in the container and runs the native test as an unprivileged user with a clean environment. The private project uses a small standard image, no repository checkout, no artifacts and a project-specific role that can write only to its own temporary log group. It exports aggregate results. Delete the stack, including the log group, when the authorized test ends.

## Processing through Memories

The [December 27 processing results](processing-verified.json) cover 1,000 complete profile publications. The first burst queued 119 requests. The remaining 881 received `unavailable` and retried in later waves. All 1,000 owners could read their claim after nine waves. Another 1,000 cross-account reads returned no claim. Replaying each accepted request produced no duplicate grant. The worker used 2,000 simulated calls from 3,000 reservations and left no open ticket.

The local run took 307.83 seconds. The 95th percentile elapsed times were 6.03 seconds for the admission burst, 1.38 seconds for one worker and 0.94 seconds for each wave's read requests. The longest worker took 58.59 seconds. The run did not isolate the cause of this outlier.

[rehearse_processing.py](rehearse_processing.py) runs a separate cohort through submission, dispatch, the ordinary profile worker, sealed publication and owner readback. Use the environment and PGlite path above.

```sh
python3.12 -B aws/campus/profile/rehearse_processing.py --pglite "$WRITTEN_PGLITE" --smoke
python3.12 -B aws/campus/profile/rehearse_processing.py --pglite "$WRITTEN_PGLITE"
```

The smoke test sends four requests. The full test releases 1,000 clients at one barrier. Each owner has three synthetic chess events and a frozen checkerboard photo. The local broker checks the ticket, version, path and byte count. The worker gets generated bytes in memory. The Luna and Sol transports return synthetic observations and a claim. Network, subprocess and external OCR access are disabled during processing. The separate admission rehearsal covers withdrawal and interrupted worker leases.

The fixture has a 24-hour operating window with 1,000 launches and 3,000 call reservations. The two-hour per-owner authorization remains intact. For speed, the fixture advances the previous signal timestamp between launches and processes up to four workers together. PGlite serializes SQL on one connection. Each wave finishes before the next set of unavailable owners explicitly retries. The test reads the owner's current claim and checks that another account's claim is inaccessible. Timings include the local queue, worker and database where applicable. They exclude phone networking, actual models, cloud startup and real dispatch delays.

At one launch per minute the earliest 1,000th start is 16 hours 39 minutes after the first. A 1,000-student enrollment plan needs staggered starts and space for retries. Do not infer an acceptable real-time launch rate from accelerated timings.

## Interpretation

- A simulated loss before commit must leave the entire ledger unchanged. Lost responses after commit and duplicate taps must reuse the existing grant.
- The second and later waves simulate owners retrying after earlier users withdraw. Withdrawals release queue space and never refund reservations. A delayed request cannot undo a withdrawal.
- The first burst measures elapsed time from client creation to result, including the pool wait. It excludes provisioning, phone networking, auth token validation, provider calls, Fargate and publication. It cannot establish a safe live enrollment rate.
- Recovery forces lease timestamps in the disposable database. An interrupted job before submission can retry up to three starts. A provider submission with a lost response stays held for reconciliation. A withdrawn job cannot keep using its ticket.
- The Swift fixture interrupts a 501-photo manifest after its first 500 rows. It refuses an out-of-order page and a changed replay, accepts the exact replay, preserves the budget before completion, then verifies one frozen snapshot and one debit after retry. A subsequent withdrawal blocks a delayed submission.
