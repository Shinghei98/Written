// Only the student RPC can authorize this read. The publishable key is a
// project binding. The active student lease is checked before and after storage.
const host = Deno.env.get("SUPABASE_URL")!;
const uuid = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;
const fileName = /^(?:[0-9a-f]{32}\.jpg|internal-import\.json)$/;
const cache = { "Cache-Control": "private, no-store" };
const deny = (status: number) => new Response(null, { status, headers: cache });

function keys(name: string): Record<string, unknown> | null {
  try {
    const values = JSON.parse(Deno.env.get(name) ?? "{}");
    return values && typeof values === "object" && !Array.isArray(values) ? values : null;
  } catch {
    return null;
  }
}

function service(): Record<string, string> | null {
  const values = keys("SUPABASE_SECRET_KEYS");
  if (!values) return null;
  const key = values.default ?? Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
  if (typeof key !== "string") return null;
  if (/^sb_secret_[A-Za-z0-9_-]{12,256}$/.test(key)) return { apikey: key };
  if (values.default === undefined && /^[\w-]+\.[\w-]+\.[\w-]+$/.test(key)) {
    return { apikey: key, Authorization: "Bearer " + key };
  }
  return null;
}

async function digest(data: string | Uint8Array<ArrayBuffer>) {
  const bytes = typeof data === "string" ? new TextEncoder().encode(data) : data;
  return Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)))
    .map(b => b.toString(16).padStart(2, "0")).join("");
}

async function lookup(ticket: string, file: string, auth: Record<string, string>) {
  const response = await fetch(host + "/rest/v1/rpc/student_profile_archive_path", {
    method: "POST", headers: { ...auth, "Content-Type": "application/json" },
    body: JSON.stringify({ p_ticket: ticket, p_file: file }),
    redirect: "error", signal: AbortSignal.timeout(8000),
  });
  if (!response.ok) {
    await response.body?.cancel();
    throw Error("lookup");
  }
  return await response.json();
}

async function download(path: string, size: number, auth: Record<string, string>) {
  const url = host + "/storage/v1/object/authenticated/library-photos/" + path;
  const response = await fetch(url + "?cacheNonce=" + crypto.randomUUID(), {
    headers: { ...auth, ...cache, "Accept-Encoding": "identity" },
    redirect: "error", signal: AbortSignal.timeout(18000),
  });
  const length = response.headers.get("Content-Length");
  if (response.status !== 200 || !response.body || (length !== null && Number(length) !== size)) {
    await response.body?.cancel();
    throw Error("object");
  }
  const reader = response.body.getReader();
  const bytes = new Uint8Array(size);
  let offset = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      if (offset + value.byteLength > size) throw Error("overflow");
      bytes.set(value, offset);
      offset += value.byteLength;
    }
    if (offset !== size) throw Error("truncated");
    return bytes;
  } finally {
    await reader.cancel();
  }
}

Deno.serve(async (request: Request) => {
  if (request.method !== "POST") return deny(405);
  const key = request.headers.get("apikey") ?? "";
  const published = keys("SUPABASE_PUBLISHABLE_KEYS");
  if (!/^sb_publishable_[A-Za-z0-9_-]{12,256}$/.test(key) ||
      !published || !Object.values(published).includes(key)) return deny(401);
  const ticket = request.headers.get("x-written-ticket") ?? "";
  const file = request.headers.get("x-written-file") ?? "";
  const scope = request.headers.get("x-written-scope") ?? "";
  const version = request.headers.get("x-written-version") ?? "";
  if (!uuid.test(ticket) || !fileName.test(file) ||
      !/^[a-f0-9]{64}$/.test(scope) || !/^[a-f0-9]{64}$/.test(version)) return deny(403);
  const auth = service();
  if (!auth) return deny(503);
  try {
    const item = await lookup(ticket, file, auth);
    if (typeof item?.path !== "string" || !Number.isInteger(item.bytes) ||
        item.bytes <= 0 || item.bytes > (file.endsWith(".jpg") ? 5242880 : 65536) ||
        typeof item.version !== "string" || !item.version) return deny(403);
    const parts = item.path.split("/");
    if (parts.pop() !== file || parts.length < 1 || parts.length > 2 ||
        !parts.every((part: string) => uuid.test(part)) ||
        scope !== await digest(item.path) || version !== await digest(item.version)) return deny(403);
    const bytes = await download(item.path, item.bytes, auth);
    const checksum = await digest(bytes);
    const current = await lookup(ticket, file, auth);
    if (current?.path !== item.path || current.version !== item.version || current.bytes !== item.bytes) {
      return deny(403);
    }
    return new Response(bytes, { headers: {
      ...cache, "Content-Type": "application/octet-stream", "x-written-sha256": checksum,
    } });
  } catch {
    return deny(502);
  }
});
