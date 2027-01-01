// Usage from the repository root: WRITTEN_PGLITE=/path/to/pglite/dist/index.js
// node aws/campus/profile/student_replay.mjs /absolute/path/to/unlinked-workdir
// PGlite has no pg_cron, pg_net or Supabase services. It executes all staged
// SQL in memory, modeling the services and deliberately rejecting HTTP.
import { pathToFileURL } from "node:url";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { createHash } from "node:crypto";
const work = process.argv[2];
const overlay = process.argv[3] === "--student-overlay";
const url = pathToFileURL(process.env.WRITTEN_PGLITE);
const { PGlite } = await import(url);
const extensions = {};
for (const key of ["pgcrypto","vector","pg_trgm","unaccent","uuid_ossp"]) {
  const p = key === "vector" ? "./vector/index.js" : "./contrib/"+key+".js";
  const mod = await import(new URL(p,url));
  extensions[mod[key].name] = mod[key];
}
const db = new PGlite({extensions});
const read = path => readFileSync(path, "utf8");
let current = "setup";
try {
await db.exec(`
create role authenticated; create role anon; create role service_role bypassrls;
create role authenticator; create role supabase_admin;
create schema extensions;
create extension pgcrypto with schema extensions;
create extension "uuid-ossp" with schema extensions;
create schema auth; create schema storage; create schema vault;
create schema net;
create table auth.users(id uuid primary key, email text, instance_id uuid, aud text, role text, created_at timestamptz, updated_at timestamptz, raw_user_meta_data jsonb, raw_app_meta_data jsonb);
create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;
create function auth.role() returns text language sql stable as $$select current_setting('request.jwt.claim.role',true)$$;
create function storage.filename(path text) returns text language sql as $$select split_part(path,'/',-1)$$;
grant usage on schema auth,extensions,public to authenticated,anon,service_role;
create table vault.decrypted_secrets(name text, decrypted_secret text);
create schema cron;
create table cron.job(jobid serial, jobname text unique,schedule text, command text,active boolean default true);
create function cron.schedule(text,text,text) returns bigint language sql as $$insert into cron.job(jobname,schedule,command) values($1,$2,$3) on conflict(jobname) do update set schedule=$2,command=$3 returning jobid::bigint$$;
create function cron.unschedule(text) returns boolean language sql as $$delete from cron.job where jobname=$1 returning true$$;
create function cron.unschedule(bigint) returns boolean language sql as $$delete from cron.job where jobid=$1 returning true$$;
create function net.http_post(url text,headers jsonb,body jsonb) returns bigint language plpgsql as $$begin raise exception 'unexpected HTTP'; end;$$;
create schema supabase_migrations;
create table supabase_migrations.schema_migrations(version text primary key);
set search_path=public,extensions;
`);
await db.exec(read("tools/ci/service_shims.sql"));

const manifest = JSON.parse(read(join(work,"student-manifest.json")));
const files = readdirSync(join(work,"supabase/migrations")).sort();
const expected = Object.keys(manifest.files).filter(x => x.startsWith("supabase/migrations/")).sort();
if (expected.length !== files.length) throw new Error("Unexpected migration count");
for (const [index,name] of files.entries()) {
    current = name;
    const key = "supabase/migrations/"+name;
    const body = read(join(work,key));
    if (expected[index] !== key ||
        createHash("sha256").update(body).digest("hex") !== manifest.files[key]) {
        throw new Error("Review manifest");
    }
    if (overlay && name === "0552_student_sol.sql") continue;
    const sql = body.replace(/^create extension if not exists (pg_net with schema extensions|pg_cron);$/gim,"");
    await db.exec(sql);
    await db.query("insert into supabase_migrations.schema_migrations values ($1)",[name.slice(0,4)]);
    if (index && index % 50 === 0) console.error("Applied", index + 1, "migrations");
}
current = "postflight";
if (overlay) {
    const {testStudentOverlay} = await import("./test_student_overlay.mjs");
    await testStudentOverlay(db);
} else {
const postflight = read(join(work, "student-postflight.sql"));
if (createHash("sha256").update(postflight).digest("hex") !== manifest.files["student-postflight.sql"]) {
    throw new Error("Unexpected postflight query");
}
const status = (await db.query(postflight)).rows[0];
const closed = ["cleanup_bound","x_bound","dispatcher_live","pool_live"];
for (const [name, value] of Object.entries(status)) {
    if (name === "public_vocabulary") continue;
    if (value !== !closed.includes(name)) throw new Error("Failed check " + name);
}
}
const result = (await db.query(`
select
    (select count(*) from supabase_migrations.schema_migrations) as migrations,
    (select count(*) from ontology.concept_revisions c join ontology.versions v on c.ontology_version_id=v.id
        where v.status='published' and c.status='active') as active_public_concepts,
    (select count(*) from auth.users) as users,
    (select count(*) from public.distilled_records) as distilled,
    (select count(*) from storage.objects) as uploads,
    (select count(*) from semantic_private.presumed_terms) as presumed,
    (select count(*) from pg_trigger where not tgisinternal) as triggers,
    (select count(*) from pg_policies) as policies,
    (select count(*) from pg_proc where pronamespace='api'::regnamespace) as api,
    (select count(*) from pg_class where relrowsecurity) as rls`)).rows[0];
if (result.users || result.distilled || result.uploads || !result.active_public_concepts ||
    !result.triggers || !result.policies || !result.api || !result.rls) throw new Error("Invalid student install");
console.log(JSON.stringify(result));
} catch(e) {
    console.error(current, e.message, e.where || "", e.position || "");
    process.exitCode = 1;
} finally {
    await db.close();
}
