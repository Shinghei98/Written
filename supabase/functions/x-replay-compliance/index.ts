import { noticesFor, WorkerError } from "./notices.ts";

const origin = "https://api.x.com";
const collection = origin + "/2/compliance/jobs";
const numericID = /^[0-9]{1,25}$/;
const kinds = ["tweets", "users"] as const;
type Kind = typeof kinds[number];
type State = "created" | "pending" | "complete" | "idle" | "failed";

interface Job {
  id: string;
  name: string;
  type: Kind;
  status: string;
  upload_url: string;
  upload_expires_at: string;
  download_url: string;
}

async function equalSecret(left: string, right: string): Promise<boolean> {
  if (!left || !right) return false;
  const digest = (value: string) => crypto.subtle.digest("SHA-256", new TextEncoder().encode(value));
  const [one, two] = await Promise.all([digest(left), digest(right)]);
  const b = new Uint8Array(two);
  return new Uint8Array(one).reduce((difference, byte, index) => difference | (byte ^ b[index]), 0) === 0;
}

function jobPath(job: Job, operation: "upload" | "download"): string {
  const url = new URL(operation === "upload" ? job.upload_url : job.download_url);
  if (url.origin !== origin || url.username || url.password || url.hash ||
      url.pathname !== `/2/compliance/jobs/${job.id}/${operation}`) {
    throw new WorkerError("unexpected_x_transfer_url");
  }
  return url.href;
}

function makeWorker(xBearer: string, projectURL: string, serviceKey: string) {
  function x(url: string, init: RequestInit = {}) {
    const headers = new Headers(init.headers);
    headers.set("Authorization", `Bearer ${xBearer}`);
    return fetch(url, { ...init, headers, redirect: "error", signal: AbortSignal.timeout(15000) });
  }

  async function rpc(name: string, args: object) {
    const request = () => fetch(`${projectURL}/rest/v1/rpc/${name}`, {
      method: "POST",
      headers: { Authorization: `Bearer ${serviceKey}`, apikey: serviceKey, "Content-Type": "application/json" },
      body: JSON.stringify(args), signal: AbortSignal.timeout(12000), redirect: "error",
    });
    let response = await request();
    // One of the two initial claims sometimes returns 401 before PostgREST
    // executes it. Retry only that explicit rejection, with the same lease
    // and credentials. Never retry an ambiguous write or repeat an X upload.
    for (const delay of [250, 750]) {
      if (name !== "claim_x_replay_compliance" || response.status !== 401) break;
      await response.body?.cancel();
      await new Promise(resolve => setTimeout(resolve, delay));
      response = await request();
    }
    if (!response.ok) throw new WorkerError(`${name}_http_${response.status}`);
    return await response.json();
  }

  async function checked(response: Response, operation: string) {
    if (!response.ok) throw new WorkerError(`${operation}_http_${response.status}`);
    return response;
  }

  async function list(kind: Kind): Promise<Job[]> {
    const response = await checked(await x(`${collection}?type=${kind}`), "x_list");
    return (await response.json()).data ?? [];
  }

  async function get(id: string): Promise<Job | null> {
    const response = await x(`${collection}/${id}`);
    if (response.status === 404) return null;
    return (await (await checked(response, "x_status")).json()).data;
  }

  async function create(kind: Kind, name: string): Promise<Job> {
    const response = await x(collection, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ type: kind, name }),
    });
    if (response.status === 409) {
      const recoverable = (await list(kind))
        .find(job => job.name === name && ["created", "in_progress"].includes(job.status));
      if (recoverable) return recoverable;
    }
    return (await (await checked(response, "x_create")).json()).data;
  }

  async function run(kind: Kind): Promise<string> {
    const lease = crypto.randomUUID();
    const name = `written-x-replay-${kind}`;
    const claim = await rpc("claim_x_replay_compliance", { p_kind: kind, p_lease: lease });
    if (!claim) return "not_due";
    const ids: string[] = claim.ids;
    let jobID: string | null = claim.job_id;

    async function save(status: State, id: string | null, submitted: string[] | null = null) {
      const saved = await rpc("set_x_replay_compliance_job", {
        p_kind: kind, p_lease: lease, p_job_id: id, p_status: status, p_submitted_ids: submitted,
      });
      if (!saved) throw new WorkerError("lease_expired");
    }

    try {
      if (!ids.every(id => typeof id === "string" && numericID.test(id))) throw new WorkerError("invalid_archive_id");
      if (!ids.length && !jobID) {
        await save("idle", null);
        return "no_archives";
      }
      const job = jobID ? await get(jobID) : await create(kind, name);
      if (!job || ["failed", "expired", "canceled", "cancelled"].includes(job.status)) {
        await save("failed", null);
        return "job_ended";
      }
      if (job.type !== kind || job.name !== name || !numericID.test(job.id)) throw new WorkerError("unexpected_job_identity");
      jobID = job.id;
      if (job.status === "created") {
        if (!ids.length || Date.parse(job.upload_expires_at) <= Date.now()) {
          await checked(await x(`${collection}/${job.id}`, { method: "DELETE" }), "x_cancel");
          await save("idle", null);
          return "job_canceled";
        }
        await save("created", jobID, ids);
        await checked(await x(jobPath(job, "upload"), {
          method: "PUT", headers: { "Content-Type": "text/plain" }, body: ids.join("\n") + "\n",
        }), "x_upload");
      } else if (job.status === "complete") {
        const response = await checked(await x(jobPath(job, "download")), "x_download");
        const notices = noticesFor(await response.text(), new Set(claim.submitted_ids), kind);
        if (notices.length) {
          await rpc("apply_x_replay_notices", { p_notices: notices });
        }
        await save("complete", null);
        return "complete";
      } else if (job.status !== "in_progress") {
        throw new WorkerError("unknown_job_status");
      }
      await save("pending", jobID);
      return "pending";
    } catch (error) {
      await save("failed", jobID).catch(() => undefined);
      throw error;
    }
  }

  async function probe(kind: Kind) {
    // 0497 returns before acquiring a lease when p_lease is null.
    const result = await rpc("claim_x_replay_compliance", { p_kind: kind, p_lease: null });
    if (result !== null) throw new WorkerError("unexpected_probe_result");
    await list(kind);
    return "available";
  }
  return { probe, run };
}

Deno.serve(async (request) => {
  const secret = Deno.env.get("X_REPLAY_SCHEDULER_SECRET") ?? "";
  if (request.method !== "POST" || !await equalSecret(request.headers.get("x-written-x-scheduler") ?? "", secret)) {
    return Response.json({ error: "unauthorized" }, { status: 401 });
  }
  const bearer = Deno.env.get("X_REPLAY_APP_BEARER");
  const project = Deno.env.get("SUPABASE_URL");
  const service = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY");
  if (!bearer || !project || !service) return Response.json({ error: "worker_not_configured" }, { status: 503 });

  const worker = makeWorker(bearer, project, service);
  const body = await request.json().catch(() => ({}));
  const results: PromiseSettledResult<string>[] = [];
  for (const kind of kinds) {
    const [result] = await Promise.allSettled([body?.probe === true ? worker.probe(kind) : worker.run(kind)]);
    results.push(result);
  }
  const states = Object.fromEntries(results.map((result, index) => [
    kinds[index], result.status === "fulfilled" ? result.value
      : result.reason instanceof WorkerError ? result.reason.message : "worker_failed",
  ]));
  return Response.json(states, { status: results.every(result => result.status === "fulfilled") ? 200 : 502 });
});
