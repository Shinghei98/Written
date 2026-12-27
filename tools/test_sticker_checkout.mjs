// Run with Node 24+. Exercise the shipped Edge handler, with all HTTP intercepted.
import assert from "node:assert/strict";
import test from "node:test";

const root = "https://written.invalid";
const owner = crypto.randomUUID(), order = crypto.randomUUID(), pack = crypto.randomUUID();
const base = { order, pack, action: "prepare", fulfillment: "pickup" };
const pay = { ...base, action: "authorize", intent: "pi_sample", paymentMethod: "pm_sample" };
const address = { name: " Sample ", line1: "1 Sample St", city: "St. Louis",
  state: "MO", country: "us", postal_code: "63130" };
const vars = { SUPABASE_URL: root, SUPABASE_ANON_KEY: "anon-fixture",
  STRIPE_STICKER_TEST_SECRET_KEY: "rk_test_fixture", STRIPE_STICKER_TEST_PUBLISHABLE_KEY: "pk_test_fixture" };
let handler;
globalThis.Deno = { env: { get: name => vars[name] }, serve: fn => { handler = fn; } };
await import("../supabase/functions/sticker-checkout/index.ts");

function fixture(t, options = {}) {
  const events = [];
  const metadata = { written_owner: owner, written_order: order, written_pack: pack,
    fulfillment: options.method ?? "pickup", ...options.metadata };
  const intent = { id: pay.intent, amount: 349, currency: "usd", livemode: false,
    status: "requires_payment_method", client_secret: "fixture", metadata, ...options.intent };
  t.mock.method(globalThis, "fetch", (url, init) => {
    const { pathname, origin } = new URL(url);
    const headers = new Headers(init.headers);
    const params = Object.fromEntries(new URLSearchParams(init.body));
    events.push({ origin, pathname, headers, params, method: init.method ?? "GET" });
    if (origin === root && pathname === "/auth/v1/user") return Response.json({ id: owner });
    if (origin === root && pathname === "/rest/v1/rpc/sticker_share_checkout") {
      events.at(-1).cart = JSON.parse(init.body);
      const result = typeof options.cart === "function" ? options.cart() : options.cart;
      return Response.json(result ?? [{ status: "full_price", total_cents: 349 }]);
    }
    if (origin !== "https://api.stripe.com") throw Error("Unrecognized service");
    if (pathname.endsWith("/cancel")) return Response.json({ ...intent, status: "canceled" });
    if (pathname.endsWith("/confirm")) return Response.json({ ...intent, status: options.outcome ?? "succeeded" });
    return Response.json(intent);
  });
  return events;
}

async function send(payload, status = 200, signedIn = true) {
  const response = await handler(new Request(root, { method: "POST",
    headers: signedIn ? { Authorization: "Bearer synthetic" } : {}, body: JSON.stringify(payload) }));
  assert.equal(response.status, status);
  assert.equal(response.headers.get("Cache-Control"), "no-store");
  return response.json();
}
const stripe = events => events.filter(e => e.origin === "https://api.stripe.com");

for (const fulfillment of ["pickup", "mail"]) {
  test(fulfillment + " uses the signed-in cart, USD 3.49, a stable intent and one payment key", async t => {
    const events = fixture(t, { method: fulfillment });
    const prepare = { ...base, fulfillment, amount: 1, owner: crypto.randomUUID() };
    const authorization = { ...pay, fulfillment, ...(fulfillment === "mail" && { shipping: address }) };
    for (let i = 0; i < 2; i++) {
      const ready = await send(prepare);
      assert.equal(ready.clientSecret, undefined);
      assert.equal(ready.amount, 349);
      assert.equal((await send(authorization)).status, "succeeded");
    }
    const calls = stripe(events);
    assert.equal(calls.length, 6);
    for (const e of events) {
      assert.equal(e.headers.get("authorization"), e.origin === root ? "Bearer synthetic" : "Bearer rk_test_fixture");
      if (e.cart) {
        assert.deepEqual(e.cart, { p_pack: pack });
        assert.equal(e.headers.get("content-profile"), "api");
      }
    }
    assert.equal(events.filter(e => e.cart).length, 6);
    for (const i of [0, 3]) {
      const [create, read, confirm] = calls.slice(i, i + 3);
      assert.equal(create.pathname, "/v1/payment_intents");
      assert.equal(create.params.amount, "349");
      assert.equal(create.params.currency, "usd");
      assert.equal(create.params["metadata[written_owner]"], owner);
      assert.equal(create.params["metadata[fulfillment]"], fulfillment);
      assert.equal(create.headers.get("idempotency-key"), "sticker-pack:v3:" + owner + ":" + order);
      assert.equal(read.method, "GET");
      assert.equal(read.pathname, "/v1/payment_intents/pi_sample");
      assert.equal(confirm.pathname, read.pathname + "/confirm");
      assert.equal(confirm.headers.get("idempotency-key"), "sticker-pay:v2:pi_sample:pm_sample");
      assert.equal(confirm.params.payment_method, pay.paymentMethod);
      if (fulfillment === "mail") {
        assert.equal(confirm.params["shipping[name]"], "Sample");
        assert.equal(confirm.params["shipping[address][country]"], "US");
        assert.equal(confirm.params["shipping[address][postal_code]"], "63130");
      } else assert.ok(!Object.keys(confirm.params).some(k => k.startsWith("shipping")));
    }
  });
}

test("No intent for unsigned requests, incomplete mail, unexpected shipping or a non-test key", async t => {
  const events = fixture(t);
  await send(base, 401, false);
  assert.equal(events.length, 0);
  await send({ ...pay, fulfillment: "mail", shipping: { ...address, state: "" } }, 422);
  await send({ ...pay, shipping: address }, 400);
  await send({ ...base, pack: "wrong" }, 400);
  t.mock.method(Deno.env, "get", name => name.endsWith("SECRET_KEY") ? "invalid" : vars[name]);
  assert.equal((await send(base, 503)).error, "sandbox_unavailable");
  assert.ok(events.every(e => e.pathname === "/auth/v1/user"));
});

for (const status of ["discounted", "ordered"]) {
  test(status + " blocks both a new intent and confirmation of an older unpaid intent", async t => {
    const events = fixture(t, { cart: [{ status, total_cents: 0 }] });
    assert.equal((await send(base, 409)).error, "share_discount_available");
    assert.equal(stripe(events).length, 0);
    assert.equal((await send(pay, 409)).error, "share_discount_available");
    assert.deepEqual(stripe(events).map(e => e.method), ["GET"]);
  });
}

test("Digital-only owners cannot start, resume or authorize orders for any pack", async t => {
  const events = fixture(t, { cart: [{ status: "disabled", total_cents: null }] });
  for (const request of [base, { ...base, intent: pay.intent }, pay,
    { ...pay, pack: crypto.randomUUID(), fulfillment: "mail", shipping: address, digitalOnly: false }]) {
    assert.equal((await send(request, 403)).error, "orders_disabled");
  }
  assert.equal(stripe(events).length, 0);
});

test("Enrollment during an intent lookup stops confirmation", async t => {
  let checks = 0;
  const events = fixture(t, { cart: () => ++checks === 1
    ? [{ status: "full_price", total_cents: 349 }] : [{ status: "disabled" }] });
  assert.equal((await send(pay, 403)).error, "orders_disabled");
  assert.deepEqual(stripe(events).map(e => e.method), ["GET"]);
});

test("Ambiguous cart data cannot authorize a charge", async t => {
  const events = fixture(t, { cart: [{ status: "full_price", total_cents: 349 }, { status: "disabled" }] });
  await send(base, 503);
  await send(pay, 503);
  assert.equal(stripe(events).length, 0);
});

test("Unavailable cart fails closed", async t => {
  const events = fixture(t, { cart: [] });
  await send(base, 503);
  assert.equal(stripe(events).length, 0);
});

test("Changing mail to pickup cancels the unpaid intent before reusing any address", async t => {
  const events = fixture(t, { method: "mail" });
  assert.equal((await send(pay, 409)).error, "checkout_changed");
  assert.equal((await send({ ...base, intent: pay.intent })).status, "canceled");
  assert.deepEqual(stripe(events).filter(e => e.method === "POST").map(e => e.pathname),
    ["/v1/payment_intents/pi_sample/cancel"]);
});

test("Retry after a lost success response reads the receipt without a second payment", async t => {
  const events = fixture(t, { intent: { status: "succeeded", payment_method: pay.paymentMethod } });
  assert.equal((await send(pay)).clientSecret, "fixture");
  assert.equal((await send({ ...pay, paymentMethod: "pm_different" }, 409)).error, "already_authorized");
  assert.deepEqual(stripe(events).map(e => e.method), ["GET", "GET"]);
});

for (const [label, options] of Object.entries({
  "different owner": { metadata: { written_owner: crypto.randomUUID() } },
  "different pack": { metadata: { written_pack: crypto.randomUUID() } },
  "live mode": { intent: { livemode: true } },
  "wrong currency": { intent: { currency: "cad" } },
})) {
  test(label + " cannot confirm an intent", async t => {
    const events = fixture(t, options);
    assert.equal((await send(pay, 409)).error, "checkout_mismatch");
    assert.deepEqual(stripe(events).map(e => e.method), ["GET"]);
  });
}

test("Incomplete confirmation is never shown as a successful order", async t => {
  fixture(t, { outcome: "requires_action" });
  assert.equal((await send(pay, 409)).error, "payment_incomplete");
});
