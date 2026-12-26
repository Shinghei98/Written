// Always start a fresh in-memory PostgreSQL instance. No DSN or service clients.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const module = process.argv[2] ? pathToFileURL(resolve(process.argv[2])).href : "@electric-sql/pglite";
const { PGlite } = await import(module);
const db = new PGlite();
const schema = readFileSync(new URL("./rehearsal.sql", import.meta.url), "utf8");

const request = (lane, number = 1, revision = 1) =>
    db.query("select rehearsal.request($1,$2,$3)",
        ["fixture_" + lane, number, revision]);
const worker = (lane, query, args = []) => db.transaction(async tx => {
    assert.ok(["inference", "pet", "origin"].includes(lane));
    await tx.exec("set local role fixture_" + lane);
    return (await tx.query(query, args)).rows[0];
});
const claim = lane => worker(lane, "select * from rehearsal.claim()");
const act = async (lane, job, action) =>
    (await worker(lane, "select rehearsal.respond($1,$2) as accepted", [job.ticket, action])).accepted;
const expire = job => db.query("update rehearsal.jobs set expires_at=now()-interval '1 second' where ticket=$1",
    [job.ticket]);
const receipt = async lane => (await db.query(
    "select receipt from rehearsal.jobs where queue=$1 and fixture=1 and revision=1",
    ["fixture_" + lane])).rows[0].receipt;

try {
    await assert.rejects(db.exec(schema), /Expected an empty synthetic database/);
    await db.exec("rollback; set written.synthetic_rehearsal='in-memory'; create schema auth;");
    await assert.rejects(db.exec(schema), /Expected an empty synthetic database/);
    await db.exec("rollback; drop schema auth;");
    await db.exec(schema);

    for (const lane of ["inference", "pet", "origin"]) {
        await request(lane);
        await request(lane); // Same request, including two users asking for the same city.
        await assert.rejects(worker(lane, "select * from rehearsal.jobs"), /permission denied/);
        await assert.rejects(worker(lane, "select rehearsal.request($1,$2,$3)", ["fixture_" + lane, 1, 2]),
            /permission denied/);
    }

    // PGlite serializes transactions. The competing requests still get just one lease.
    const contenders = (await Promise.all([claim("inference"), claim("inference")])).filter(Boolean);
    assert.equal(contenders.length, 1);
    const lost = contenders[0];
    const pet = await claim("pet");
    const city = await claim("origin");
    assert.equal(await act("pet", lost, "publish"), false);
    assert.equal(await act("inference", pet, "renew"), false);
    assert.equal(await act("pet", city, "retry"), false);
    assert.equal(await act("inference", lost, "renew"), true);
    assert.equal(await claim("inference"), undefined);

    // Stop heartbeating the profile. Both independent artwork queues can still finish.
    for (const [lane, job] of [["pet", pet], ["origin", city]]) {
        assert.equal(await act(lane, job, "publish"), true);
        const original = await receipt(lane);
        assert.ok(original);
        await request(lane);
        assert.equal(await act(lane, job, "publish"), false);
        assert.equal(await claim(lane), undefined);
        assert.equal(await receipt(lane), original);
    }
    assert.equal(await receipt("inference"), null);
    await expire(lost);
    assert.equal(await act("inference", lost, "renew"), false);
    assert.equal(await act("inference", lost, "publish"), false);
    const recovered = await claim("inference");
    assert.notEqual(recovered.ticket, lost.ticket);
    assert.equal(recovered.attempt, 2);
    assert.equal(await act("inference", lost, "publish"), false);
    assert.equal(await act("inference", recovered, "publish"), true);
    assert.ok(await receipt("inference"));
    assert.equal(await claim("inference"), undefined);

    // Withdraw a pet request or replace a city before publication.
    for (const lane of ["pet", "origin"]) {
        await request(lane, 2);
        const stale = await claim(lane);
        if (lane === "pet") {
            await db.query("update rehearsal.jobs set withdrawn=true,ticket=null,expires_at=null where ticket=$1",
                [stale.ticket]);
            await request(lane, 2);
            assert.equal(await claim(lane), undefined);
        }
        await request(lane, 2, 2);
        await request(lane, 2, 1); // An older notification arrived late.
        const current = await claim(lane);
        assert.equal(current.revision, 2);
        assert.equal(current.attempt, 1);
        assert.equal(await act(lane, stale, "publish"), false);
        assert.equal(await act(lane, current, "publish"), true);
    }

    // Retry delays survive replay. Three attempts exhaust the synthetic budget.
    await request("inference", 3);
    for (let attempt = 1; attempt <= 3; attempt++) {
        const job = await claim("inference");
        assert.equal(job.attempt, attempt);
        assert.equal(await act("inference", job, "retry"), true);
        await request("inference", 3);
        assert.equal(await claim("inference"), undefined);
        await db.exec("update rehearsal.jobs set due_at=now() where fixture=3");
    }
    assert.equal(await claim("inference"), undefined);
    console.log("PASS in-memory SQL. Three queues, duplicate claims, lost lease recovery, isolation, withdrawal and retry limits.");
} finally {
    await db.close();
}
