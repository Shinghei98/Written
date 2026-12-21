import assert from "node:assert/strict";
import test from "node:test";
import { noticesFor } from "../supabase/functions/x-replay-compliance/notices.ts";

const ids = new Set(["21", "22", "23"]);

test("Scheduled worker authenticates and forwards actions before completing a job", async t => {
  let handler;
  globalThis.Deno = {
    env: { get: key => key === "SUPABASE_URL" ? "https://test.invalid" : "fixture" },
    serve: fn => { handler = fn; },
  };
  t.after(() => { delete globalThis.Deno; });
  await import("../supabase/functions/x-replay-compliance/index.ts");
  const calls = [];
  const leases = [];
  const probes = [];
  let deny = false;
  t.mock.method(globalThis, "fetch", async (url, opts) => {
    const path = new URL(url).pathname;
    const args = opts.body ? JSON.parse(opts.body) : {};
    if (path.endsWith("/claim_x_replay_compliance")) {
      if (args.p_lease === null) {
        probes.push(args.p_kind);
        if (deny && args.p_kind === "users") return new Response(null, {status: 401});
        return Response.json(null);
      }
      leases.push(args.p_lease);
      if (leases.length === 1) return new Response(null, {status: 401});
      return Response.json(args.p_kind === "tweets" ?
        { ids: ["21"], job_id: "89", submitted_ids: ["21"] } : null);
    }
    if (path === "/2/compliance/jobs") return Response.json({data: []});
    if (path === "/2/compliance/jobs/89") {
      return Response.json({ data: { type: "tweets", id: "89", status: "complete",
        name: "written-x-replay-tweets", download_url: "https://api.x.com/2/compliance/jobs/89/download" } });
    }
    if (path === "/2/compliance/jobs/89/download") {
      return new Response('{"id":"21","action":"scrub_geo","reason":"geo_scrubbed"}');
    }
    if (path.endsWith("/apply_x_replay_notices")) {
      calls.push(args.p_notices);
      return Response.json(1);
    }
    if (path.endsWith("/set_x_replay_compliance_job")) {
      calls.push(args.p_status);
      return Response.json(true);
    }
    throw new Error("Unexpected request");
  });
  const invoke = (secret, body = {}) => handler(new Request("https://test.invalid", {
    method: "POST", body: JSON.stringify(body), headers: { "x-written-x-scheduler": secret },
  }));
  assert.equal((await invoke("wrong")).status, 401);
  assert.equal((await invoke("fixture")).status, 200);
  assert.equal(leases.length, 3);
  assert.equal(leases[0], leases[1]);
  assert.notEqual(leases[1], leases[2]);
  assert.equal((await invoke("fixture", {probe:true})).status, 200);
  assert.deepEqual(probes, ["tweets", "users"]);
  deny = true;
  assert.equal((await invoke("fixture", {probe:true})).status, 502);
  assert.equal(probes.length, 6);
  assert.deepEqual(calls, [[{ kind: "post", id: "21", action: "scrub_geo", reason: "geo_scrubbed" }], "complete"]);
});

test("X notice actions stay distinct and only the required fields pass through", () => {
  const rows = [
    { id: "21", action: "delete", reason: "protected" },
    { id: "22", action: "rehydrate", reason: "tweet_edited" },
    { id: "23", action: "scrub_geo", reason: "geo_scrubbed" },
  ];
  const text = rows.map(row => JSON.stringify({ ...row, extra: "unused" })).join("\n");
  assert.deepEqual(noticesFor(text, ids, "tweets"), rows.map(row => ({ ...row, kind: "post" })));
  assert.deepEqual(noticesFor(JSON.stringify(rows[0]), ids, "users"), [{ ...rows[0], kind: "x_user" }]);
  assert.deepEqual(noticesFor("\n", ids, "tweets"), []);
});

test("Unknown IDs, actions and mismatched notice types fail before cleanup", () => {
  for (const bad of [{ id: "24", action: "delete" }, { id: 21, action: "delete" },
                      { id: "21", action: "unknown" }]) {
    assert.throws(() => noticesFor(JSON.stringify(bad), ids, "tweets"));
  }
  assert.throws(() => noticesFor('{"id":"21","action":"scrub_geo"}', ids, "users"));
});
