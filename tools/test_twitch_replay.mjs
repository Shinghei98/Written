import assert from "node:assert/strict";
import { test } from "node:test";

const edge = "https://written.invalid/functions/v1/twitch";
const owner = "00000000-0000-4000-8000-000000000001";
const otherOwner = "00000000-0000-4000-8000-000000000002";
let handler;

globalThis.Deno = {
  env: { get: (name) => ({
    SUPABASE_URL: "https://written.invalid",
    SUPABASE_ANON_KEY: "test-anon",
    SUPABASE_SERVICE_ROLE_KEY: "test-service",
    TWITCH_CLIENT_ID: "test-twitch-client",
    TWITCH_CLIENT_SECRET: "test-twitch-secret",
    TWITCH_RAW_REPLAY_ENABLED: "true",
  })[name] },
  serve: (callback) => { handler = callback; },
};

await import("../supabase/functions/twitch/index.ts");

const post = (body, user = owner) => handler(new Request(edge, {
  method: "POST",
  headers: { Authorization: `Bearer ${user}`, "Content-Type": "application/json" },
  body: JSON.stringify(body),
}));

async function ticket() {
  const ready = await post({ mode: "prepare_archive" });
  assert.equal(ready.status, 200);
  const authorizationURL = new URL((await ready.json()).authorization_url);
  assert.equal(authorizationURL.host, "id.twitch.tv");
  assert.equal(authorizationURL.searchParams.get("scope"), "user:read:follows");
  assert.ok(!authorizationURL.toString().includes(owner));
  const callback = await handler(new Request(`${edge}?code=mock-code&state=${authorizationURL.searchParams.get("state")}`));
  assert.equal(callback.status, 302);
  return new URL(callback.headers.get("Location")).searchParams.get("ticket");
}

function mockServices(t, responseFor, { expectsArchive = true } = {}) {
  const pages = [];
  const upstream = [];
  const archive = { starts: [], finishes: [], revocations: 0 };
  t.mock.method(globalThis, "fetch", async (address, request = {}) => {
    const url = new URL(address);
    const route = url.pathname;
    switch (route) {
      case "/auth/v1/user":
        return Response.json({ id: request.headers.Authorization.slice("Bearer ".length) });
      case "/oauth2/token":
        return Response.json({ access_token: "synthetic-twitch-token" });
      case "/oauth2/revoke":
        archive.revocations++;
        return new Response(null, { status: 204 });
      case "/rest/v1/rpc/begin_twitch_replay_archive":
        archive.starts.push(JSON.parse(request.body));
        return new Response(null, { status: 204 });
      case "/rest/v1/twitch_replay_archive_pages":
        assert.equal(request.headers.Authorization, "Bearer test-service");
        pages.push(JSON.parse(request.body));
        return new Response(null, { status: 201 });
      case "/rest/v1/twitch_replay_archives":
        assert.equal(request.method, "PATCH");
        archive.finishes.push(JSON.parse(request.body));
        return Response.json([{ run_id: "test" }]);
      default:
        assert.equal(url.origin, "https://api.twitch.tv");
        if (expectsArchive) {
          assert.equal(upstream.length, pages.length, "save each successful response before fetching another page");
        }
        upstream.push(url);
        return responseFor(url);
    }
  });
  return { pages, upstream, archive };
}

test("Twitch archives every raw page, including results beyond both old limits", async (t) => {
  const rawUser = '{ "data": [{"id":"7","description":"城市徒步"}] }\n';
  const { pages, upstream, archive } = mockServices(t, (url) => {
    const n = Number(url.searchParams.get("after")?.split("+")[0] ?? "1");
    switch (url.pathname) {
      case "/helix/users": return new Response(rawUser);
      case "/helix/channels/followed": {
        assert.equal(url.searchParams.get("first"), "100");
        const data = Array.from({ length: 100 }, (_, i) => ({ broadcaster_id: String((n - 1) * 100 + i) }));
        return Response.json({ data, pagination: n < 51 ? { cursor: `${n + 1}+opaque` } : {}, total: 5100 });
      }
      case "/helix/channels": {
        const ids = url.searchParams.getAll("broadcaster_id");
        assert.equal(ids.length, 100);
        return Response.json({ data: ids.map(broadcaster_id => ({ broadcaster_id })) });
      }
      case "/helix/streams/followed":
        return Response.json({
          data: n < 3 ? Array.from({ length: 100 }, (_, i) => ({ user_id: String((n - 1) * 100 + i) })) : [],
          pagination: n < 3 ? { cursor: `${n + 1}+opaque` } : {},
        });
      default: throw new Error(`Unexpected endpoint ${url.pathname}`);
    }
  });

  const authorized = await ticket();
  const wrongAccount = await post({ ticket: authorized, archive: true }, otherOwner);
  assert.equal(wrongAccount.status, 403);
  assert.equal(upstream.length, 0);
  assert.equal(archive.starts.length, 0);

  const result = await post({ ticket: authorized, archive: true });
  assert.equal(result.status, 200);
  const derived = await result.json();
  assert.equal(derived.follows.length, 5100);
  assert.equal(derived.channels.length, 5100);
  assert.equal(derived.live.length, 200);
  assert.equal(pages.length, 106);
  assert.ok(pages.every(page => page.user_id === owner && page.run_id === archive.starts[0].p_run_id));
  assert.equal(pages[0].raw_body, rawUser);
  assert.equal(pages.findLast(page => page.endpoint === "channels/followed").page_number, 51);
  assert.deepEqual(JSON.parse(pages.at(-1).raw_body).data, []);
  assert.equal(archive.finishes[0].failure, null);
  assert.equal(archive.revocations, 1);
});

test("a failed later page keeps the raw pages already saved and marks the import partial", async (t) => {
  const { pages, archive } = mockServices(t, (url) => {
    if (url.pathname === "/helix/users") return Response.json({ data: [{ id: "7" }] });
    if (url.searchParams.has("after")) return new Response(null, { status: 429 });
    return Response.json({ data: [{ broadcaster_id: "5" }], pagination: { cursor: "next" } });
  });
  const result = await post({ ticket: await ticket(), archive: true });
  assert.equal(result.status, 502);
  assert.equal((await result.json()).error, "archive_partial");
  assert.deepEqual(pages.map(page => page.endpoint), ["users", "channels/followed"]);
  assert.equal(archive.finishes[0].failure, "channels/followed:429");
  assert.equal(archive.revocations, 1);
});

test("old clients can still import a profile and an empty follow list", async (t) => {
  const { pages, archive } = mockServices(t, (url) => Response.json({
    data: url.pathname === "/helix/users" ? [{ id: "7" }] : [],
    pagination: {},
  }), { expectsArchive: false });
  const start = await handler(new Request(`${edge}?mode=start`));
  const oauth = new URL(start.headers.get("Location"));
  const callback = await handler(new Request(`${edge}?code=mock-code&state=${oauth.searchParams.get("state")}`));
  const authorized = new URL(callback.headers.get("Location")).searchParams.get("ticket");
  const result = await post({ ticket: authorized });
  assert.equal(result.status, 200);
  assert.deepEqual(await result.json(), { user: { id: "7" }, follows: [], channels: [], live: [] });
  assert.equal(pages.length, 0);
  assert.equal(archive.revocations, 1);
});
