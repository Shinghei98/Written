import assert from "node:assert/strict";
import test from "node:test";

const root = "https://example.invalid";
const owner = crypto.randomUUID();
const generation = crypto.randomUUID();
const current = owner + "/" + crypto.randomUUID();
const batch = (folder, file = "manifest.json") => ({
  owner, root: folder, bucket: "library-photos", keys: [folder + "/" + file], ticket: crypto.randomUUID(),
});

const handlers = new Map();
async function edge(t, name, fetch) {
  globalThis.Deno = {
    env: { get: key => key === "SUPABASE_URL" ? root : "fixture-key" },
    serve: fn => { handlers.set(name, fn); },
  };
  t.after(() => { delete globalThis.Deno; });
  t.mock.method(globalThis, "fetch", (url, opts) => {
    const target = new URL(url);
    assert.equal(target.origin, root);
    return fetch(target.pathname, opts, opts.body ? JSON.parse(opts.body) : {});
  });
  await import(`../supabase/functions/${name}/index.ts`);
  return (headers, body = {}) => handlers.get(name)(new Request(root, {
    method: "POST", headers, body: JSON.stringify(body),
  }));
}

const ticketHeader = ticket => ({ "x-written-cleanup-ticket": ticket });
const rpc = "/rest/v1/rpc/next_import_cleanup_batch";

test("Only the database can choose the owner and exact retired keys", async t => {
  const first = crypto.randomUUID();
  const folder = owner + "/" + generation;
  const photos = batch(folder);
  const archive = { ...batch(folder, "archive.gz"), bucket: "raw-source-archives" };
  const leases = new Map([[first, photos], [photos.ticket, archive], [archive.ticket, { finished: true }]]);
  const removed = [];
  const invoke = await edge(t, "import-cleanup", (path, opts, body) => {
    if (path === rpc) {
      assert.equal(body.p_yield, false);
      const result = leases.get(body.p_ticket) ?? null;
      leases.delete(body.p_ticket);
      return Response.json(result);
    }
    assert.equal(opts.method, "DELETE");
    removed.push([path, body.prefixes]);
    return Response.json([]);
  });
  assert.equal((await invoke({})).status, 401);
  assert.equal((await invoke(ticketHeader(crypto.randomUUID()))).status, 401);
  const response = await invoke(ticketHeader(first), { owner, keys: [current + "/manifest.json"] });
  assert.equal(response.status, 200);
  assert.deepEqual(await response.json(), { batches: 2 });
  assert.equal((await invoke(ticketHeader(first))).status, 401);
  assert.deepEqual(removed, [
    ["/storage/v1/object/library-photos", photos.keys],
    ["/storage/v1/object/raw-source-archives", archive.keys],
  ]);
});

test("Reject nested files, wrong owners, wrong buckets and malformed roots before deletion", async t => {
  const pending = [
    { ...batch(owner), keys: [current + "/manifest.json"] },
    { ...batch(owner), owner: crypto.randomUUID() },
    { ...batch(owner), bucket: "profile-photos" },
    batch(owner + "/.."), batch(owner, "../other"), batch(owner, "."),
  ];
  let writes = 0;
  const invoke = await edge(t, "import-cleanup", path => {
    if (path !== rpc) writes++;
    return Response.json(pending.shift());
  });
  while (pending.length) assert.equal((await invoke(ticketHeader(crypto.randomUUID()))).status, 502);
  assert.equal(writes, 0);
});

test("A failed or ineffective Storage deletion leaves the job for retry", async t => {
  const requests = [];
  let failed = true;
  const invoke = await edge(t, "import-cleanup", (path, opts, body) => {
    requests.push(path);
    if (path === rpc) return Response.json(batch(owner));
    return new Response(null, { status: failed ? 503 : 200 });
  });
  assert.equal((await invoke(ticketHeader(crypto.randomUUID()))).status, 502);
  assert.equal(requests.length, 2);
  failed = false;
  assert.equal((await invoke(ticketHeader(crypto.randomUUID()))).status, 502);
  assert.equal(requests.length, 5);
});

test("A large cleanup yields the lease to the next scheduled run", async t => {
  let deleted = 0;
  const invoke = await edge(t, "import-cleanup", (path, opts, body) => {
    if (path === rpc) {
      return Response.json(body.p_yield ? { finished: true } : batch(owner, deleted + ".jpg"));
    }
    deleted++;
    return Response.json([]);
  });
  const response = await invoke(ticketHeader(crypto.randomUUID()));
  assert.equal(response.status, 200);
  assert.equal(deleted, 20);
});

test("Account deletion drains both flat and generated imports before deleting the account", async t => {
  const pending = new Map(["library-photos", "raw-source-archives"].map(bucket => [
    bucket, new Set([owner + "/old", owner + "/" + generation + "/old", current + "/same"]),
  ]));
  const completed = [];
  const invoke = await edge(t, "delete-account", (path, opts, body) => {
    if (path === "/auth/v1/user") return Response.json({ id: owner });
    if (path === "/rest/v1/conversations") return Response.json([]);
    if (path.startsWith("/storage/v1/object/list/")) {
      const names = pending.get(path.split("/").pop());
      if (!names) return Response.json([]);
      const entries = [...names].filter(key => key.startsWith(body.prefix)).map(key => {
        const [name, child] = key.slice(body.prefix.length).split("/");
        return { name, id: child ? null : crypto.randomUUID() };
      });
      return Response.json(entries);
    }
    if (path.startsWith("/storage/v1/object/")) {
      const keys = pending.get(path.split("/").pop());
      for (const key of body.prefixes) assert.ok(keys.delete(key));
      return Response.json([]);
    }
    assert.equal(path, "/auth/v1/admin/users/" + owner);
    assert.ok([...pending.values()].every(keys => keys.size === 0));
    completed.push(owner);
    return Response.json({});
  });
  assert.equal((await invoke({ Authorization: "Bearer test" })).status, 200);
  assert.deepEqual(completed, [owner]);
});
