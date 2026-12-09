export interface ReplayConsent {
  userID: string;
  runID: string;
  at: string;
}

interface RawResponse {
  endpoint: string;
  pageNumber: number;
  body: string;
  status?: number;
}

export async function signedInOwner(req: Request): Promise<string | null> {
  const authorization = req.headers.get("Authorization") ?? "";
  if (!authorization.startsWith("Bearer ")) return null;
  const url = Deno.env.get("SUPABASE_URL")!;
  const response = await fetch(`${url}/auth/v1/user`, {
    headers: { apikey: Deno.env.get("SUPABASE_ANON_KEY")!, Authorization: authorization },
  });
  if (!response.ok) return null;
  const user = await response.json();
  return typeof user.id === "string" ? user.id : null;
}

export function providerReplay(provider: "steam" | "twitch", consent: ReplayConsent) {
  const url = Deno.env.get("SUPABASE_URL")!;
  const serviceKey = Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!;
  const archives = `${provider}_replay_archives`;
  async function request(path: string, body: object, method = "POST", prefer = "return=minimal"): Promise<Response> {
    return await fetch(`${url}/rest/v1/${path}`, {
      method,
      headers: {
        apikey: serviceKey,
        Authorization: `Bearer ${serviceKey}`,
        "Content-Type": "application/json",
        Prefer: prefer,
      },
      body: JSON.stringify(body),
    });
  }

  return {
    begin: () => request(`rpc/begin_${provider}_replay_archive`, {
      p_user_id: consent.userID,
      p_run_id: consent.runID,
      p_consent_at: consent.at,
    }),
    async save(page: RawResponse): Promise<void> {
      const payload = {
        user_id: consent.userID,
        run_id: consent.runID,
        endpoint: page.endpoint,
        page_number: page.pageNumber,
        raw_body: page.body,
        http_status: page.status,
      };
      // A retry can safely repeat the same insert if only the response was lost.
      const send = () => request(`${provider}_replay_archive_pages`, payload, "POST",
        "resolution=ignore-duplicates,return=minimal");
      let response = await send().catch(() => null);
      if (!response || response.status >= 500) response = await send();
      if (!response.ok) throw new Error("archive_write_failed");
    },
    async finish(failure: string | null): Promise<void> {
      const query = new URLSearchParams({ user_id: `eq.${consent.userID}`, run_id: `eq.${consent.runID}` });
      const response = await request(`${archives}?${query}`, {
        finished_at: new Date().toISOString(),
        failure,
      }, "PATCH", "return=representation");
      if (!response.ok || (await response.json()).length !== 1) throw new Error("archive_finish_failed");
    },
  };
}
