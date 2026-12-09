export type Endpoint = "users" | "channels/followed" | "channels" | "streams/followed";

export interface ArchivePage {
  endpoint: Endpoint;
  pageNumber: number;
  body: string;
}

interface TwitchRow {
  [key: string]: unknown;
}

interface Page {
  data: TwitchRow[];
  pagination?: { cursor?: string };
}

export interface TwitchLibrary {
  user: TwitchRow;
  follows: TwitchRow[];
  channels: TwitchRow[];
  live: TwitchRow[];
}

export class TwitchReadError extends Error {
  readonly endpoint: Endpoint;
  readonly status?: number;

  constructor(endpoint: Endpoint, status?: number) {
    super("twitch_read_failed");
    this.endpoint = endpoint;
    this.status = status;
  }
}

export async function collectTwitch(
  load: (path: string) => Promise<Response>,
  save: (page: ArchivePage) => Promise<void>,
): Promise<TwitchLibrary> {
  async function read(endpoint: Endpoint, pageNumber: number, query = new URLSearchParams()): Promise<Page> {
    const response = await load(query.size ? `${endpoint}?${query}` : endpoint);
    if (!response.ok) throw new TwitchReadError(endpoint, response.status);
    const body = await response.text();
    await save({ endpoint, pageNumber, body });
    let page: Page;
    try {
      page = JSON.parse(body);
    } catch {
      throw new TwitchReadError(endpoint);
    }
    if (!Array.isArray(page?.data)) throw new TwitchReadError(endpoint);
    return page;
  }

  async function paginate(endpoint: Endpoint, userID: string): Promise<TwitchRow[]> {
    const rows: TwitchRow[] = [];
    const query = new URLSearchParams({ user_id: userID, first: "100" });
    const seen = new Set<string>();
    for (let number = 1; ; number++) {
      const page = await read(endpoint, number, query);
      rows.push(...page.data);
      const cursor = page.pagination?.cursor;
      if (!cursor) return rows;
      if (seen.has(cursor)) throw new TwitchReadError(endpoint);
      seen.add(cursor);
      query.set("after", cursor);
    }
  }

  const user = (await read("users", 1)).data[0];
  if (typeof user?.id !== "string" || !user.id) throw new TwitchReadError("users");
  const follows = await paginate("channels/followed", user.id);

  const channels: TwitchRow[] = [];
  const ids = [...new Set(follows.map((follow) => follow.broadcaster_id))];
  for (let offset = 0; offset < ids.length; offset += 100) {
    const query = new URLSearchParams();
    for (const id of ids.slice(offset, offset + 100)) {
      if (typeof id !== "string" || !id) throw new TwitchReadError("channels/followed");
      query.append("broadcaster_id", id);
    }
    const batch = await read("channels", offset / 100 + 1, query);
    channels.push(...batch.data);
  }

  const live = await paginate("streams/followed", user.id);
  return { user, follows, channels, live };
}
