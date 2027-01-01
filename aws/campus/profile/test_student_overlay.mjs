// Run via student_replay.mjs <clean local workdir> --student-overlay.
// This test has no network adapter or shared database URL.
import { strict as assert } from "node:assert";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL(".", import.meta.url));
const read = path => readFileSync(new URL(path, import.meta.url), "utf8");
const render = name => execFileSync("python3.12", ["-B", name + ".py"], { cwd: root, encoding: "utf8" });

// Capture the pre-existing function definitions, grants, triggers, RLS and
// relation metadata. New role memberships and internal auth FKs are expected.
const snapshot = `
select (select jsonb_agg(to_jsonb(p) order by p.oid)
          from pg_proc p join pg_namespace n on p.pronamespace=n.oid
         where n.nspname in ('private','public','api') and p.proname not like 'student\\_%') as routines,
       (select jsonb_agg(jsonb_build_array(c.oid,c.relname,c.relacl,c.relrowsecurity) order by c.oid)
          from pg_class c join pg_namespace n on c.relnamespace=n.oid
         where n.nspname in ('private','public','api') and c.relname not like 'student\\_%') as relations,
       (select jsonb_agg(pg_get_triggerdef(t.oid) order by t.oid)
          from pg_trigger t join pg_class c on c.oid=t.tgrelid join pg_namespace n on c.relnamespace=n.oid
         where n.nspname in ('private','public','api')) as triggers,
       (select jsonb_agg(to_jsonb(p) order by p.oid)
          from pg_roles p where rolname in ('written_profile_job','written_profile_worker')) as pilot_roles`;

export async function testStudentOverlay(db) {
    await db.exec(render("closed_install"));
    for (const name of ["../budget/spending", "warm_pool", "warm_dispatch", "anchors",
                        "nova_rehearsal","nova_rehearsal_scope"]) {
        await db.exec(read(name + ".sql"));
    }
    const before = (await db.query(snapshot)).rows[0];
    await db.exec(render("student_overlay"));
    const after = (await db.query(snapshot)).rows[0];
    for (const key of Object.keys(before)) {
        assert.equal(JSON.stringify(after[key]) === JSON.stringify(before[key]), true, key + " changed");
    }
    const summary = (await db.query(read("student_overlay_postflight.sql"))).rows[0];
    for (const [name, value] of Object.entries(summary)) {
        if (Array.isArray(value)) assert.deepEqual(value, [], name);
        else assert.equal(value, !["worker_login_enabled","dispatcher_live","pool_live"].includes(name), name);
    }
    await db.exec(read("test_student_routes.sql"));
    await db.exec(read("test_student_memories.sql"));
    await db.exec(read("student_inference.sql"));
    await db.exec(read("test_student_photos.sql"));
    const guarded = (await db.query(snapshot)).rows[0];
    assert.deepEqual(guarded, before, "Budget installation changed shared objects");
    console.log("Student deployment isolated, permissions and synthetic account checks passed");
}
