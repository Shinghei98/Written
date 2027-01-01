// Invoked by test_student_continuous.py with a local, synthetic application tar.
import { strict as assert } from "node:assert";
import { openAsBlob, readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";
import { testStudentOverlay } from "./test_student_overlay.mjs";

const fixtures = JSON.parse(readFileSync(0, "utf8"));
const url = pathToFileURL(process.env.WRITTEN_PGLITE);
const { PGlite } = await import(url);
const extensions = {};
for (const key of ["pgcrypto", "vector", "pg_trgm", "unaccent", "uuid_ossp"]) {
    const path = key === "vector" ? "./vector/index.js" : "./contrib/" + key + ".js";
    const mod = await import(new URL(path, url));
    extensions[mod[key].name] = mod[key];
}
const db = new PGlite({ extensions, loadDataDir: await openAsBlob(process.env.WRITTEN_STUDENT_FIXTURE) });
const run = sql => db.exec(sql);
const read = path => readFileSync(new URL(path, import.meta.url), "utf8");
const check = async sql => assert.equal((await db.query(sql)).rows[0].ok, true, sql);
async function reject(sql, pattern) {
    await assert.rejects(run(sql), pattern);
    await run("rollback");
}
const pilot = () => db.query(`
    select md5(string_agg(pg_get_functiondef(p.oid),'' order by p.oid)) as functions,
           (select count(*) from private.campus_profile_routes) as routes,
           (select count(*) from private.campus_profile_runs) as jobs,
           (select count(*) from private.campus_spend_ledger) as bookings,
           (select count(*) from private.campus_profile_pool) as pools,
           (select count(*) from private.campus_profile_dispatch) as dispatchers
      from pg_proc p
     where p.pronamespace in ('private'::regnamespace, 'api'::regnamespace, 'public'::regnamespace)
       and p.oid is distinct from to_regprocedure('api.student_prewarm_profile()')
       and p.prokind='f'`).then(result => result.rows[0]);
try {
    await run("set search_path=public,extensions");
    await testStudentOverlay(db);
    const before = await pilot();
    await db.query("select set_config('test.event',$1,false)", [fixtures.event]);
    await run(read("test_student_continuous_retired.sql"));
    await reject(fixtures.wrong, /Student approval or task mismatch/);
    await run("update student_private.inference_window set committed=committed-1");
    await reject(fixtures.activate, /intact ledger/);
    await run("update student_private.inference_window set committed=committed+1");
    await run(fixtures.dry);
    await check(`select paused and launches_left=0 and isfinite(closes_at)
                and not (select rolcanlogin from pg_roles where rolname='written_student_job') ok
                from student_private.campus_profile_pool`);
    await run(fixtures.activate);
    await reject(fixtures.activate, /closed status changed/);
    await check(`select w.closes_at='infinity' and w.committed=389097 and w.ceiling=20000000
           and (select count(*) from student_private.inference_usage)=6
           and p.launches_left=174 and b.jobs_left=160 and b.calls_left=2960 and d.remaining=174
           and p.last_ready is null and d.last_tick is null
           and student_private.spend_month()=date_trunc('month',now() at time zone 'UTC')::date-interval '1 month'
           and not exists(select from student_private.campus_profile_routes where expires_at>now()) ok
           from student_private.inference_window w join student_private.campus_profile_pool p using(event_id)
           cross join student_private.campus_profile_budget b cross join student_private.campus_profile_dispatch d`);
    const summary = (await db.query(read("student_overlay_postflight.sql"))).rows[0];
    for (const [key, value] of Object.entries(summary)) {
        if (Array.isArray(value)) assert.deepEqual(value, [], key);
        else assert.equal(value, !["dispatcher_live","pool_live"].includes(key), key);
    }
    await run(read("test_student_continuous.sql"));
    assert.deepEqual(await pilot(), before);
    console.log("Continuous student activation, demand, consent, carryover and pilot isolation passed");
    // Simulate a returning account at every legacy limit before upgrading.
    await run(`
        update student_private.campus_profile_routes
           set jobs_left=0,anchor_jobs_left=0,sol_spent=4000000;
        select student_private.spend_reserve('profile',current_setting('test.old')::uuid,k,k,n)
          from (select sha256(uuid_send(gen_random_uuid())) k, n from unnest(array[401,21]) t(n)) s;
        update student_private.campus_profile_budget set jobs_left=jobs_left-2,calls_left=calls_left-422;`);
    const exposure = () => db.query(`
        select (select to_jsonb(w) from student_private.inference_window w) as funds,
               (select jsonb_agg(u order by lease_hash,ordinal) from student_private.inference_usage u) as usage,
               (select jsonb_agg(b order by id) from student_private.campus_spend_ledger b) as ledger,
               (select to_jsonb(b) from student_private.campus_profile_budget b) as budget,
               (select to_jsonb(d) from student_private.campus_profile_dispatch d) as dispatch,
               (select to_jsonb(p) from student_private.campus_profile_pool p) as pool`).then(r => r.rows[0]);
    const booked = await exposure();
    await run("begin;\n" + read("student_repeat.sql") + "\ncommit;");
    assert.deepEqual(await exposure(), booked, "Repeat upgrade reset operating limits or spending");
    await check(`select m.per_student=m.ceiling and l.student_units=l.max_units
                  and m.ceiling=2961 and l.max_units=2961 and l.unit_max=1 ok
                 from student_private.campus_spend_month m join student_private.campus_spend_lane l using(month_start)
                where l.lane='profile'`);
    await check(`select not exists(select from student_private.inference_accounts)
                     and not has_table_privilege('authenticated','student_private.inference_accounts','select')
                     and not has_table_privilege('written_student_job','student_private.inference_accounts','select') ok`);
    const acl = () => db.query(`select oid,proowner,proacl,prosecdef,proconfig from pg_proc
            where oid in ('student_api.campus_sol_joint(uuid)'::regprocedure,
                          'student_private.campus_profile_guard(uuid,text,integer)'::regprocedure,
                          'student_private.reserve_inference()'::regprocedure,
                          'student_private.campus_profile_complete(uuid,jsonb)'::regprocedure)
            order by oid`).then(r => r.rows);
    const previous = await acl();
    const activity = "begin;\n" + read("student_activity.sql") + "\ncommit;";
    await run(activity);
    await reject(activity, /Unexpected student joint status definition/);
    assert.deepEqual(await acl(), previous, "Joint activity changed permissions");
    assert.deepEqual(await exposure(), booked, "Joint activity changed reservations");
    assert.deepEqual(await pilot(), before);
    const streaming = "begin;\n" + read("student_streaming.sql") + "\ncommit;";
    await run(streaming);
    await reject(streaming, /already exists/);
    assert.deepEqual((await db.query(read("student_overlay_postflight.sql"))).rows[0], summary);
    await run(read("test_student_streaming.sql"));
    assert.deepEqual(await exposure(), booked, "Streaming changed reservations");
    assert.deepEqual(await pilot(), before);
    console.log("Early and late taps, preview isolation, abstention, lease failure and three queued sources passed");
    const parallel = "begin;\n" + read("student_parallel_luna.sql") + "\ncommit;";
    const workerAcl = await acl();
    await run(parallel);
    await reject(parallel, /Unexpected student parallel Luna baseline/);
    assert.deepEqual(await acl(), workerAcl, "Parallel Luna changed permissions");
    const prewarm = "begin;\n" + read("student_prewarm.sql") + "\ncommit;";
    await run(prewarm);
    await reject(prewarm, /already exists/);
    // Pickup must have a later statement_timestamp than the new profile.
    const batches = read("test_student_parallel_luna.sql").split("-- Worker pickup");
    assert.equal(batches.length, 2);
    for (const phase of batches) await run(phase);
    assert.deepEqual(await exposure(), booked, "Parallel Luna changed reservations");
    assert.deepEqual(await pilot(), before);
    console.log("Parallel reservations, unordered receipts, budget pressure and joint activity passed");
    await run(read("test_student_prewarm.sql"));
    assert.deepEqual(await exposure(), booked, "Prewarming changed reservations");
    assert.deepEqual(await pilot(), before);
    assert.deepEqual((await db.query(read("student_overlay_postflight.sql"))).rows[0], summary);
    console.log("Student prewarm demand, dispatch and live pickup passed");
    // Like a phone and a worker, send the two transactions in separate messages.
    // One PGlite exec shares a start timestamp and can predate a tombstone.
    const steps = read("test_student_repeat.sql").split(/^commit;$/m).filter(s => s.trim());
    assert.equal(steps.length, 2);
    for (const round of [1, 2, 3]) {
        await db.query("select set_config('test.round',$1,false)", [String(round)]);
        await run(steps[0] + "\ncommit;");
        if (round === 1) {
            const queued = await exposure();
            await run(read("test_student_activity.sql"));
            assert.deepEqual(await exposure(), queued, "Activity rehearsal did not roll back");
        }
        await run(steps[1] + "\ncommit;");
        assert.deepEqual(await pilot(), before);
        console.log("Repeat profile published", round);
    }
    const report = read("student_usage.sql").trim().replace(/;$/, "");
    await check(`with usage as (${report})
        select count(*)=2 and sum(committed_usd)*1000000=(select committed from student_private.inference_window)
           and bool_and(held_usd=0 and committed_usd=settled_usd)
           and count(*) filter(where account=current_setting('test.old') and source_reviews=2 and profile_requests=3
               and sol_calls=5 and luna_calls=3 and sol_usd=0.210000 and luna_usd=0.007500
               and settled_usd=0.217500 and last_request is not null)=1
           and count(*) filter(where account='Earlier or unlinked usage' and source_reviews=0 and profile_requests=0
               and sol_calls=6 and luna_calls=0 and sol_usd=0.389097 and luna_usd=0
               and settled_usd=0.389097 and last_request is null)=1 ok
        from usage`);
    const settled = await exposure();
    await run("delete from student_private.campus_profile_routes where user_id=current_setting('test.old')::uuid");
    await check("select not exists(select from student_private.inference_accounts) ok");
    await check(`with usage as (${report})
        select count(*)=1 and bool_and(account='Earlier or unlinked usage' and last_request is null
            and committed_usd=0.606597 and held_usd=0 and sol_calls=11 and luna_calls=3) ok from usage`);
    assert.deepEqual(await exposure(), settled, "Removing a route changed the historical ledger");
    assert.deepEqual(await pilot(), before);
    console.log("Repeat profiles, photo cutoffs, duplicate suppression and shared spending passed");
} catch (e) {
    console.error(e.message, e.where || "", e.detail || "", e.position || "");
    process.exitCode = 1;
} finally {
    await db.close();
}
