// Keep the provider action with the ID. Unknown results fail the job before any records change.
export class WorkerError extends Error {}

const numericID = /^[0-9]{1,25}$/;
type Kind = "tweets" | "users";

export function noticesFor(text: string, submitted: Set<string>, kind: Kind) {
  const notices = [];
  for (const line of text.split("\n")) {
    if (!line.trim()) continue;
    const notice = JSON.parse(line);
    if (typeof notice.id !== "string" || !numericID.test(notice.id) || !submitted.has(notice.id) ||
        !(kind === "tweets" ? ["delete", "rehydrate", "scrub_geo"] : ["delete"]).includes(notice.action)) {
      throw new WorkerError("unexpected_x_compliance_result");
    }
    notices.push({
      kind: kind === "tweets" ? "post" : "x_user", id: notice.id, action: notice.action,
      reason: typeof notice.reason === "string" && /^[a-z_]{1,48}$/.test(notice.reason) ? notice.reason : null,
    });
  }
  return notices;
}
