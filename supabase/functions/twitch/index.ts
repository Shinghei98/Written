import { collectTwitch, type ArchivePage, TwitchReadError } from "./collect.ts";

// Uses Twitch's authorization-code flow and revokes the token after the read.
// Older app builds can still import a derived snapshot. The authenticated
// prepare request also records the app's consent to a private raw archive.
const SUPABASE_URL = Deno.env.get("SUPABASE_URL")!;
const ANON_KEY = Deno.env.get("SUPABASE_ANON_KEY")!;
const SERVICE_ROLE_KEY = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!;
const CLIENT_ID = Deno.env.get("TWITCH_CLIENT_ID") ?? "";
const CLIENT_SECRET = Deno.env.get("TWITCH_CLIENT_SECRET") ?? "";

const SELF = `${SUPABASE_URL}/functions/v1/twitch`;
const APP_CALLBACK = "written-twitch://callback";
const TTL_SECONDS = 300;
const REPLAY_ENABLED = Deno.env.get("TWITCH_RAW_REPLAY_ENABLED") === "true";

interface Consent {
  userID: string;
  runID: string;
  at: string;
}

const cors = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, content-type, apikey",
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
};

function json(body: unknown, status: number): Response {
  return new Response(JSON.stringify(body), { status, headers: { ...cors, "Content-Type": "application/json" } });
}

function redirect(url: string): Response {
  return new Response(null, { status: 302, headers: { Location: url } });
}

function backToApp(params: Record<string, string>): Response {
  const url = new URL(APP_CALLBACK);
  for (const [k, v] of Object.entries(params)) url.searchParams.set(k, v);
  return redirect(url.toString());
}

const enc = new TextEncoder();
const b64url = (bytes: Uint8Array) =>
  btoa(String.fromCharCode(...bytes)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const unb64url = (s: string) =>
  Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((s.length + 3) % 4)), (c) => c.charCodeAt(0));

async function hmac(payload: string): Promise<string> {
  const key = await crypto.subtle.importKey("raw", enc.encode(SERVICE_ROLE_KEY + ":twitch-state"),
    { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return b64url(new Uint8Array(await crypto.subtle.sign("HMAC", key, enc.encode(payload))));
}

async function aesKey(): Promise<CryptoKey> {
  const raw = await crypto.subtle.digest("SHA-256", enc.encode(SERVICE_ROLE_KEY + ":twitch-ticket"));
  return crypto.subtle.importKey("raw", raw, "AES-GCM", false, ["encrypt", "decrypt"]);
}

async function seal(value: object): Promise<string> {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv }, await aesKey(), enc.encode(JSON.stringify(value))));
  const out = new Uint8Array(iv.length + ct.length);
  out.set(iv); out.set(ct, iv.length);
  return b64url(out);
}

async function open(ticket: string): Promise<any | null> {
  try {
    const bytes = unb64url(ticket);
    const pt = await crypto.subtle.decrypt({ name: "AES-GCM", iv: bytes.slice(0, 12) }, await aesKey(), bytes.slice(12));
    return JSON.parse(new TextDecoder().decode(pt));
  } catch {
    return null;
  }
}

// ─── GET: start and return ───────────────────────────────────────────────────

async function authorizationURL(consent?: Consent): Promise<string> {
  const exp = Math.floor(Date.now() / 1000) + TTL_SECONDS;
  const state = await seal({ kind: "state", exp, consent });
  const url = new URL("https://id.twitch.tv/oauth2/authorize");
  url.searchParams.set("client_id", CLIENT_ID);
  url.searchParams.set("redirect_uri", SELF);
  url.searchParams.set("response_type", "code");
  url.searchParams.set("scope", "user:read:follows");
  url.searchParams.set("state", state);
  url.searchParams.set("force_verify", "false");
  return url.toString();
}

async function start(): Promise<Response> {
  if (!CLIENT_ID || !CLIENT_SECRET) return backToApp({ error: "not_configured" });
  return redirect(await authorizationURL());
}

async function back(p: URLSearchParams): Promise<Response> {
  if (p.get("error")) return backToApp({ error: p.get("error") === "access_denied" ? "cancelled" : "denied" });
  const encoded = p.get("state") ?? "";
  const state = await open(encoded);
  if (state?.kind !== "state" || state.exp < Date.now() / 1000) {
    // An OAuth screen opened by the previous deployment can still return.
    const [nonce, exp, sig] = encoded.split(".");
    if (!nonce || !exp || !sig || sig !== await hmac(`${nonce}.${exp}`) || Number(exp) < Date.now() / 1000) {
      return backToApp({ error: "bad_state" });
    }
  }
  const code = p.get("code") ?? "";
  const r = await fetch("https://id.twitch.tv/oauth2/token", {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      client_id: CLIENT_ID, client_secret: CLIENT_SECRET, code,
      grant_type: "authorization_code", redirect_uri: SELF,
    }).toString(),
  });
  if (!r.ok) return backToApp({ error: "token" });
  const token = (await r.json()).access_token as string;
  return backToApp({
    ticket: await seal({ token, exp: Math.floor(Date.now() / 1000) + TTL_SECONDS, consent: state?.consent }),
  });
}

// ─── POST: read, then revoke ─────────────────────────────────────────────────

async function signedInOwner(req: Request): Promise<string | null> {
  const auth = req.headers.get("Authorization") ?? "";
  if (!auth.startsWith("Bearer ")) return null;
  const r = await fetch(`${SUPABASE_URL}/auth/v1/user`, { headers: { apikey: ANON_KEY, Authorization: auth } });
  if (!r.ok) return null;
  const user = await r.json();
  return typeof user.id === "string" ? user.id : null;
}

async function archiveRequest(path: string, body: object, method = "POST", prefer = "return=minimal"): Promise<Response> {
  return await fetch(`${SUPABASE_URL}/rest/v1/${path}`, {
    method,
    headers: {
      apikey: SERVICE_ROLE_KEY,
      Authorization: `Bearer ${SERVICE_ROLE_KEY}`,
      "Content-Type": "application/json",
      Prefer: prefer,
    },
    body: JSON.stringify(body),
  });
}

async function savePage(consent: Consent, page: ArchivePage): Promise<void> {
  const payload = {
    user_id: consent.userID,
    run_id: consent.runID,
    endpoint: page.endpoint,
    page_number: page.pageNumber,
    raw_body: page.body,
  };
  // One retry for a transient cloud failure. The primary key makes a retry
  // safe even when the first request committed and its response was lost.
  const send = () => archiveRequest("twitch_replay_archive_pages", payload, "POST",
    "resolution=ignore-duplicates,return=minimal");
  let response = await send().catch(() => null);
  if (!response || response.status >= 500) response = await send();
  if (!response.ok) throw new Error("archive_write_failed");
}

async function finishArchive(consent: Consent, failure: string | null): Promise<void> {
  const query = new URLSearchParams({ user_id: `eq.${consent.userID}`, run_id: `eq.${consent.runID}` });
  const r = await archiveRequest(`twitch_replay_archives?${query}`, {
    finished_at: new Date().toISOString(),
    failure,
  }, "PATCH", "return=representation");
  if (!r.ok || (await r.json()).length !== 1) throw new Error("archive_finish_failed");
}

async function library(req: Request): Promise<Response> {
  if (!CLIENT_ID || !CLIENT_SECRET) return json({ error: "not_configured" }, 503);
  const owner = await signedInOwner(req);
  if (!owner) return json({ error: "not_signed_in" }, 401);
  const input = await req.json().catch(() => ({}));
  if (input?.mode === "prepare_archive") {
    if (!REPLAY_ENABLED) return json({ error: "archive_unavailable" }, 503);
    const consent = { userID: owner, runID: crypto.randomUUID(), at: new Date().toISOString() };
    return json({ authorization_url: await authorizationURL(consent) }, 200);
  }
  const sealed = await open(typeof input?.ticket === "string" ? input.ticket : "");
  if (typeof sealed?.token !== "string" || sealed.exp < Date.now() / 1000) {
    return json({ error: "ticket_expired" }, 403);
  }
  const token = sealed.token as string;
  const consent = sealed.consent as Consent | undefined;
  if ((input?.archive === true && !consent) || (consent && consent.userID !== owner)) {
    return json({ error: "archive_account_mismatch" }, 403);
  }

  let archiveStarted = false;
  let revoke = true;
  try {
    if (consent) {
      if (!REPLAY_ENABLED) return json({ error: "archive_unavailable" }, 503);
      const started = await archiveRequest("rpc/begin_twitch_replay_archive", {
        p_user_id: owner, p_run_id: consent.runID, p_consent_at: consent.at,
      });
      if (!started.ok) {
        // A retry that lost the response may overlap the original capture.
        if (started.status === 409) revoke = false;
        return json({ error: started.status === 409 ? "archive_conflict" : "archive_unavailable" },
          started.status === 409 ? 409 : 503);
      }
      archiveStarted = true;
    }
    const result = await collectTwitch(
      (path) => fetch(`https://api.twitch.tv/helix/${path}`, {
        headers: { "Client-Id": CLIENT_ID, Authorization: `Bearer ${token}` },
      }),
      (page) => consent ? savePage(consent, page) : Promise.resolve(),
    );
    if (consent) await finishArchive(consent, null);
    return json(result, 200);
  } catch (error) {
    const failure = error instanceof TwitchReadError ? `${error.endpoint}:${error.status ?? "invalid_response"}`
      : "capture_interrupted";
    if (archiveStarted && consent) await finishArchive(consent, failure).catch(() => {});
    return json({ error: archiveStarted ? "archive_partial" : "twitch_read_failed" }, 502);
  } finally {
    if (revoke) await fetch("https://id.twitch.tv/oauth2/revoke", {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ client_id: CLIENT_ID, token }).toString(),
    }).catch(() => {});
  }
}

Deno.serve(async (req: Request) => {
  if (req.method === "OPTIONS") return new Response("ok", { headers: cors });
  const url = new URL(req.url);
  if (req.method === "GET" && url.searchParams.get("mode") === "start") return await start();
  if (req.method === "GET" && (url.searchParams.has("code") || url.searchParams.has("error"))) return await back(url.searchParams);
  if (req.method === "POST") return await library(req);
  return json({ error: "Method not allowed" }, 405);
});
