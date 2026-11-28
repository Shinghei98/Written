// Steam: the Games branch's first source (owner, 2026-11-28).
//
// **Why a server at all.** Steam's games data comes from the Steam Web API, and
// every call needs a Web API key that its terms require be kept confidential
// ("You agree to keep your Steam Web API key confidential, and not to share it
// with any third party." — Steam Web API Terms of Use, §2). A key shipped in
// the app is a key shared with everyone who downloads it. So the key lives in
// this function's secrets and the app never sees it.
//
// **Two jobs, one function.**
//
//   GET  ?mode=return   Steam's OpenID sign-in returns the browser here. We ask
//                       Steam itself whether the assertion is genuine
//                       (`check_authentication`), read the 64-bit SteamID out
//                       of the claimed id, and send the browser back to the
//                       app (`written-steam://callback`) carrying that SteamID
//                       and a short-lived signature over it. Nobody typed a
//                       Steam password anywhere but Steam's own page, which
//                       the terms require.
//
//   POST                The app, with a real Written session, hands back the
//                       SteamID and signature. A valid signature proves the
//                       SteamID came out of a sign-in this function verified
//                       minutes ago — so one account cannot ask for another
//                       person's library by typing their SteamID. Then: the
//                       profile, level, every owned game with its playtime,
//                       and the recently played list, returned whole. "If it
//                       can be distilled, distil it" — the app keeps every
//                       field, and the ontology stage decides what matters.
//
// The GET is reached by a browser redirect and carries no Authorization header,
// so **deploy with JWT verification OFF**; the POST checks the session itself
// against `/auth/v1/user`, as `resolve-signin` relies on the gateway to.
//
// Secrets: `STEAM_WEB_API_KEY` (from steamcommunity.com/dev/apikey). The link
// signature is keyed off the platform-injected service-role key, which is
// server-only by construction, so there is no second secret to set.
//
// No imports, matching the other functions: plain `fetch` and Web Crypto.

const SUPABASE_URL = Deno.env.get("SUPABASE_URL")!;
const ANON_KEY = Deno.env.get("SUPABASE_ANON_KEY")!;
const SERVICE_ROLE_KEY = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!;
const STEAM_KEY = Deno.env.get("STEAM_WEB_API_KEY") ?? "";

const OPENID = "https://steamcommunity.com/openid/login";
const APP_CALLBACK = "written-steam://callback";
/// How long a verified SteamID may be redeemed for a library. Long enough for
/// the app to make one call after the browser closes; too short to be useful
/// to anybody who intercepted the redirect.
const LINK_TTL_SECONDS = 300;

const cors = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, content-type, apikey",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
};

function json(body: unknown, status: number): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { ...cors, "Content-Type": "application/json" },
  });
}

function backToApp(params: Record<string, string>): Response {
  const url = new URL(APP_CALLBACK);
  for (const [k, v] of Object.entries(params)) url.searchParams.set(k, v);
  return new Response(null, { status: 302, headers: { Location: url.toString() } });
}

async function sign(payload: string): Promise<string> {
  const key = await crypto.subtle.importKey(
    "raw",
    new TextEncoder().encode(SERVICE_ROLE_KEY + ":steam-link"),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const mac = await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(payload));
  return [...new Uint8Array(mac)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

/// Constant-time, so a signature cannot be guessed a character at a time.
function equal(a: string, b: string): boolean {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

// ─── GET: the OpenID return ──────────────────────────────────────────────────

async function handleReturn(url: URL): Promise<Response> {
  const p = url.searchParams;
  if (p.get("openid.mode") !== "id_res") {
    // `cancel` when somebody backs out on Steam's page.
    return backToApp({ error: p.get("openid.mode") === "cancel" ? "cancelled" : "not_signed_in" });
  }

  // The assertion must be about this function, from Steam's endpoint.
  const returnTo = p.get("openid.return_to") ?? "";
  if (!returnTo.startsWith(`${SUPABASE_URL}/functions/v1/steam`)) return backToApp({ error: "bad_return" });
  if (p.get("openid.op_endpoint") !== OPENID) return backToApp({ error: "bad_endpoint" });

  const claimed = p.get("openid.claimed_id") ?? "";
  const match = claimed.match(/^https:\/\/steamcommunity\.com\/openid\/id\/(\d{17})$/);
  if (!match) return backToApp({ error: "bad_identity" });

  // Ask Steam whether it really signed this. Everything it sent, echoed back
  // with the mode changed — the OpenID 2.0 direct verification.
  const verify = new URLSearchParams();
  for (const [k, v] of p.entries()) verify.set(k, v);
  verify.set("openid.mode", "check_authentication");
  verify.delete("mode");
  const answer = await fetch(OPENID, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: verify.toString(),
  });
  const text = await answer.text();
  if (!/is_valid\s*:\s*true/.test(text)) return backToApp({ error: "not_verified" });

  const steamid = match[1];
  const exp = String(Math.floor(Date.now() / 1000) + LINK_TTL_SECONDS);
  return backToApp({ steamid, exp, sig: await sign(`${steamid}.${exp}`) });
}

// ─── POST: the library ───────────────────────────────────────────────────────

async function signedIn(req: Request): Promise<boolean> {
  const auth = req.headers.get("Authorization") ?? "";
  if (!auth.startsWith("Bearer ")) return false;
  const r = await fetch(`${SUPABASE_URL}/auth/v1/user`, {
    headers: { apikey: ANON_KEY, Authorization: auth },
  });
  return r.ok;
}

async function steam(path: string, params: Record<string, string>): Promise<any> {
  const url = new URL(`https://api.steampowered.com/${path}`);
  for (const [k, v] of Object.entries(params)) url.searchParams.set(k, v);
  url.searchParams.set("format", "json");
  // The key travels in a header, over HTTPS, as the Steamworks docs allow, so
  // it never appears in a URL that might be logged.
  const r = await fetch(url, { headers: { "x-webapi-key": STEAM_KEY } });
  if (!r.ok) return { _status: r.status };
  return await r.json();
}

async function handleLibrary(req: Request): Promise<Response> {
  if (!STEAM_KEY) return json({ error: "steam_not_configured" }, 503);
  if (!(await signedIn(req))) return json({ error: "not_signed_in" }, 401);

  let body: { steamid?: string; exp?: string; sig?: string };
  try {
    body = await req.json();
  } catch {
    return json({ error: "bad_request" }, 400);
  }
  const { steamid = "", exp = "", sig = "" } = body;
  if (!/^\d{17}$/.test(steamid) || !/^\d+$/.test(exp)) return json({ error: "bad_request" }, 400);
  if (Number(exp) < Date.now() / 1000) return json({ error: "link_expired" }, 403);
  if (!equal(sig, await sign(`${steamid}.${exp}`))) return json({ error: "bad_signature" }, 403);

  // Independent calls, made together.
  const [summaries, level, owned, recent] = await Promise.all([
    steam("ISteamUser/GetPlayerSummaries/v2/", { steamids: steamid }),
    steam("IPlayerService/GetSteamLevel/v1/", { steamid }),
    steam("IPlayerService/GetOwnedGames/v1/", {
      steamid,
      include_appinfo: "1",
      include_played_free_games: "1",
      include_free_sub: "1",
      include_extended_appinfo: "1",
      skip_unvetted_apps: "0",
    }),
    steam("IPlayerService/GetRecentlyPlayedGames/v1/", { steamid, count: "0" }),
  ]);

  const player = summaries?.response?.players?.[0] ?? null;
  return json({
    steamid,
    player,
    level: level?.response?.player_level ?? null,
    // Steam answers an owned-games request for a profile whose game details
    // are private with an empty response, not an error. Say which it was, so
    // the app can tell "plays nothing" from "showed us nothing".
    communityVisibility: player?.communityvisibilitystate ?? null,
    owned: owned?.response ?? null,
    recent: recent?.response ?? null,
  }, 200);
}

Deno.serve(async (req: Request) => {
  if (req.method === "OPTIONS") return new Response("ok", { headers: cors });
  const url = new URL(req.url);
  if (req.method === "GET" && url.searchParams.get("mode") === "return") return await handleReturn(url);
  if (req.method === "POST") return await handleLibrary(req);
  return json({ error: "Method not allowed" }, 405);
});
