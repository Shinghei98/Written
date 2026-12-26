# Synthetic lease rehearsal

Run from the repository root with Node and a local copy of `@electric-sql/pglite` (tested with 0.3.15).

```sh
node aws/campus/queue/rehearse.mjs /absolute/path/to/pglite/dist/index.js
```

Omit the argument if the package is already installed in Node's module search path. The [runner](rehearse.mjs) uses a fresh in-memory database. It accepts no database URL. Keep [the SQL fixture](rehearsal.sql) outside Supabase migrations and deployment scripts. No real profiles, artwork, credentials or provider calls are involved.

Three restricted roles claim synthetic jobs. A fixture number identifies a private owner for inference and pet jobs or a shared city edition for Origin. The test stalls inference while both artwork queues publish, forces lease expiry and rejects late callbacks after another worker takes the lease. It also tests repeated requests, changed input revisions, consent withdrawal, delayed retries and a three-attempt limit.

PGlite serializes transactions. This rehearsal checks transitions and permissions using a common synthetic lease duration. It does not exercise the production artwork functions, measure throughput or prove concurrent lock behavior. In [AWS staging](../../../docs/CAMPUS-AWS.md#launch-rehearsal-and-rollout), repeat with independent PostgreSQL sessions, stop an actual task mid-job and verify recovery and billing before opening any real cohort.
