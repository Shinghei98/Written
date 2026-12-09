import { providerReplay, signedInOwner } from "../_shared/providerReplay.ts";

// Steam OpenID verifies the SteamID. The confidential Web API key stays here.
const SUPABASE_URL = Deno.env.get("SUPABASE_URL")!;
const SERVICE_ROLE_KEY = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!;
const STEAM_KEY = Deno.env.get("STEAM_WEB_API_KEY") ?? "";
const REPLAY_ENABLED = Deno.env.get("STEAM_RAW_REPLAY_ENABLED") === "true";

const OPENID = "https://steamcommunity.com/openid/login";
const APP_CALLBACK = "written-steam://callback";
const RETURN_URL = new URL(`${SUPABASE_URL}/functions/v1/steam?mode=return`);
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

function consentFields(ticket: string) {
  const [runID, issued, proof, extra] = ticket.split(".");
  if (extra !== undefined || !/^[0-9a-f-]{36}$/.test(runID ?? "") ||
      !/^\d+$/.test(issued ?? "") || !/^[0-9a-f]{64}$/.test(proof ?? "")) return null;
  const issuedAt = Number(issued);
  if (!Number.isSafeInteger(issuedAt) || issuedAt > Date.now()) return null;
  return { runID, issued, issuedAt, proof };
}

function archiveProof(owner: string, runID: string, issued: string) {
  return sign(`archive:${owner}:${runID}:${issued}`);
}

function linkProof(steamid: string, expires: string, ticket?: string) {
  return sign(ticket ? `link:${steamid}:${expires}:${ticket}` : `${steamid}.${expires}`);
}

async function prepareArchive(owner: string): Promise<Response> {
  if (!REPLAY_ENABLED) return json({ error: "archive_unavailable" }, 503);
  const runID = crypto.randomUUID();
  const issued = String(Date.now());
  const proof = await archiveProof(owner, runID, issued);
  const returnTo = new URL(RETURN_URL);
  returnTo.searchParams.set("archive", `${runID}.${issued}.${proof}`);
  return json({ return_url: returnTo.toString() }, 200);
}

async function handleReturn(url: URL): Promise<Response> {
  const p = url.searchParams;
  if (p.get("openid.mode") !== "id_res") {
    // `cancel` when somebody backs out on Steam's page.
    return backToApp({ error: p.get("openid.mode") === "cancel" ? "cancelled" : "not_signed_in" });
  }

  const ticket = p.get("archive") ?? undefined;
  const expectedReturn = new URL(RETURN_URL);
  if (ticket) {
    // The proof stays in Steam's signed return URL so a credential for
    // an older, non-archiving sign-in cannot be reused to start an archive.
    const fields = consentFields(ticket);
    const signed = p.get("openid.signed")?.split(",") ?? [];
    if (!fields || Date.now() - fields.issuedAt > LINK_TTL_SECONDS * 1000 ||
        !signed.includes("return_to") || !signed.includes("claimed_id")) {
      return backToApp({ error: "bad_return" });
    }
    expectedReturn.searchParams.set("archive", ticket);
  }
  if (p.get("openid.return_to") !== expectedReturn.toString()) return backToApp({ error: "bad_return" });
  if (p.get("openid.op_endpoint") !== OPENID) return backToApp({ error: "bad_endpoint" });

  const claimed = p.get("openid.claimed_id") ?? "";
  const match = claimed.match(/^https:\/\/steamcommunity\.com\/openid\/id\/(\d{17})$/);
  if (!match) return backToApp({ error: "bad_identity" });

  // Ask Steam whether it really signed this. Everything it sent, echoed back
  // with the mode changed — the OpenID 2.0 direct verification.
  const verify = new URLSearchParams();
  for (const [k, v] of p.entries()) if (k.startsWith("openid.")) verify.set(k, v);
  verify.set("openid.mode", "check_authentication");
  const answer = await fetch(OPENID, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: verify.toString(),
  });
  const text = await answer.text();
  if (!answer.ok || !/^is_valid:[ \t]*true\r?$/m.test(text)) return backToApp({ error: "not_verified" });

  const steamid = match[1];
  const exp = String(Math.floor(Date.now() / 1000) + LINK_TTL_SECONDS);
  const link = { steamid, exp, sig: await linkProof(steamid, exp, ticket) };
  return backToApp(ticket ? { ...link, archive: ticket } : link);
}

const endpoints = [
  { name: "player_summaries", path: "ISteamUser/GetPlayerSummaries/v2/" },
  { name: "steam_level", path: "IPlayerService/GetSteamLevel/v1/" },
  { name: "owned_games", path: "IPlayerService/GetOwnedGames/v1/" },
  { name: "recently_played", path: "IPlayerService/GetRecentlyPlayedGames/v1/" },
] as const;

type Endpoint = typeof endpoints[number];

function steamURL(endpoint: Endpoint, steamid: string): URL {
  const url = new URL(`https://api.steampowered.com/${endpoint.path}`);
  url.searchParams.set(endpoint.name === "player_summaries" ? "steamids" : "steamid", steamid);
  url.searchParams.set("format", "json");
  if (endpoint.name === "owned_games") {
    url.searchParams.set("include_appinfo", "1");
    url.searchParams.set("include_played_free_games", "1");
    url.searchParams.set("include_free_sub", "1");
    url.searchParams.set("include_extended_appinfo", "1");
    url.searchParams.set("skip_unvetted_apps", "0");
  }
  if (endpoint.name === "recently_played") url.searchParams.set("count", "0");
  return url;
}

async function captureEndpoint(endpoint: Endpoint, steamid: string, replay?: ReturnType<typeof providerReplay>) {
  const response = await fetch(steamURL(endpoint, steamid), { headers: { "x-webapi-key": STEAM_KEY } });
  const body = await response.text();
  if (replay) await replay.save({ endpoint: endpoint.name, pageNumber: 1, body, status: response.status });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const payload = JSON.parse(body);
  if (!payload || typeof payload !== "object" || Array.isArray(payload)) throw new Error("invalid_response");
  return payload;
}

async function handleLibrary(req: Request): Promise<Response> {
  if (!STEAM_KEY) return json({ error: "steam_not_configured" }, 503);
  const owner = await signedInOwner(req);
  if (!owner) return json({ error: "not_signed_in" }, 401);
  const body = await req.json().catch(() => null);
  if (body?.mode === "prepare_archive") return prepareArchive(owner);
  const { steamid, exp, sig, archive } = body ?? {};
  if (typeof steamid !== "string" || !/^\d{17}$/.test(steamid) ||
      typeof exp !== "string" || !/^\d+$/.test(exp) || typeof sig !== "string" ||
      (archive !== undefined && typeof archive !== "string")) return json({ error: "bad_request" }, 400);
  if (Number(exp) < Date.now() / 1000) return json({ error: "link_expired" }, 403);
  if (!equal(sig, await linkProof(steamid, exp, archive))) return json({ error: "bad_signature" }, 403);

  let replay: ReturnType<typeof providerReplay> | undefined;
  if (archive !== undefined) {
    const fields = consentFields(archive);
    if (!fields || !equal(fields.proof, await archiveProof(owner, fields.runID, fields.issued))) {
      return json({ error: "archive_account_mismatch" }, 403);
    }
    if (!REPLAY_ENABLED) return json({ error: "archive_unavailable" }, 503);
    replay = providerReplay("steam", { userID: owner, runID: fields.runID, at: new Date(fields.issuedAt).toISOString() });
    const started = await replay.begin().catch(() => null);
    if (!started?.ok) {
      return started?.status === 409 ? json({ error: "archive_conflict" }, 409)
        : json({ error: "archive_unavailable" }, 503);
    }
  }

  // A failed endpoint never discards a response from another endpoint.
  const results = await Promise.allSettled(endpoints.map(endpoint => captureEndpoint(endpoint, steamid, replay)));
  const missing = endpoints.filter((_, index) => results[index].status === "rejected").map(endpoint => endpoint.name);
  if (replay) {
    try {
      await replay.finish(missing.length ? missing.join(",") : null);
    } catch {
      return json({ error: "archive_partial" }, 502);
    }
  }

  const [summaries, level, owned, recent] = results.map(result => result.status === "fulfilled" ? result.value : null);
  const player = summaries?.response?.players?.[0] ?? null;
  return json({
    steamid,
    player,
    level: level?.response?.player_level ?? null,
    communityVisibility: player?.communityvisibilitystate ?? null,
    owned: owned?.response ?? null,
    recent: recent?.response ?? null,
    missing,
  }, 200);
}

Deno.serve(async (req: Request) => {
  if (req.method === "OPTIONS") return new Response("ok", { headers: cors });
  const url = new URL(req.url);
  if (req.method === "GET" && url.searchParams.get("mode") === "return") return await handleReturn(url);
  if (req.method === "POST") return await handleLibrary(req);
  return json({ error: "Method not allowed" }, 405);
});
