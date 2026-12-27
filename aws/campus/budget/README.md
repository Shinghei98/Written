# Campus provider spending controls · checklist 7b

**Installed on December 27 with zero authorized spending.** [spending.sql](spending.sql) is a separate, one-time PostgreSQL overlay for an already closed installation of [admission.sql](../profile/admission.sql) and [pilot_art.sql](../dispatch/pilot_art.sql). It refuses existing routes, profile controls, dispatch windows or active artwork leases. It creates no approval, budget, grant, login, schedule or key. Keep the pilot closed. Migration `20261227152417` included this overlay. Do not reapply it. All 15 [closed checks](../profile/pool_readiness.py) passed, and the [operator report](operations.sql) showed three unfunded lanes with zero exposure.

## What the database controls

- All monetary values are integer millionths of a US dollar. One UTC booking month has an aggregate ceiling and a per-student ceiling. Each of profile, city (`origin`) and pet has independent money and unit caps, a per-student unit cap, a price review reference and a pause switch. A new month starts closed. A monthly approval reference and each active lane's review reference must identify real internal approval records.
- A profile admission books its full allowed number of sends, including all photo batches, the main inference and a possible hometown check. An artwork lease books the entire attempt in one transaction, including discovery, input checks, generation and review. A shared city is charged against one eligible requester's allowance once per attempt. Nothing is billed to students.
- Each reservation updates the same monthly row before checking capacity. The queue transaction rolls back on insufficient headroom. Attempts consume unit limits even after a zero-cost settlement. Worker send checks reject a paused lane, a stopped month, an invalidated price or an exhausted pre-existing authorization. Requests already in transit may still incur cost. Existing reports and owner removal remain available.
- [operations.sql](operations.sql) reports aggregated exposure, held balances, oldest outstanding booking and limits. The proposed 70% warning is a query result, with no external notification configured here. The database declines new artwork that would take total exposure over 85%. Profile work can use the remaining capacity. At 100%, no new booking can fit. Expansion is an operator decision.
- Missing, rejected, expired, cancelled and ambiguous responses retain the full reservation until resolved. For confirmed final costs, an operator calls `private.spend_settle(reservation_id, actual_micro_usd, evidence_id)` with an independent unique reference to a verified charge record. It rejects active attempts and conflicting settlements. Identical resubmissions make no change. An overrun records the actual amount and disables the affected booking month. Never release a hold solely on lease expiry. Retain outstanding holds on restore and reconcile with the provider before reopening.
- The restricted ledger stores random references, timestamps, amounts and digests for owner, subject and attempt. These are pseudonymous accounting records. Set their retention period in the approved data policy. Never include prompts, files, city names, ticket values or credentials in charge records.

## Before approving rates

Use the actual model, endpoint, account terms and accepted payload bounds. Budget the most expensive allowable profile call for each send, including maximum billable input, images, reasoning and output. Budget a complete city or pet attempt for each art unit, including search, image generation and all checks. Round up. If an upper bound cannot be established, leave that lane disabled. Revalidate after any provider, code, model, configuration or price change. The approval, rate review and receipt identifiers require operator verification. The database cannot establish their external truth.

This controls campus provider reservations. AWS compute, storage, network, SMS, unrelated accounts and other credentials require separate controls. The existing AWS spending alert only sends notice. Complete provider reconciliation, real token and price validation, monthly limits, operator assignment and inbox delivery before paid operation.

## Offline verification

Use the local project test environment with PGlite 0.3.15 and the dependencies in the semantic workflow. The fixture supplies arbitrary synthetic rates and a mock transport. There is no live database URL or provider call.

```sh
export PYTHONPATH=.:tools:semantic/src:aws/campus:aws/campus/inference:aws/campus/profile:aws/campus/artflow:aws/campus/integration:aws/campus/hosted:aws/campus/dispatch
export AWS_EXECUTION_ENV=AWS_ECS_FARGATE AWS_REGION=us-east-1 WRITTEN_PROFILE_MODE=campus-us-sol61
python3 -B -m unittest aws.campus.budget.test_budget
python3 -B aws/campus/budget/race.py --pglite "$WRITTEN_PGLITE"
```

The serial smoke test ran on December 27, 2026 with 11 passing integration tests. The cross-lane fixture accepted exactly 10 of 48 attempts at its synthetic monthly cap. One of 16 competing profile requests booked the final balance. Sixteen duplicate responses retained one debit. PGlite serializes requests. Use `race.py --pg-bin /path/to/postgresql/bin` for the same assertions across 16 PostgreSQL sessions. That mode starts and removes its own local cluster using a private Unix socket. It refuses inherited PG environment variables. The PostgreSQL 16 fixture uses the existing admission rehearsal's collation adjustment for two unused city checks.
