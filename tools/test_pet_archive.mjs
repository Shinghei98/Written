import assert from "node:assert/strict";
import test from "node:test";

test("Archive broker binds one expiring ticket to one active retailer capture", async t => {
  const host = "https://example.invalid";
  const uuid = () => crypto.randomUUID();
  const ticket = uuid(), owner = uuid(), root = owner + "/" + uuid();
  const name = "petsmart_orders__" + uuid().toUpperCase() + "__page-2.json.gz";
  let handler, path, reads = 0, grants = 0;
  globalThis.Deno = {
    env: { get: name => name === "SUPABASE_URL" ? host : "secret" },
    serve: callback => { handler = callback; },
  };
  t.after(() => { delete globalThis.Deno; });
  t.mock.method(globalThis,"fetch", async (url, options) => {
    assert.equal(options.redirect,"error");
    assert.equal(options.headers.apikey,"secret");
    if (options.method === "POST") {
      grants++;
      assert.equal(url, host + "/rest/v1/rpc/pet_archive_path");
      assert.deepEqual(JSON.parse(options.body), { p_ticket:ticket, p_file:name });
      return Response.json(path);
    }
    reads++;
    assert.equal(url, host+"/storage/v1/object/authenticated/raw-source-archives/"+path);
    return new Response("fixture", { headers: { "x-secret":"secret" } });
  });
  await import("../supabase/functions/pet-archive/index.ts");
  const load = (file=name, lease=ticket) => handler(new Request(host, {
    method:"POST",headers:{"x-written-ticket":lease,"x-written-file":file},
  }));
  for (const bad of ["../"+name, "library-photos", name+"/a", name.replace("petsmart","amazon")])
    assert.equal((await load(bad)).status,403);
  assert.equal((await load(name,"invalid")).status,403);
  assert.equal(grants,0);
  for (path of [null, owner+"/../"+name, root+"/x/"+name, root+"/other"])
    assert.equal((await load()).status,403);
  assert.equal(reads,0);
  for (path of [owner+"/"+name,root+"/"+name]) {
    const response = await load();
    assert.equal(response.status,200);
    assert.equal(response.headers.get("x-secret"),null);
    assert.match(response.headers.get("cache-control"),/no-store/);
    assert.equal(await response.text(),"fixture");
  }
  assert.equal(reads,2);
});
