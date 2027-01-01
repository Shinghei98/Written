// No live project, network, credentials, or storage writes.
import test from "node:test";
import assert from "node:assert/strict";
import { createHash, randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";

const project = "https://student.invalid";
const endpoint = project + "/functions/v1/student-profile-archive";
const lookup = project + "/rest/v1/rpc/student_profile_archive_path";
const folder = randomUUID() + "/" + randomUUID();
const photo = "a".repeat(32) + ".jpg";
const marker = "internal-import.json";
const hash = value => createHash("sha256").update(value).digest("hex");
const key = "sb_publishable_test_student_archive";
const secret = "sb_secret_test_student_archive";
const ticket = randomUUID();
const publishable = JSON.stringify({ worker: key });
const env = { SUPABASE_URL: project, SUPABASE_PUBLISHABLE_KEYS: publishable,
  SUPABASE_SECRET_KEYS: JSON.stringify({ default: secret }) };

let handler;
globalThis.Deno = { env: { get: name => env[name] }, serve: fn => { handler = fn; } };
await import("../../../supabase/functions/student-profile-archive/index.ts");
test.after(() => { delete globalThis.Deno; });

function request(file = photo, extras = {}, method = "POST") {
  return handler(new Request(endpoint, { method, headers: {
    "apikey": key, "x-written-ticket": ticket, "x-written-file": file,
    "x-written-scope": hash(folder + "/" + file), "x-written-version": hash("one"),
    ...extras,
  } }));
}

// Record unexpected fetches outside the handler. A caught assertion inside
// the handler could otherwise be mistaken for an expected 502.
function mock(t, { data = "fixture", revoke, rpcError, prepare } = {}) {
  const calls = [];
  t.mock.method(globalThis, "fetch", async (url, options) => {
    calls.push({ url, options });
    if (url === lookup) {
      const { p_ticket, p_file } = JSON.parse(options.body);
      const allowed = p_ticket === ticket && [photo, marker].includes(p_file);
      const row = { path: folder + "/" + p_file, version: "one", bytes: 7 };
      const result = allowed ? (prepare ? prepare(row) : row) : null;
      if (rpcError) return new Response(null, { status: 404 });
      return Response.json(calls.length > 1 && revoke ? revoke(result) : result);
    }
    return new Response(data, { headers: { "x-server-secret": "redact" } });
  });
  return calls;
}

test("The separate student endpoint requires a project key and pinned file", async t => {
  const config = readFileSync(new URL("../../../supabase/config.toml", import.meta.url), "utf8");
  assert.match(config, /\[functions\.student-profile-archive\]\s+verify_jwt = false/);
  const calls = mock(t);
  assert.equal((await request(photo, {}, "GET")).status, 405);
  assert.equal((await request(photo, { apikey: secret })).status, 401);
  assert.equal((await request(photo, { apikey: key + "_other" })).status, 401);
  assert.equal((await request(photo, { "x-written-ticket": "" })).status, 403);
  assert.equal((await request(photo, { "x-written-version": "" })).status, 403);
  for (const bad of ["recall-consent.json", "manifest.json", "../" + photo, photo + "/x"]) {
    assert.equal((await request(bad)).status, 403);
  }
  assert.equal(calls.length, 0);
});

test("A live student ticket is checked twice and authorizes one pinned object", async t => {
  const calls = mock(t);
  for (const file of [marker, photo]) {
    calls.length = 0;
    const response = await request(file);
    assert.equal(response.status, 200);
    assert.equal(await response.text(), "fixture");
    assert.equal(response.headers.get("x-written-sha256"), hash("fixture"));
    assert.equal(response.headers.get("x-server-secret"), null);
    assert.match(response.headers.get("cache-control"), /no-store/);
    assert.equal(calls.length, 3);
    for (const { options } of calls) {
      assert.equal(options.redirect, "error");
      assert.equal(options.headers.apikey, secret);
    }
    for (const i of [0, 2]) {
      assert.equal(calls[i].url, lookup);
      assert.deepEqual(JSON.parse(calls[i].options.body), { p_ticket: ticket, p_file: file });
    }
    const read = new URL(calls[1].url);
    assert.equal(read.origin, project);
    assert.equal(read.pathname, "/storage/v1/object/authenticated/library-photos/" + folder + "/" + file);
    assert.ok(read.searchParams.has("cacheNonce"));
  }
});

test("Unrelated tickets, stale versions and foreign roots cannot read storage", async t => {
  const calls = mock(t);
  for (const extras of [
    { "x-written-ticket": randomUUID() },
    { "x-written-scope": hash(randomUUID() + "/" + photo) },
    { "x-written-version": hash("two") },
  ]) assert.equal((await request(photo, extras)).status, 403);
  assert.equal(calls.length, 3);
  assert.ok(calls.every(c => c.url === lookup));
});

test("A missing student RPC cannot fall back to the existing archive endpoint", async t => {
  const calls = mock(t, { rpcError: true });
  assert.equal((await request()).status, 502);
  assert.deepEqual(calls.map(c => c.url), [lookup]);
});

for (const [name, revoke] of [
  ["withdrawal", () => null],
  ["replacement", row => ({ ...row, version: "two" })],
  ["wrong path", row => ({ ...row, path: randomUUID() + "/" + photo })],
]) {
  test("Second lookup rejects " + name, async t => {
    const calls = mock(t, { revoke });
    const response = await request();
    assert.equal(response.status, 403);
    assert.equal(await response.text(), "");
    assert.equal(calls.length, 3);
    assert.equal(calls[2].url, lookup);
  });
}

for (const data of ["short", "overflow"]) {
  test("Reject " + data + " response without returning any bytes", async t => {
    const calls = mock(t, { data });
    const response = await request();
    assert.equal(response.status, 502);
    assert.equal(await response.text(), "");
    assert.equal(calls.length, 2);
  });
}
