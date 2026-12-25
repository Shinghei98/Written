// pg_cron supplies a short-lived, one-use ticket. Its only authority is to
// drain the retired folder chosen by the database when the owner disconnected.
const project = Deno.env.get("SUPABASE_URL")!;
const serviceKey = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!;
const headers = {
  apikey: serviceKey,
  Authorization: `Bearer ${serviceKey}`,
  "Content-Type": "application/json",
};
const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

type Batch = {
  owner: string;
  root: string;
  bucket: string;
  keys: string[];
  ticket: string;
};

function validBatch(batch: Batch): boolean {
  if (!uuid.test(batch.owner) || !uuid.test(batch.ticket) ||
      !["library-photos", "raw-source-archives"].includes(batch.bucket)) return false;
  const [owner, generation, extra] = batch.root.split("/");
  if (owner !== batch.owner || extra !== undefined ||
      (generation !== undefined && !uuid.test(generation))) return false;
  const prefix = batch.root + "/";
  return Array.isArray(batch.keys) && batch.keys.length > 0 && batch.keys.length <= 100 &&
    batch.keys.every(key => {
      if (typeof key !== "string" || !key.startsWith(prefix)) return false;
      const file = key.slice(prefix.length);
      return file && file !== "." && file !== ".." && !file.includes("/") && !file.includes("\\");
    });
}

Deno.serve(async (req: Request) => {
  if (req.method !== "POST") return new Response(null, { status: 405 });
  let ticket = req.headers.get("x-written-cleanup-ticket") ?? "";
  if (!uuid.test(ticket)) return new Response(null, { status: 401 });

  const deadline = Date.now() + 45_000;
  let batches = 0;
  let previous = "";
  try {
    for (;;) {
      // Leave enough time to finish an in-flight DELETE and hand the job
      // back to cron before the scheduler's HTTP deadline.
      const pause = batches >= 20 || Date.now() >= deadline;
      const claim = await fetch(`${project}/rest/v1/rpc/next_import_cleanup_batch`, {
        method: "POST", headers, redirect: "error", signal: AbortSignal.timeout(8_000),
        body: JSON.stringify({ p_ticket: ticket, p_yield: pause }),
      });
      if (!claim.ok) return new Response(null, { status: 502 });
      const batch = await claim.json();
      if (!batch) return new Response(null, { status: 401 });
      if (batch.finished === true) return Response.json({ batches });
      if (pause || !validBatch(batch)) return new Response(null, { status: 502 });
      const first = batch.bucket + "/" + batch.keys[0];
      if (first === previous) return new Response(null, { status: 502 });
      previous = first;
      const deletion = await fetch(`${project}/storage/v1/object/${batch.bucket}`, {
        method: "DELETE", headers, redirect: "error", signal: AbortSignal.timeout(25_000),
        body: JSON.stringify({ prefixes: batch.keys }),
      });
      await deletion.body?.cancel();
      if (!deletion.ok) return new Response(null, { status: 502 });
      batches += 1;
      ticket = batch.ticket;
    }
  } catch {
    // The durable lease expires on any failure. Never log keys or tickets.
    return new Response(null, { status: 502 });
  }
});
