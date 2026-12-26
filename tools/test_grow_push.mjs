// node --test tools/test_grow_push.mjs. All HTTP calls are intercepted.
import assert from "node:assert/strict";
import test from "node:test";

const root = "https://example.invalid";
const claimURL = root + "/rest/v1/rpc/claim_grow_notification";
const request = { category: "grow", delivery_id: crypto.randomUUID() };
const device = {
  user_id: crypto.randomUUID(), token: "a1".repeat(32),
  environment: "sandbox", route_token: crypto.randomUUID(),
};
const key = await crypto.subtle.generateKey(
  { name: "ECDSA", namedCurve: "P-256" }, true, ["sign"],
);
const vars = {
  SUPABASE_URL: root, SUPABASE_SERVICE_ROLE_KEY: "service-fixture",
  PUSH_SECRET: "push-fixture", APNS_KEY_ID: "fixture", APNS_TEAM_ID: "fixture",
  APNS_KEY_P8: Buffer.from(await crypto.subtle.exportKey("pkcs8", key.privateKey)).toString("base64"),
};
let handler;
globalThis.Deno = { env: { get: name => vars[name] }, serve: callback => { handler = callback; } };
await import("../supabase/functions/push/index.ts");
delete globalThis.Deno;

function post(payload = request, secret = vars.PUSH_SECRET) {
  return handler(new Request(root, {
    method: "POST", headers: { "x-push-secret": secret }, body: JSON.stringify(payload),
  }));
}

test("Only an authenticated ID-only Grow webhook can request delivery", async t => {
  const network = t.mock.method(globalThis, "fetch", () => { throw Error("unexpected call"); });
  assert.equal((await post(request, "wrong")).status, 401);
  for (const payload of [
    { category: "grow" }, { category: "grow", user_id: device.user_id, title: "spoof" },
    { ...request, delivery_id: "bad" },
    { ...request, user_id: device.user_id, title: "spoof" },
    { ...request, token: device.token }, { ...request, category: "message" },
  ]) assert.equal((await post(payload)).status, 400);
  assert.equal(network.mock.callCount(), 0);
});

test("One claim delivers immediately to one phone. Cancellation or replay delivers nothing", async t => {
  const calls = [];
  let armed = true;
  t.mock.method(globalThis, "fetch", (url, opts) => {
    calls.push({ url, opts, body: JSON.parse(opts.body) });
    if (url === claimURL) {
      const rows = armed ? [device] : [];
      armed = false;
      return Response.json(rows);
    }
    return new Response(null, { status: 200 });
  });
  assert.deepEqual(await (await post()).json(), { sent: 1 });
  assert.deepEqual(await (await post()).json(), { sent: 0 });
  assert.deepEqual(calls.map(c => c.url), [
    claimURL, "https://api.sandbox.push.apple.com/3/device/" + device.token, claimURL,
  ]);
  const [claim, apple] = calls;
  assert.equal(claim.opts.method, "POST");
  assert.equal(claim.opts.redirect, "error");
  assert.equal(claim.opts.headers["Content-Profile"], "public");
  assert.equal(claim.opts.headers.apikey, vars.SUPABASE_SERVICE_ROLE_KEY);
  assert.deepEqual(claim.body, { p_delivery_id: request.delivery_id });
  assert.equal(apple.opts.headers["apns-priority"], "10");
  assert.equal(apple.opts.headers["apns-expiration"], "0");
  assert.equal(apple.opts.headers["apns-push-type"], "alert");
  assert.equal(apple.opts.headers["apns-collapse-id"], "written.grow.personality");
  assert.deepEqual(apple.body, {
    aps: {
      alert: { title: "Your profile is ready", body: "Open Grow to see what’s next." },
      sound: "default",
    },
    category: "grow", token: device.route_token,
  });
});

test("Missing, malformed or ambiguous claims cannot broadcast or expose details", async t => {
  const bad = [
    new Response(device.token, { status: 500 }), Response.json(null), Response.json([device, device]),
    ...[{ environment: "other" }, { user_id: null }, { token: "bad" }, { route_token: "" }]
      .map(patch => Response.json([{ ...device, ...patch }])),
  ];
  const count = bad.length;
  const network = t.mock.method(globalThis, "fetch", () => bad.shift());
  for (let i = 0; i < count; i++) {
    const response = await post();
    assert.equal(response.status, 502);
    assert.equal((await response.text()).includes(device.token), false);
  }
  assert.deepEqual(network.mock.calls.map(c => c.arguments[0]), Array(count).fill(claimURL));
});

test("Transient and ambiguous APNs failures are redacted and never resent", async t => {
  let sends = 0;
  const logged = t.mock.method(console, "error", () => {});
  const info = t.mock.method(console, "log", () => {});
  t.mock.method(globalThis, "fetch", url => {
    if (url === claimURL) return Response.json([device]);
    if (++sends === 1) return new Response(device.route_token, { status: 503 });
    throw Error(url);
  });
  for (let i = 0; i < 2; i++) {
    const response = await post();
    assert.equal(response.status, 502);
    assert.deepEqual(await response.json(), { error: "Grow delivery failed" });
  }
  assert.equal(sends, 2);
  assert.equal(logged.mock.callCount(), 0);
  assert.equal(info.mock.callCount(), 0);
});

test("Only a gone APNs target is reaped, scoped to the claimed account and device", async t => {
  const calls = [];
  t.mock.method(globalThis, "fetch", (url, opts) => {
    calls.push([opts.method, url]);
    if (url === claimURL) return Response.json([{ ...device, environment: "production" }]);
    return new Response(null, { status: opts.method === "DELETE" ? 204 : 410 });
  });
  assert.deepEqual(await (await post()).json(), { sent: 0, note: "gone" });
  assert.deepEqual(calls, [
    ["POST", claimURL],
    ["POST", "https://api.push.apple.com/3/device/" + device.token],
    ["DELETE", root + "/rest/v1/device_tokens?user_id=eq." + device.user_id + "&token=eq." + device.token],
  ]);
});

test("Social pushes retain multi-device fan-out, badges, threads and their normal expiry", async t => {
  const sent = [];
  t.mock.method(console, "log", () => {});
  t.mock.method(globalThis, "fetch", (url, opts) => {
    if (url.startsWith(root + "/rest/v1/device_tokens?")) {
      return Response.json([device, { ...device, token: "02".repeat(32) }]);
    }
    sent.push({ body: JSON.parse(opts.body), headers: opts.headers });
    return new Response(null, { status: 200 });
  });
  const message = { user_id: device.user_id, category: "message", title: "Fixture",
    body: "hello", thread: crypto.randomUUID(), badge: 3 };
  assert.equal((await (await post(message)).json()).sent, 2);
  assert.equal(sent.length, 2);
  for (const { body, headers } of sent) {
    assert.equal(body.category, "message");
    assert.equal(body.aps.badge, 3);
    assert.equal(body.thread, message.thread);
    assert.equal(body.aps["thread-id"], message.thread);
    assert.equal(body.aps["mutable-content"], 1);
    assert.equal(body.token, undefined);
    assert(Number(headers["apns-expiration"]) > Date.now() / 1000);
    assert.equal(headers["apns-collapse-id"], undefined);
  }
  for (const category of ["like", "match"]) {
    assert.equal((await (await post({ user_id: device.user_id, category, title: "Fixture" })).json()).sent, 2);
    const { body } = sent.at(-1);
    assert.equal(body.category, category);
    assert.equal(body.aps.badge, undefined);
    assert.equal(body.aps.alert.body, undefined);
    assert.equal(body.aps["thread-id"], category);
  }
});
