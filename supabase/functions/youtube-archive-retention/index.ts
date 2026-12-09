const bucket = "raw-source-archives";
const batchSize = 100;
const maxBatches = 20;

function equalSecret(received: string | null, expected: string): boolean {
  if (!received || !expected || received.length !== expected.length) return false;
  let difference = 0;
  for (let i = 0; i < expected.length; i++) {
    difference |= received.charCodeAt(i) ^ expected.charCodeAt(i);
  }
  return difference === 0;
}

Deno.serve(async (request) => {
  if (request.method !== "POST") return new Response(null, { status: 405 });
  const secret = Deno.env.get("YOUTUBE_ARCHIVE_RETENTION_SECRET");
  if (!secret || !equalSecret(request.headers.get("x-youtube-archive-retention-secret"), secret)) {
    return new Response(null, { status: 401 });
  }

  const url = Deno.env.get("SUPABASE_URL");
  const serviceKey = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
  if (!url || !serviceKey) return Response.json({ error: "storage_config_missing" }, { status: 503 });
  const headers = {
    apikey: serviceKey,
    Authorization: `Bearer ${serviceKey}`,
    "Content-Type": "application/json",
  };

  let submitted = 0;
  let previous: string | undefined;
  try {
    for (let batch = 0; batch < maxBatches; batch++) {
      const listed = await fetch(`${url}/rest/v1/rpc/expired_youtube_raw_archive_keys`, {
        method: "POST",
        headers,
        body: JSON.stringify({ p_limit: batchSize }),
      });
      if (!listed.ok) return Response.json({ error: "candidate_lookup_failed", submitted }, { status: 502 });
      const objects: { object_key: string }[] = await listed.json();
      const keys = objects.map((object) => object.object_key);
      if (keys.length === 0) return Response.json({ submitted });
      const fingerprint = JSON.stringify(keys);
      if (fingerprint === previous) {
        return Response.json({ error: "objects_still_listed", submitted }, { status: 502 });
      }

      const removed = await fetch(`${url}/storage/v1/object/${bucket}`, {
        method: "DELETE",
        headers,
        body: JSON.stringify({ prefixes: keys }),
      });
      if (!removed.ok) return Response.json({ error: "storage_delete_failed", submitted }, { status: 502 });
      submitted += keys.length;
      previous = fingerprint;
    }
  } catch {
    return Response.json({ error: "storage_request_failed", submitted }, { status: 502 });
  }

  return Response.json({ error: "batch_limit_reached", submitted }, { status: 503 });
});
