// Twitch: the Games branch's second source (owner, 2026-11-28).
//
// **An official API and a real consent screen**, unlike Netflix: the user
// approves on Twitch's own page and Written never sees a password. Twitch's
// authorization-code flow needs a client secret, which may not ship in an app,
// so this function holds it — the same arrangement as `steam`.
//
//   GET  ?mode=start    The app opens this in its sign-in sheet. Redirects to
//                       Twitch's consent screen asking for `user:read:follows`
//                       only, with a signed, expiring `state`.
//   GET  ?code=…        Twitch returns here. The state is checked, the code
//                       exchanged for an access token, and the browser sent
//                       back to the app (`written-twitch://callback`) with the
//                       token *encrypted* into a five-minute ticket — the raw
//                       token never travels in a URL.
//   POST                The app, with a real Written session, redeems the
//                       ticket: profile, every followed channel, what each
//                       streams (game, title, tags, language), which are live.
//                       **The token is revoked the moment the reading is
//                       done** — nothing is kept, here or at Twitch. A
//                       connection is a snapshot; reconnecting refreshes it.
//
// Twitch exposes no watch history to apps; follows are what there is.
//
// Secrets: TWITCH_CLIENT_ID, TWITCH_CLIENT_SECRET (dev.twitch.tv). The OAuth
// redirect URL registered there must be exactly this function's URL.
// **Deploy with JWT verification OFF**: both GETs are browser redirects; the
// POST checks the Written session itself.

const SUPABASE_URL = Deno.env.get("SUPABASE_URL")!;
const ANON_KEY = Deno.env.get("SUPABASE_ANON_KEY")!;
const SERVICE_ROLE_KEY = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!;
const CLIENT_ID = Deno.env.get("TWITCH_CLIENT_ID") ?? "";
const CLIENT_SECRET = Deno.env.get("TWITCH_CLIENT_SECRET") ?? "";

const SELF = `${SUPABASE_URL}/functions/v1/twitch`;
const APP_CALLBACK = "written-twitch://callback";
const TTL_SECONDS = 300;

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

async function start(): Promise<Response> {
  if (!CLIENT_ID || !CLIENT_SECRET) return backToApp({ error: "not_configured" });
  const nonce = b64url(crypto.getRandomValues(new Uint8Array(16)));
  const exp = String(Math.floor(Date.now() / 1000) + TTL_SECONDS);
  const state = `${nonce}.${exp}.${await hmac(`${nonce}.${exp}`)}`;
  const url = new URL("https://id.twitch.tv/oauth2/authorize");
  url.searchParams.set("client_id", CLIENT_ID);
  url.searchParams.set("redirect_uri", SELF);
  url.searchParams.set("response_type", "code");
  url.searchParams.set("scope", "user:read:follows");
  url.searchParams.set("state", state);
  url.searchParams.set("force_verify", "false");
  return redirect(url.toString());
}

async function back(p: URLSearchParams): Promise<Response> {
  if (p.get("error")) return backToApp({ error: p.get("error") === "access_denied" ? "cancelled" : "denied" });
  const [nonce, exp, sig] = (p.get("state") ?? "").split(".");
  if (!nonce || !exp || !sig || sig !== (await hmac(`${nonce}.${exp}`)) || Number(exp) < Date.now() / 1000) {
    return backToApp({ error: "bad_state" });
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
  return backToApp({ ticket: await seal({ token, exp: Math.floor(Date.now() / 1000) + TTL_SECONDS }) });
}

// ─── POST: read, then revoke ─────────────────────────────────────────────────

async function signedIn(req: Request): Promise<boolean> {
  const auth = req.headers.get("Authorization") ?? "";
  if (!auth.startsWith("Bearer ")) return false;
  const r = await fetch(`${SUPABASE_URL}/auth/v1/user`, { headers: { apikey: ANON_KEY, Authorization: auth } });
  return r.ok;
}

async function helix(token: string, path: string): Promise<any> {
  const r = await fetch(`https://api.twitch.tv/helix/${path}`, {
    headers: { "Client-Id": CLIENT_ID, Authorization: `Bearer ${token}` },
  });
  return r.ok ? await r.json() : { _status: r.status };
}

async function library(req: Request): Promise<Response> {
  if (!CLIENT_ID || !CLIENT_SECRET) return json({ error: "not_configured" }, 503);
  if (!(await signedIn(req))) return json({ error: "not_signed_in" }, 401);
  let ticket = "";
  try { ticket = (await req.json()).ticket ?? ""; } catch { /* empty */ }
  const sealed = await open(ticket);
  if (!sealed?.token || sealed.exp < Date.now() / 1000) return json({ error: "ticket_expired" }, 403);
  const token = sealed.token as string;

  try {
    const user = (await helix(token, "users")).data?.[0] ?? null;
    if (!user) return json({ error: "no_user" }, 502);

    // Every followed channel, a hundred at a time.
    const follows: any[] = [];
    let cursor = "";
    for (let page = 0; page < 50; page++) {
      const j = await helix(token, `channels/followed?user_id=${user.id}&first=100${cursor ? `&after=${cursor}` : ""}`);
      follows.push(...(j.data ?? []));
      cursor = j.pagination?.cursor ?? "";
      if (!cursor) break;
    }

    // What each one streams: category, title, tags, language.
    const channels: any[] = [];
    const ids = follows.map((f) => f.broadcaster_id);
    for (let i = 0; i < ids.length; i += 100) {
      const q = ids.slice(i, i + 100).map((id) => `broadcaster_id=${id}`).join("&");
      channels.push(...((await helix(token, `channels?${q}`)).data ?? []));
    }

    const live = (await helix(token, `streams/followed?user_id=${user.id}&first=100`)).data ?? [];
    return json({ user, follows, channels, live }, 200);
  } finally {
    // Nothing kept: the token dies the moment the reading is done.
    await fetch("https://id.twitch.tv/oauth2/revoke", {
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
