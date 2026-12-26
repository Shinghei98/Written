// The worker sends a project publishable key, not a JWT. The public key
// identifies the project. Only the database ticket authorizes an object.
const project = Deno.env.get("SUPABASE_URL")!;
const uuid = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;
const filename = /^([0-9a-f]{32}\.jpg|(internal-import|recall-consent)\.json)$/;
const cache = { "Cache-Control": "private, no-store" };
const deny = (status: number) => new Response(null, { status, headers: cache });

function runtimeKeys(name: string): Record<string, unknown> | null {
  try {
    const keys = JSON.parse(Deno.env.get(name) ?? "{}");
    return keys && typeof keys === "object" && !Array.isArray(keys) ? keys : null;
  } catch {
    return null;
  }
}

function projectKey(value: string | null) {
  if (!value || !/^sb_publishable_[A-Za-z0-9_-]{12,256}$/.test(value)) return false;
  const keys = runtimeKeys("SUPABASE_PUBLISHABLE_KEYS");
  return keys !== null && Object.values(keys).includes(value);
}

function serverHeaders(): Record<string, string> | null {
  const keys = runtimeKeys("SUPABASE_SECRET_KEYS");
  if (!keys) return null;
  const key = keys.default ?? Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
  if (typeof key !== "string") return null;
  if (/^sb_secret_[A-Za-z0-9_-]{12,256}$/.test(key)) return { apikey: key };
  // Legacy test runtimes still provide a service_role JWT.
  if (keys.default === undefined && /^[\w-]+\.[\w-]+\.[\w-]+$/.test(key)) {
    return { apikey: key, Authorization: `Bearer ${key}` };
  }
  return null;
}

async function digest(data: string | Uint8Array<ArrayBuffer>) {
  const bytes = typeof data === "string" ? new TextEncoder().encode(data) : data;
  return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)))
    .map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function resolve(ticket: string, file: string, auth: Record<string, string>) {
  const result = await fetch(project + "/rest/v1/rpc/profile_archive_path", {
    method: "POST", headers: { ...auth, "Content-Type": "application/json" },
    body: JSON.stringify({ p_ticket: ticket, p_file: file }),
    redirect: "error", signal: AbortSignal.timeout(8000),
  });
  if (!result.ok) {
    await result.body?.cancel();
    throw Error("lookup");
  }
  return await result.json();
}

// Buffer at most the verified object size, including for chunked bodies.
// A disconnect or replacement during download must prevent delivery.
async function bounded(blob: Response, size: number) {
  const length = blob.headers.get("Content-Length");
  if (blob.status !== 200 || !blob.body || (length !== null && Number(length) !== size)) {
    await blob.body?.cancel();
    throw Error("object");
  }
  const reader = blob.body.getReader();
  const data = new Uint8Array(size);
  let offset = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      if (offset + value.byteLength > size) throw Error("overflow");
      data.set(value, offset);
      offset += value.byteLength;
    }
    if (offset !== size) throw Error("truncated");
    return data;
  } finally {
    await reader.cancel();
  }
}

Deno.serve(async (req: Request) => {
  if (req.method !== "POST") return deny(405);
  if (!projectKey(req.headers.get("apikey"))) return deny(401);
  const ticket = req.headers.get("x-written-ticket") ?? "";
  const file = req.headers.get("x-written-file") ?? "";
  const scope = req.headers.get("x-written-scope");
  const version = req.headers.get("x-written-version");
  if (!uuid.test(ticket) || !filename.test(file) || !scope) return deny(403);
  const auth = serverHeaders();
  if (!auth) return deny(503);
  try {
    const item = await resolve(ticket, file, auth);
    const limit = file.endsWith(".jpg") ? 5242880 : 65536;
    if (typeof item?.path !== "string" || !Number.isInteger(item.bytes) ||
        item.bytes <= 0 || item.bytes > limit || typeof item.version !== "string" || !item.version) {
      return deny(403);
    }
    const parts = item.path.split("/");
    if (parts.pop() !== file || parts.length < 1 || parts.length > 2 ||
        !parts.every((part: string) => uuid.test(part)) || scope !== await digest(item.path) ||
        (version !== null && version !== await digest(item.version))) return deny(403);
    const blob = await fetch(project + "/storage/v1/object/authenticated/library-photos/" +
      item.path + "?cacheNonce=" + crypto.randomUUID(), {
      headers: { ...auth, ...cache, "Accept-Encoding": "identity" },
      redirect: "error", signal: AbortSignal.timeout(18000),
    });
    const data = await bounded(blob, item.bytes);
    const hash = await digest(data);
    const current = await resolve(ticket, file, auth);
    if (current?.path !== item.path || current.version !== item.version || current.bytes !== item.bytes) {
      return deny(403);
    }
    return new Response(data, { headers: {
      ...cache, "Content-Type": "application/octet-stream", "x-written-sha256": hash,
    } });
  } catch {
    return deny(502);
  }
});
