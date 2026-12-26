// Node 22.18+ and the same PGlite dist/index.js as queue/rehearse.mjs.
// Exercise the Edge handler and actual broker SQL against in-memory Postgres.
import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const module = process.argv[2] ? pathToFileURL(resolve(process.argv[2])).href : "@electric-sql/pglite";
const { PGlite } = await import(module);
const db = new PGlite();
const sql = name => readFileSync(new URL(name, import.meta.url), "utf8");
const hash = data => createHash("sha256").update(data).digest("hex");
const host = "https://example.invalid", token = randomUUID(), owner = randomUUID(), root = owner + "/" + randomUUID();
const imported = randomUUID(), photo = "a".repeat(32) + ".jpg", other = "b".repeat(32) + ".jpg";
const query = (q, ...args) => db.query(q, args);

// Exercise the six historical signatures before adding any worker. A writer
// can maintain the indexed phone field without having private schema access.
async function checkLegacyAccess() {
  const before = new PGlite();
  try {
    await before.exec(`
      create role legacy_admin; create role phone_writer; create role unrelated;
      create schema private;
      grant usage on schema private to legacy_admin;
      create table public.users(phone text);
      grant insert(phone),update(phone) on public.users to phone_writer;
      create function private.notify(uuid,text,text,text,text,uuid,text,text,integer)
          returns void language sql security definer as $$select$$;
      create function private.gender_key(text) returns text language sql immutable as $$select $1$$;
      create function private.phone_digits(text) returns text language sql immutable as $$select $1$$;
      create index digits on public.users(private.phone_digits(phone));
      create function private.revoke_likes_on_block() returns trigger language plpgsql as $$begin return new; end$$;
      create function private.refuse_blocked_like() returns trigger language plpgsql as $$begin return new; end$$;
      create function private.refuse_blocked_message() returns trigger language plpgsql as $$begin return new; end$$;
    `);
    const prepare = sql("preserve_private_access.sql");
    await before.exec(prepare);
    await before.exec(prepare);
    await before.exec(`
      set role phone_writer;
      insert into public.users(phone) values('555');
      update public.users set phone='444';
      reset role;
      create role written_profile_worker nologin;
      grant usage on schema private to written_profile_worker;
    `);
    const grants = await before.query(`
      select r.rolname, count(*) filter(where has_function_privilege(r.oid,p.oid,'execute'))::int as n
        from pg_roles r cross join pg_proc p
       where r.rolname in ('legacy_admin','phone_writer','unrelated','written_profile_worker')
         and p.pronamespace='private'::regnamespace
       group by r.rolname
    `);
    assert.deepEqual(Object.fromEntries(grants.rows.map(r => [r.rolname, r.n])),
                     {legacy_admin: 6, phone_writer: 1, unrelated: 0, written_profile_worker: 0});
    await before.exec("set role written_profile_worker");
    await assert.rejects(before.exec("select private.gender_key('example')"), /permission denied/);
    await before.exec("reset role");
    await assert.rejects(before.exec(prepare), /before creating worker roles/);
  } finally {
    await before.close();
  }
}

try {
  await checkLegacyAccess();
  await db.exec(`
    create role anon; create role authenticated; create role service_role;
    create schema private; create schema storage;
    create table public.source_connections(user_id uuid, source text, primary key(user_id,source));
    create table storage.objects(bucket_id text, name text, owner_id text, version text, metadata jsonb,
                                  primary key(bucket_id,name));
    create table private.campus_profile_runs(user_id uuid, import_id uuid, ticket uuid unique, active boolean);
    create function private.campus_profile_current(t uuid) returns boolean language sql as
      $$ select active from private.campus_profile_runs where ticket=t $$;
    create function private.import_storage_root(u uuid) returns text language sql as
      $$ select case when u='${owner}' then '${root}' else u::text end $$;
  `);
  const cutoff = sql("../../../supabase/migrations/0544_personality_photo_cutoff.sql");
  await db.exec(cutoff.slice(0, cutoff.indexOf("create view private.current_personality_photos")) + "commit;");
  await db.exec(sql("archive.sql"));
  for (const role of ["anon", "authenticated"]) {
    await assert.rejects(db.transaction(async tx => {
      await tx.exec("set local role " + role);
      await tx.query("select public.profile_archive_path($1,$2)", [token, photo]);
    }), /permission denied/);
  }
  await query("insert into public.source_connections values ($1,'chatgpt'), ($1,'photos')", owner);
  await query("insert into private.campus_profile_runs values ($1,$2,$3,true)", owner, imported, token);
  await query("insert into private.personality_photo_inputs(user_id,import_id) values ($1,$2)", owner, imported);
  await query("insert into private.personality_photo_items values ($1,1,$2,'v1',$3,'fixture')",
              owner, root + "/" + photo, JSON.stringify({file:photo}));
  for (const file of [photo, other, "internal-import.json", "recall-consent.json"]) {
    await query(`insert into storage.objects values ('library-photos',$1,$2,'v1','{"size":7}')`,
                root + "/" + file, owner);
  }

  let handler, reads = 0, lookups = 0, during = async () => {}, data = "fixture";
  const lookup = (ticket, file) => db.transaction(async tx => {
    await tx.exec("set local role service_role");
    return (await tx.query("select public.profile_archive_path($1,$2) item", [ticket,file])).rows[0].item;
  });
  const publishable = "sb_publishable_fixture_public_01";
  const rotation = "sb_publishable_fixture_public_02";
  const secret = "sb_secret_fixture_server_01";
  const legacy = "fixture.legacy.signature";
  const publicKeys = JSON.stringify({ default: publishable, worker: rotation });
  const secretKeys = JSON.stringify({ default: secret });
  const env = {
    SUPABASE_URL: host, SUPABASE_PUBLISHABLE_KEYS: publicKeys,
    SUPABASE_SECRET_KEYS: secretKeys, SUPABASE_SERVICE_ROLE_KEY: legacy,
  };
  globalThis.Deno = {
    env: { get: name => env[name] },
    serve: fn => { handler = fn; },
  };
  globalThis.fetch = async (url, opts) => {
    assert.equal(opts.redirect, "error");
    const expected = env.SUPABASE_SECRET_KEYS ? secret : env.SUPABASE_SERVICE_ROLE_KEY;
    assert.equal(opts.headers.apikey, expected);
    assert.equal(opts.headers.Authorization, expected === legacy ? "Bearer " + legacy : undefined);
    if (opts.method === "POST") {
      assert.equal(url, host + "/rest/v1/rpc/profile_archive_path");
      const {p_ticket, p_file} = JSON.parse(opts.body);
      lookups++;
      return Response.json(await lookup(p_ticket, p_file));
    }
    reads++;
    const target = new URL(url);
    assert.ok(target.href.startsWith(host + "/storage/v1/object/authenticated/library-photos/" + root + "/"));
    assert.ok(target.searchParams.has("cacheNonce"));
    await during();
    return new Response(data, {headers: {"x-private": "server-only"}});
  };
  await import("../../../supabase/functions/profile-archive/index.ts");
  const get = (file=photo, ticket=token, folder=root, version="v1", credentials={apikey: publishable}) =>
    handler(new Request(host, {
    method:"POST", headers: {
      ...credentials,
      "x-written-ticket":ticket, "x-written-file":file, "x-written-scope":hash(folder + "/" + file),
      "x-written-version":hash(version),
    }
  }));
  const using = credentials => get(photo, token, root, "v1", credentials);
  for (const credentials of [{}, {Authorization: "Bearer " + publishable},
                             ...[secret, legacy, publishable + "x", publishable + "," + rotation,
                                 "sb_publishable_other_project"].map(apikey => ({apikey}))]) {
    assert.equal((await using(credentials)).status, 401);
  }
  for (const invalid of [undefined, "{", "null", "{}", JSON.stringify([publishable]),
                         JSON.stringify({ default: { key: publishable } }), JSON.stringify(publishable)]) {
    env.SUPABASE_PUBLISHABLE_KEYS = invalid;
    assert.equal((await get()).status, 401);
  }
  env.SUPABASE_PUBLISHABLE_KEYS = publicKeys;
  env.SUPABASE_SECRET_KEYS = "{";
  assert.equal((await get()).status, 503);
  env.SUPABASE_SECRET_KEYS = secretKeys;
  assert.equal((await get(photo, "")).status, 403);
  for (const bad of ["manifest.json", "../" + photo, "wrong.jpg", photo + "/bad"]) {
    assert.equal((await get(bad)).status,403);
    assert.equal(await lookup(token,bad),null);
  }
  assert.equal(lookups,0);
  assert.equal((await get(other)).status,403);  // present in Storage but excluded by the cutoff
  assert.equal((await get(photo,randomUUID())).status,403);
  assert.equal((await get(photo,token,owner)).status,403); // retired generation
  assert.equal((await get(photo,token,root,"v2")).status,403);
  assert.equal(reads,0);

  assert.equal((await using({apikey: rotation})).status, 200);
  delete env.SUPABASE_SECRET_KEYS;
  assert.equal((await get()).status, 200);
  env.SUPABASE_SERVICE_ROLE_KEY = secret;
  assert.equal((await get()).status, 200);
  delete env.SUPABASE_SERVICE_ROLE_KEY;
  assert.equal((await get()).status, 503);
  env.SUPABASE_SECRET_KEYS = secretKeys;

  for (const file of [photo, "recall-consent.json", "internal-import.json"]) {
    const response = await get(file);
    assert.equal(response.status,200);
    assert.equal(response.headers.get("x-private"),null);
    assert.equal(response.headers.get("x-written-sha256"),hash(data));
    assert.match(response.headers.get("cache-control"),/no-store/);
    assert.equal(await response.text(),data);
  }
  const actual = data;
  for (data of ["short", "overflow"]) assert.equal((await get()).status,502);
  data = actual;
  during = () => db.exec("update private.campus_profile_runs set active=false");
  assert.equal((await get()).status,403); // withdrawal before transfer completed
  await db.exec("update private.campus_profile_runs set active=true");
  during = () => db.exec("update storage.objects set version='v2'");
  assert.equal((await get()).status,403);
  assert.equal(await lookup(token,photo),null);
  await db.exec("update storage.objects set version='v1'");
  await query("update private.campus_profile_runs set import_id=$1", randomUUID());
  assert.equal(await lookup(token,photo),null);
  await query("update private.campus_profile_runs set import_id=$1", imported);
  await query("update storage.objects set owner_id=$1", randomUUID());
  assert.equal(await lookup(token,photo),null);
  assert.equal(await lookup(token,"recall-consent.json"),null);
  console.log("PASS profile publishable keys, ticket permissions, frozen photo, controls, revocation and bounded delivery");
} finally {
  await db.close();
}
