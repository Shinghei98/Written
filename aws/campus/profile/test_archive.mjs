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

try {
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
  globalThis.Deno = {
    env: { get: name => name === "SUPABASE_URL" ? host : "server-only" },
    serve: fn => { handler = fn; },
  };
  globalThis.fetch = async (url, opts) => {
    assert.equal(opts.redirect, "error");
    assert.equal(opts.headers.apikey, "server-only");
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
  const get = (file=photo, ticket=token, folder=root, version="v1") => handler(new Request(host, {
    method:"POST", headers: {
      "x-written-ticket":ticket, "x-written-file":file, "x-written-scope":hash(folder + "/" + file),
      "x-written-version":hash(version),
    }
  }));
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
  console.log("PASS profile archive SQL, permissions, frozen photo, controls, generation, revocation and bounded delivery");
} finally {
  await db.close();
}
