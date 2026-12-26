// The caller holds an opaque, expiring lease. Only the database can pick a
// storage path. Neither the service key nor a reusable URL goes to a worker.
const project = Deno.env.get("SUPABASE_URL")!;
const key = Deno.env.get("SUPABASE_ANON_KEY")!;
const uuid = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/;
const archive = /^(chewy|petsmart)_orders__[A-F0-9]{8}(-[A-F0-9]{4}){3}-[A-F0-9]{12}__(manifest|page-[1-9][0-9]{0,5})[.]json[.]gz$/;

Deno.serve(async (req: Request) => {
  if (req.method !== "POST") return new Response(null, { status: 405 });
  if (project !== "https://cijwovvfnudkphjhlvxs.supabase.co") return new Response(null, { status: 403 });
  const Authorization = req.headers.get("authorization") ?? "";
  if (!Authorization.startsWith("Bearer ")) return new Response(null, {status:401});
  const auth = { apikey: key, Authorization };
  const ticket = req.headers.get("x-written-ticket") ?? "";
  const file = req.headers.get("x-written-file") ?? "";
  if (!uuid.test(ticket) || !archive.test(file)) return new Response(null, { status: 403 });
  try {
    const result = await fetch(project + "/rest/v1/rpc/written_test_pet_archive_path", {
      method: "POST", headers: { ...auth, "Content-Type": "application/json" },
      body: JSON.stringify({ p_ticket: ticket, p_file: file }),
      redirect: "error", signal: AbortSignal.timeout(8000),
    });
    if (!result.ok) return new Response(null, { status: 502 });
    const path = await result.json();
    if (typeof path !== "string") return new Response(null, { status: 403 });
    const parts = path.split("/");
    if (parts.pop() !== file || parts.length < 1 || parts.length > 2 || !parts.every(s => uuid.test(s))) {
      return new Response(null, { status: 403 });
    }
    const blob = await fetch(project + "/storage/v1/object/authenticated/raw-source-archives/" + path, {
      headers: { ...auth, "Cache-Control": "no-store", "Accept-Encoding": "identity" },
      redirect: "error", signal: AbortSignal.timeout(20000),
    });
    if (blob.status !== 200 || !blob.body || Number(blob.headers.get("Content-Length")) > 5242880) {
      await blob.body?.cancel();
      return new Response(null, { status: 502 });
    }
    return new Response(blob.body, { headers: { "Content-Type": "application/gzip", "Cache-Control": "private, no-store" } });
  } catch {
    return new Response(null, { status: 502 });
  }
});
