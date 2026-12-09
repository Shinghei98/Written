import assert from "node:assert/strict";
import { test } from "node:test";

const root = "https://written.invalid";
const edge = root + "/functions/v1/steam";
const steamid = "76561198000000001";
const owner = "00000000-0000-4000-8000-000000000001";
const other = "00000000-0000-4000-8000-000000000002";
let handler;

globalThis.Deno = {
  env: { get: (name) => ({
    SUPABASE_URL: root,
    SUPABASE_ANON_KEY: "test-anon",
    SUPABASE_SERVICE_ROLE_KEY: "test-service",
    STEAM_WEB_API_KEY: "test-steam-key",
    STEAM_RAW_REPLAY_ENABLED: "true",
  })[name] },
  serve: (callback) => { handler = callback; },
};
await import("../supabase/functions/steam/index.ts");

const post = (body, user = owner) => handler(new Request(edge, {
  method: "POST",
  headers: { Authorization: `Bearer ${user}`, "Content-Type": "application/json" },
  body: JSON.stringify(body),
}));

async function link(archive = true) {
  let callback = new URL(edge + "?mode=return");
  if (archive) {
    const prepared = await post({ mode: "prepare_archive" });
    assert.equal(prepared.status, 200);
    callback = new URL((await prepared.json()).return_url);
    assert.ok(callback.searchParams.has("archive"));
    assert.ok(!callback.toString().includes(owner));
  }
  const returnTo = callback.toString();
  callback.searchParams.set("openid.mode", "id_res");
  callback.searchParams.set("openid.op_endpoint", "https://steamcommunity.com/openid/login");
  callback.searchParams.set("openid.return_to", returnTo);
  callback.searchParams.set("openid.claimed_id", `https://steamcommunity.com/openid/id/${steamid}`);
  callback.searchParams.set("openid.signed", "signed,return_to,claimed_id,op_endpoint");
  const response = await handler(new Request(callback));
  assert.equal(response.status, 302);
  const parameters = Object.fromEntries(new URL(response.headers.get("Location")).searchParams);
  assert.equal(parameters.steamid, steamid);
  return parameters;
}

function mockSteam(t, responseFor) {
  const starts = [];
  const pages = [];
  const finishes = [];
  const requests = [];
  t.mock.method(globalThis, "fetch", async (address, request = {}) => {
    const url = new URL(address);
    const route = url.pathname;
    if (url.host === "steamcommunity.com") {
      assert.equal(new URLSearchParams(request.body).get("openid.mode"), "check_authentication");
      return new Response("ns:http://specs.openid.net/auth/2.0\nis_valid:true\n");
    }
    if (url.host === "api.steampowered.com") {
      assert.equal(request.headers["x-webapi-key"], "test-steam-key");
      assert.ok(!url.searchParams.has("key"));
      requests.push(url);
      return responseFor(url);
    }
    assert.equal(url.origin, root);
    switch (route) {
      case "/auth/v1/user":
        return Response.json({ id: request.headers.Authorization.slice("Bearer ".length) });
      case "/rest/v1/rpc/begin_steam_replay_archive":
        starts.push(JSON.parse(request.body));
        return new Response(null, { status: 204 });
      case "/rest/v1/steam_replay_archive_pages":
        assert.equal(request.headers.Authorization, "Bearer test-service");
        pages.push(JSON.parse(request.body));
        return new Response(null, { status: 201 });
      case "/rest/v1/steam_replay_archives":
        assert.equal(request.method, "PATCH");
        finishes.push(JSON.parse(request.body));
        return Response.json([{ run_id: "test" }]);
      default: throw new Error(`Unexpected route ${route}`);
    }
  });
  return { starts, pages, finishes, requests };
}

const rawProfile = '{ "response":{"players":[{"steamid":"76561198000000001","personaname":"城市徒步"}]} }\n';
const rawLevel = '{"response":{"player_level":9}}';
const rawRecent = '{"response":{"total_count":0}}';
const rawGamePrivacy = '{"response":{}}';

test("Steam keeps all four original responses and the full game library", async (t) => {
  const count = 12001;
  const games = Array.from({ length: count }, (_, i) => ({ appid: i + 1, name: `Game ${i} 城市`,
    playtime_forever: i, extra: "extra".repeat(30) }));
  const rawOwned = JSON.stringify({ response: { game_count: games.length, games } }, null, 2);
  const { starts, pages, finishes, requests } = mockSteam(t, (url) => {
    assert.equal(url.searchParams.get("steamid") ?? url.searchParams.get("steamids"), steamid);
    if (url.pathname.includes("GetPlayerSummaries")) return new Response(rawProfile);
    if (url.pathname.includes("GetSteamLevel")) return new Response(rawLevel);
    if (url.pathname.includes("GetOwnedGames")) {
      assert.equal(url.searchParams.get("include_played_free_games"), "1");
      assert.equal(url.searchParams.get("skip_unvetted_apps"), "0");
      assert.ok(!url.searchParams.has("appids_filter"));
      return new Response(rawOwned);
    }
    assert.equal(url.searchParams.get("count"), "0");
    return new Response(rawRecent);
  });
  const prepared = await link();
  const wrongAccount = await post(prepared, other);
  assert.equal(wrongAccount.status, 403);
  assert.equal(starts.length, 0);
  assert.equal(requests.length, 0);

  const result = await post(prepared);
  assert.equal(result.status, 200);
  const body = await result.json();
  assert.deepEqual(body.missing, []);
  assert.equal(body.owned.games.length, count);
  assert.equal(pages.length, 4);
  assert.ok(pages.every(page => page.user_id === owner && page.run_id === starts[0].p_run_id && page.http_status === 200));
  assert.deepEqual(Object.fromEntries(pages.map(({ endpoint, raw_body }) => [endpoint, raw_body])), {
    player_summaries: rawProfile,
    steam_level: rawLevel,
    owned_games: rawOwned,
    recently_played: rawRecent,
  });
  assert.equal(finishes[0].failure, null);
});

test("Steam preserves a private-library response and an HTTP error alongside other responses", async (t) => {
  const errorBody = '{"error":"temporary unavailable"}\n';
  const { pages, finishes } = mockSteam(t, (url) => {
    if (url.pathname.includes("GetPlayerSummaries")) return new Response(rawProfile);
    if (url.pathname.includes("GetSteamLevel")) return new Response(errorBody, { status: 503 });
    if (url.pathname.includes("GetOwnedGames")) return new Response(rawGamePrivacy);
    return new Response(rawRecent);
  });
  const result = await post(await link());
  const body = await result.json();
  assert.deepEqual(body.owned, {});
  assert.deepEqual(body.missing, ["steam_level"]);
  assert.equal(pages.length, 4);
  const errorPage = pages.find(page => page.endpoint === "steam_level");
  assert.equal(errorPage.http_status, 503);
  assert.equal(errorPage.raw_body, errorBody);
  assert.equal(finishes[0].failure, "steam_level");
});

test("the existing Steam OpenID link still works for older builds", async (t) => {
  const { starts, pages, requests } = mockSteam(t, (url) => {
    if (url.pathname.includes("GetPlayerSummaries")) return new Response(rawProfile);
    return new Response(rawGamePrivacy);
  });
  const result = await post(await link(false));
  assert.equal(result.status, 200);
  assert.equal((await result.json()).steamid, steamid);
  assert.equal(requests.length, 4);
  assert.equal(starts.length, 0);
  assert.equal(pages.length, 0);
});
