import Foundation

/// Netflix and Crunchyroll: the Media branch's streaming sources (owner,
/// 2026-11-28). Both connect by `WebHistoryImporter` with the login kept by
/// `StreamingCredentials`; this file is what each service's pages are, what to
/// read on them, and how the answer becomes rows. **Their endpoints are the
/// sites' own and undocumented** — expect to adjust when a site changes, and
/// read the failure message: each says which step stopped.
struct StreamingDistiller {
    let service: String

    var displayName: String {
        switch service {
        case "netflix": return "Netflix"
        case "crunchyroll": return "Crunchyroll"
        case "chewy": return "Chewy"
        case "playstation": return "PlayStation"
        default: return "PetSmart"
        }
    }

    /// Connect: the service's own sign-in page, typed into by the person (or
    /// filled from a stored login, unless `askAgain`). What they typed is kept
    /// **only after the read succeeded** — a login that failed is never stored.
    @MainActor
    func distill(askAgain: Bool = false) async throws -> [DistilledRecord] {
        var config = self.config
        config.login = askAgain ? nil : StreamingCredentials.read(service)
        let outcome = try await WebHistoryImporter.runCapturing(config)
        let records = try parse(outcome.text, collectedAt: Date())
        if let typed = outcome.typedLogin { StreamingCredentials.save(typed, for: service) }
        StreamingCredentials.markRefreshed(service)
        return records
    }

    /// The weekly refresh: off screen, stored login only, nil on any failure.
    @MainActor
    func refresh() async -> [DistilledRecord]? {
        guard let login = StreamingCredentials.read(service) else { return nil }
        var config = self.config
        config.login = login
        config.presentsUI = false
        guard let text = try? await WebHistoryImporter.run(config),
              let records = try? parse(text, collectedAt: Date()) else { return nil }
        StreamingCredentials.markRefreshed(service)
        return records
    }

    // MARK: - Pages and scripts

    private var config: WebHistoryImporter.Config {
        switch service {
        case "netflix": return Self.netflix
        case "crunchyroll": return Self.crunchyroll
        case "chewy": return Self.chewy
        case "playstation": return Self.playstation
        default: return Self.petsmart
        }
    }

    // MARK: PlayStation (owner, 2026-11-28)
    //
    // **Sony offers no OAuth and no public API**, so PlayStation connects like
    // Netflix: Sony's own sign-in page, the login kept on the phone, and the
    // game library read by the library page's own session from the GraphQL
    // endpoint that page itself calls (`web.np.playstation.com`). Two lists:
    // the games played on PS4/PS5 (with when), and the games owned. If Sony
    // rotates the persisted-query hashes, the page's own tiles are read
    // instead, and failing both the message names the step.

    private static let playstation = WebHistoryImporter.Config(
        title: "PlayStation",
        startURL: URL(string: "https://library.playstation.com/recently-played")!,
        isLoginPage: { url in
            (url.host?.hasSuffix("account.sony.com") == true && !url.path.contains("/api/"))
                || url.path.contains("signin")
        },
        isReady: { $0.host == "library.playstation.com" },
        redirect: { url in
            guard url.host?.hasSuffix("playstation.com") == true, url.host != "library.playstation.com",
                  !url.path.contains("signin") else { return nil }
            return URL(string: "https://library.playstation.com/recently-played")
        },
        script: """
        const sleep = (ms) => new Promise(r => setTimeout(r, ms));
        await sleep(2500);
        async function op(name, hash, variables) {
          const q = new URLSearchParams({
            operationName: name,
            variables: JSON.stringify(variables),
            extensions: JSON.stringify({ persistedQuery: { version: 1, sha256Hash: hash } }),
          });
          const r = await fetch('https://web.np.playstation.com/api/graphql/v1/op?' + q, {
            credentials: 'include', headers: { 'content-type': 'application/json' } });
          if (!r.ok) return { status: r.status };
          return await r.json();
        }
        const played = [], owned = [];
        const steps = [];
        try {
          const j = await op('getUserGameList', 'e780a6d8b921ef0c59ec01ea5c5255671272ca0d819edb61320914cf7a78b3ae',
            { limit: 500, categories: 'ps4_game,ps5_native_game' });
          played.push(...(j?.data?.gameLibraryTitlesRetrieve?.games || []));
          steps.push('played:' + (j.status || played.length));
        } catch (e) { steps.push('played:error'); }
        try {
          for (let start = 0; start < 5000; start += 200) {
            const j = await op('getPurchasedGameList', '2c045408b0a4d0264bb5a3edfed4efd49fb4749cf8d216be9043768adff905e2',
              { isActive: true, platform: ['ps4', 'ps5'], size: 200, start, sortBy: 'ACTIVE_DATE', sortDirection: 'desc', subscriptionService: 'NONE' });
            const games = j?.data?.purchasedTitlesRetrieve?.games || [];
            owned.push(...games);
            if (games.length < 200) { steps.push('owned:' + (j.status || owned.length)); break; }
          }
        } catch (e) { steps.push('owned:error'); }
        // The page's own tiles, if the queries changed under us.
        let tiles = [];
        if (!played.length && !owned.length) {
          for (let i = 0; i < 12; i++) { window.scrollTo(0, document.body.scrollHeight); await sleep(400); }
          tiles = [...document.querySelectorAll('[data-qa*="game-title"], [data-qa*="gameTitle"], h3, .game-tile__title')]
            .map(e => (e.textContent || '').trim()).filter(t => t && t.length < 120);
          tiles = [...new Set(tiles)];
        }
        if (!played.length && !owned.length && !tiles.length) return JSON.stringify({ kind: 'error', step: steps.join(',') || 'library' });
        const strip = (g) => { const o = {}; for (const [k, v] of Object.entries(g)) if (v === null || typeof v !== 'object') o[k] = v; return o; };
        return JSON.stringify({ kind: 'playstation', played: played.map(strip), owned: owned.map(strip), tiles });
        """
    )

    static func playstationRows(_ body: [String: Any], collectedAt: Date) throws -> [DistilledRecord] {
        let iso = ISO8601DateFormatter()
        iso.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let month = DateFormatter()
        month.locale = Locale(identifier: "en_US_POSIX")
        month.dateFormat = "MMM yyyy"
        var records: [DistilledRecord] = []
        var seen = Set<String>()
        func add(_ game: [String: Any], type: String) {
            let name = game["name"] as? String ?? ""
            guard !name.isEmpty else { return }
            let id = "\(game["titleId"] ?? game["productId"] ?? game["conceptId"] ?? name)"
            guard seen.insert("\(type)|\(id)").inserted else { return }
            let last = (game["lastPlayedDateTime"] as? String).flatMap { iso.date(from: $0) ?? ISO8601DateFormatter().date(from: $0) }
            records.append(DistilledRecord(
                source: "playstation", dataType: type, itemID: id, name: name,
                creator: (game["platform"] as? String ?? "").uppercased(),
                detail: last.map { "Last played \(month.string(from: $0))" } ?? (type == "owned_game" ? "Owned" : "Played"),
                extra: ExtraFields.make(game, skipping: ["name"]), collectedAt: collectedAt))
        }
        for game in body["played"] as? [[String: Any]] ?? [] { add(game, type: "played_game") }
        for game in body["owned"] as? [[String: Any]] ?? [] { add(game, type: "owned_game") }
        for title in body["tiles"] as? [String] ?? [] { add(["name": title], type: "library_game") }
        guard !records.isEmpty else {
            throw WebHistoryImporter.ImportError.failed("That PlayStation account has no games in its library yet.")
        }
        return records
    }

    // MARK: Pet stores (owner, 2026-11-28)
    //
    // Chewy and PetSmart: the account's pets and the products bought, read
    // from the account's own pages after sign-in. **Never payment details,
    // addresses, phone numbers or emails, and never pharmacy or prescription
    // items** — the script drops any field or product that looks like one,
    // and so does `retailRows` after it. Both stores run strong bot detection;
    // the visible sign-in lets a person pass a challenge, the silent weekly
    // refresh often will not.

    private static let chewy = WebHistoryImporter.Config(
        title: "Chewy",
        startURL: URL(string: "https://www.chewy.com/app/account/orderhistory")!,
        // Chewy signs in through its identity server, `/auth/realms/chewy-user/
        // protocol/openid-connect/…`, reached via `/api/login/…`.
        isLoginPage: { url in
            url.path.contains("/login") || url.path.hasPrefix("/auth/") || url.host?.hasPrefix("login.") == true
        },
        isReady: { url in url.host?.contains("chewy.com") == true && url.path.hasPrefix("/app/account") },
        redirect: { url in
            guard url.host?.contains("chewy.com") == true, !url.path.contains("/login"),
                  !url.path.hasPrefix("/auth/"), !url.path.hasPrefix("/app/account") else { return nil }
            return URL(string: "https://www.chewy.com/app/account/orderhistory")
        },
        script: retailScript(
            orders: ["/app/account/orderhistory", "/app/account/autoship"],
            pets: ["/app/account/pets", "/app/account/pet-profiles", "/app/account/petprofile"],
            productLink: #"\/dp\/\d+"#)
    )

    private static let petsmart = WebHistoryImporter.Config(
        title: "PetSmart",
        startURL: URL(string: "https://www.petsmart.com/account/")!,
        isLoginPage: { url in url.path.contains("login") || url.path.contains("sign-in") },
        isReady: { url in
            url.host?.contains("petsmart.com") == true && url.path.hasPrefix("/account")
                && !url.path.contains("login")
        },
        redirect: { url in
            guard url.host?.contains("petsmart.com") == true, !url.path.contains("login"),
                  !url.path.contains("sign-in"), !url.path.hasPrefix("/account") else { return nil }
            return URL(string: "https://www.petsmart.com/account/")
        },
        script: retailScript(
            orders: ["/order-history/", "/account/order-history/", "/account/orders/", "/orders/"],
            pets: ["/account/my-pets/", "/account/pets/", "/my-pets/"],
            productLink: #"-\d{4,}\.html"#)
    )

    /// One script for both stores: fetch each candidate page with the
    /// signed-in session, read the JSON the page embeds and its product links,
    /// and return products and pets — with personal and pharmacy fields gone.
    private static func retailScript(orders: [String], pets: [String], productLink: String) -> String {
        let head = "const ORDERS = \(jsArray(orders)), PETS = \(jsArray(pets));\nconst LINK = new RegExp(\(jsString(productLink)));\n"
        return head + retailBody
    }

    private static func jsArray(_ items: [String]) -> String {
        "[" + items.map(jsString).joined(separator: ", ") + "]"
    }

    private static func jsString(_ s: String) -> String {
        let data = try? JSONSerialization.data(withJSONObject: [s])
        let array = data.flatMap { String(data: $0, encoding: .utf8) } ?? "[\"\"]"
        return String(array.dropFirst().dropLast())
    }

    private static let retailBody = #"""
    const sleep = (ms) => new Promise(r => setTimeout(r, ms));
    await sleep(2000);
    const PRIVATE = /address|street|city|zip|postal|card|payment|billing|phone|email|cvv|expir|account.?number/i;
    const PHARMACY = /pharmacy|prescription|\brx\b|veterinar/i;
    const pages = {};
    const products = new Map();
    const petsFound = new Map();
    function walk(node, visit, depth = 0) {
      if (!node || depth > 14 || typeof node !== 'object') return;
      visit(node);
      for (const k of Object.keys(node)) walk(node[k], visit, depth + 1);
    }
    function clean(o) {
      const out = {};
      for (const [k, v] of Object.entries(o)) {
        if (PRIVATE.test(k) || v === null || typeof v === 'object') continue;
        out[k] = v;
      }
      return out;
    }
    function jsonIn(doc) {
      const blobs = [];
      for (const s of doc.querySelectorAll('script[type="application/json"], script#__NEXT_DATA__, script[type="application/ld+json"]')) {
        try { blobs.push(JSON.parse(s.textContent)); } catch (e) {}
      }
      return blobs;
    }
    async function read(path) {
      try {
        const r = await fetch(path, { credentials: 'include' });
        pages[path] = r.status;
        if (!r.ok) return null;
        return new DOMParser().parseFromString(await r.text(), 'text/html');
      } catch (e) { pages[path] = 'error'; return null; }
    }
    function addProduct(name, url, id, extra) {
      if (!name || PHARMACY.test(name) || (url && PHARMACY.test(url))) return;
      const key = id || url || name;
      const p = products.get(key) || { name, url: url || '', id: id || '', seen: 0, ...extra };
      p.seen += 1;
      products.set(key, p);
    }
    for (const doc of [document, ...(await Promise.all(ORDERS.map(read)))].filter(Boolean)) {
      for (const a of doc.querySelectorAll('a[href]')) {
        const href = a.getAttribute('href') || '';
        const name = (a.getAttribute('title') || a.textContent || '').trim().replace(/\s+/g, ' ');
        if (LINK.test(href) && name.length > 3) addProduct(name, href.split('?')[0], '', {});
      }
      for (const blob of jsonIn(doc)) walk(blob, o => {
        const id = o.sku || o.partNumber || o.catalogEntryId || o.productId;
        const name = o.productName || o.itemName || (id ? o.name : null);
        if (typeof name === 'string' && (id || o.price !== undefined))
          addProduct(name, o.url || o.productUrl || '', String(id || ''), clean(o));
      });
    }
    for (const doc of [document, ...(await Promise.all(PETS.map(read)))].filter(Boolean)) {
      for (const blob of jsonIn(doc)) walk(blob, o => {
        const name = o.petName || (o.species || o.breed || o.petType ? o.name : null);
        if (typeof name === 'string' && (o.species || o.breed || o.petType || o.type === 'Dog' || o.type === 'Cat')) {
          const c = clean(o);
          petsFound.set(name + '|' + (c.species || c.petType || c.type || ''), c);
        }
      });
    }
    return JSON.stringify({ kind: 'retail', products: [...products.values()], pets: [...petsFound.values()], pages });
    """#

    private static let netflix = WebHistoryImporter.Config(
        title: "Netflix",
        startURL: URL(string: "https://www.netflix.com/login?nextpage=https%3A%2F%2Fwww.netflix.com%2Fviewingactivity")!,
        isLoginPage: { $0.host?.contains("netflix.com") == true && $0.path.hasPrefix("/login") },
        isReady: { url in
            url.host?.contains("netflix.com") == true
                && (url.path.hasPrefix("/viewingactivity") || url.path.hasPrefix("/settings/viewed"))
        },
        redirect: { url in
            // Signed in but somewhere else — home, or past the profile picker.
            guard url.host?.contains("netflix.com") == true,
                  url.path == "/browse" || url.path == "/" else { return nil }
            return URL(string: "https://www.netflix.com/viewingactivity")
        },
        script: """
        const sleep = (ms) => new Promise(r => setTimeout(r, ms));
        await sleep(1500);
        // The viewing-activity page's own API, every page of it.
        const build = window.netflix?.reactContext?.models?.serverDefs?.data?.BUILD_IDENTIFIER;
        if (build) {
          let all = [];
          for (let pg = 0; pg < 300; pg++) {
            const r = await fetch(`/api/shakti/${build}/viewingactivity?pg=${pg}&pgSize=100`, { credentials: 'include' });
            if (!r.ok) break;
            const j = await r.json();
            const items = j.viewedItems || [];
            all = all.concat(items);
            if (items.length < 100) break;
          }
          if (all.length) return JSON.stringify({ kind: 'json', items: all });
        }
        // Otherwise Netflix's own "Download all".
        const link = [...document.querySelectorAll('a')].find(a => /csv/i.test(a.href));
        for (const href of [link && link.href, '/viewingactivitycsv'].filter(Boolean)) {
          const r = await fetch(href, { credentials: 'include' });
          if (r.ok) {
            const text = await r.text();
            if (/^\\uFEFF?\\s*"?Title/i.test(text)) return JSON.stringify({ kind: 'csv', text });
          }
        }
        return JSON.stringify({ kind: 'none', build: !!build });
        """
    )

    private static let crunchyroll = WebHistoryImporter.Config(
        title: "Crunchyroll",
        startURL: URL(string: "https://www.crunchyroll.com/login")!,
        isLoginPage: { url in
            (url.host?.hasPrefix("sso.crunchyroll.com") == true) || url.path.contains("/login")
        },
        isReady: { $0.host?.contains("crunchyroll.com") == true && $0.path.contains("/history") },
        redirect: { url in
            guard url.host == "www.crunchyroll.com", !url.path.contains("/login"),
                  !url.path.contains("/history") else { return nil }
            return URL(string: "https://www.crunchyroll.com/history")
        },
        script: """
        const sleep = (ms) => new Promise(r => setTimeout(r, ms));
        await sleep(1500);
        // A token the way the site's own web app gets one: from the signed-in
        // session's refresh cookie, with the client id the page itself carries.
        const ids = [window.__APP_CONFIG__?.cxApiParams?.accountAuthClientId, 'noaihdevm_6iyg0a8l0q', 'cr_web']
          .filter(Boolean);
        let token = null;
        for (const id of ids) {
          const r = await fetch('/auth/v1/token', {
            method: 'POST', credentials: 'include',
            headers: { 'Authorization': 'Basic ' + btoa(id + ':'), 'Content-Type': 'application/x-www-form-urlencoded' },
            body: 'grant_type=etp_rt_cookie',
          });
          if (r.ok) { token = await r.json(); break; }
        }
        if (!token) return JSON.stringify({ kind: 'error', step: 'token' });
        const auth = { 'Authorization': 'Bearer ' + token.access_token };
        let account = token.account_id;
        if (!account) {
          const me = await fetch('/accounts/v1/me', { headers: auth });
          if (me.ok) account = (await me.json()).account_id;
        }
        if (!account) return JSON.stringify({ kind: 'error', step: 'account' });
        let items = [];
        for (let page = 1; page <= 60; page++) {
          const r = await fetch(`/content/v2/${account}/watch-history?page_size=100&page=${page}&locale=en-US`, { headers: auth });
          if (!r.ok) { if (page === 1) return JSON.stringify({ kind: 'error', step: 'history', status: r.status }); break; }
          const data = (await r.json()).data || [];
          items = items.concat(data);
          if (data.length < 100) break;
        }
        return JSON.stringify({ kind: 'json', items });
        """
    )

    // MARK: - Rows

    func parse(_ text: String, collectedAt: Date) throws -> [DistilledRecord] {
        guard let data = text.data(using: .utf8),
              let body = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw WebHistoryImporter.ImportError.failed("\(displayName) sent something unexpected.")
        }
        switch body["kind"] as? String {
        case "json":
            let items = body["items"] as? [[String: Any]] ?? []
            return try service == "netflix"
                ? Self.netflixRows(items, collectedAt: collectedAt)
                : Self.crunchyrollRows(items, collectedAt: collectedAt)
        case "csv":
            return try Self.netflixCSVRows(body["text"] as? String ?? "", collectedAt: collectedAt)
        case "playstation":
            return try Self.playstationRows(body, collectedAt: collectedAt)
        case "retail":
            return try Self.retailRows(source: service, displayName: displayName, body, collectedAt: collectedAt)
        case "error":
            throw WebHistoryImporter.ImportError.failed(
                "\(displayName) didn't let us read your history (step: \(body["step"] as? String ?? "?")). Please try again.")
        default:
            throw WebHistoryImporter.ImportError.failed("Couldn't find your \(displayName) viewing activity.")
        }
    }

    private static let day: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM-dd"
        return f
    }()

    /// One row per viewing, and one per show or film with how often and when.
    private static func rows(
        source: String, viewings: [(id: String, title: String, show: String, date: Date?, extra: String)],
        collectedAt: Date
    ) throws -> [DistilledRecord] {
        guard !viewings.isEmpty else {
            throw WebHistoryImporter.ImportError.failed("No viewing history on that profile yet.")
        }
        var records: [DistilledRecord] = []
        struct Tally { var count = 0, first: Date?, last: Date? }
        var shows: [String: Tally] = [:]
        for v in viewings {
            records.append(DistilledRecord(
                source: source, dataType: "viewing", itemID: v.id, name: v.title, creator: v.show,
                detail: v.date.map { day.string(from: $0) } ?? "", extra: v.extra, collectedAt: collectedAt))
            var t = shows[v.show.isEmpty ? v.title : v.show, default: Tally()]
            t.count += 1
            if let d = v.date { t.first = min(t.first ?? d, d); t.last = max(t.last ?? d, d) }
            shows[v.show.isEmpty ? v.title : v.show] = t
        }
        for (name, t) in shows.sorted(by: { $0.key < $1.key }) {
            var extra = "views=\(t.count)"
            if let f = t.first { extra += ";first=\(day.string(from: f))" }
            if let l = t.last { extra += ";last=\(day.string(from: l))" }
            records.append(DistilledRecord(
                source: source, dataType: "title", itemID: name, name: name, creator: "",
                detail: "\(t.count) viewing\(t.count == 1 ? "" : "s")", extra: extra, collectedAt: collectedAt))
        }
        return records
    }

    static func netflixRows(_ items: [[String: Any]], collectedAt: Date) throws -> [DistilledRecord] {
        let viewings = items.map { item -> (id: String, title: String, show: String, date: Date?, extra: String) in
            let ms = (item["date"] as? Double) ?? (item["date"] as? Int).map(Double.init)
            let date = ms.map { Date(timeIntervalSince1970: $0 / 1000) }
            let title = item["title"] as? String ?? item["videoTitle"] as? String ?? "Untitled"
            let show = item["seriesTitle"] as? String ?? ""
            let movie = item["movieID"].map { "\($0)" } ?? title
            return ("\(movie)-\(ms.map { Int($0) } ?? 0)", title, show, date, ExtraFields.make(item, skipping: ["title"]))
        }
        return try rows(source: "netflix", viewings: viewings, collectedAt: collectedAt)
    }

    /// Netflix's "Download all": `Title,Date`, a title like
    /// `Show: Season 1: Episode`, a date in the account's locale.
    static func netflixCSVRows(_ text: String, collectedAt: Date) throws -> [DistilledRecord] {
        let rowsIn = CSV.parse(text)
        guard let header = rowsIn.first?.map({ $0.lowercased() }),
              let titleIndex = header.firstIndex(of: "title") else {
            throw WebHistoryImporter.ImportError.failed("Couldn't read Netflix's viewing activity file.")
        }
        let dateIndex = header.firstIndex(of: "date")
        let formats = ["M/d/yy", "d/M/yy", "M/d/yyyy", "d/M/yyyy", "yyyy-MM-dd", "dd.MM.yy"]
        func date(_ s: String) -> Date? {
            for format in formats {
                let f = DateFormatter()
                f.locale = Locale(identifier: "en_US_POSIX")
                f.dateFormat = format
                if let d = f.date(from: s) { return d }
            }
            return nil
        }
        let viewings = rowsIn.dropFirst().compactMap { row -> (id: String, title: String, show: String, date: Date?, extra: String)? in
            guard row.count > titleIndex, !row[titleIndex].isEmpty else { return nil }
            let title = row[titleIndex]
            let raw = dateIndex.flatMap { row.count > $0 ? row[$0] : nil } ?? ""
            let parts = title.components(separatedBy: ": ")
            let show = parts.count >= 2 ? parts[0] : ""
            return ("\(title)|\(raw)", title, show, date(raw), "date_raw=\(raw.replacingOccurrences(of: ";", with: " "));format=csv")
        }
        return try rows(source: "netflix", viewings: viewings, collectedAt: collectedAt)
    }

    static func crunchyrollRows(_ items: [[String: Any]], collectedAt: Date) throws -> [DistilledRecord] {
        let iso = ISO8601DateFormatter()
        iso.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let plain = ISO8601DateFormatter()
        let viewings = items.map { item -> (id: String, title: String, show: String, date: Date?, extra: String) in
            let panel = item["panel"] as? [String: Any] ?? [:]
            let episode = panel["episode_metadata"] as? [String: Any] ?? [:]
            let played = item["date_played"] as? String ?? ""
            let date = iso.date(from: played) ?? plain.date(from: played)
            let title = panel["title"] as? String ?? "Untitled"
            let show = episode["series_title"] as? String ?? ""
            var fields = item
            fields.removeValue(forKey: "panel")
            for (k, v) in episode { fields["episode_\(k)"] = v }
            for k in ["id", "type", "slug_title", "description"] { fields["panel_\(k)"] = panel[k] }
            let id = (panel["id"] as? String ?? title) + "-" + played
            return (id, title, show, date, ExtraFields.make(fields))
        }
        return try rows(source: "crunchyroll", viewings: viewings, collectedAt: collectedAt)
    }
}

extension StreamingDistiller {
    /// Pets and purchased products, with the personal and pharmacy filter
    /// applied again on this side: what the page script drops, the parser
    /// drops too.
    static func retailRows(source: String, displayName: String, _ body: [String: Any], collectedAt: Date) throws -> [DistilledRecord] {
        let privateKey = try! NSRegularExpression(
            pattern: "address|street|city|zip|postal|card|payment|billing|phone|email|cvv|expir|account.?number",
            options: .caseInsensitive)
        let pharmacy = try! NSRegularExpression(pattern: #"pharmacy|prescription|\brx\b|veterinar"#, options: .caseInsensitive)
        func matches(_ re: NSRegularExpression, _ s: String) -> Bool {
            re.firstMatch(in: s, range: NSRange(s.startIndex..., in: s)) != nil
        }
        func safe(_ fields: [String: Any]) -> [String: Any] {
            fields.filter { !matches(privateKey, $0.key) }
        }
        var records: [DistilledRecord] = []
        for pet in body["pets"] as? [[String: Any]] ?? [] {
            let fields = safe(pet)
            let name = fields["petName"] as? String ?? fields["name"] as? String ?? "Pet"
            let kind = (fields["species"] ?? fields["petType"] ?? fields["type"]).map { "\($0)" } ?? ""
            let breed = (fields["breed"] ?? fields["breedName"]).map { "\($0)" } ?? ""
            records.append(DistilledRecord(
                source: source, dataType: "pet", itemID: "\(name)|\(kind)", name: name, creator: kind,
                detail: [kind, breed].filter { !$0.isEmpty }.joined(separator: " · "),
                extra: ExtraFields.make(fields, skipping: ["petName", "name"]), collectedAt: collectedAt))
        }
        for product in body["products"] as? [[String: Any]] ?? [] {
            let fields = safe(product)
            guard let name = fields["name"] as? String, !matches(pharmacy, name) else { continue }
            let url = fields["url"] as? String ?? ""
            let id = (fields["id"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? (url.isEmpty ? name : url)
            records.append(DistilledRecord(
                source: source, dataType: "purchased_product", itemID: id, name: name, creator: "",
                detail: displayName, extra: ExtraFields.make(fields, skipping: ["name"]), collectedAt: collectedAt))
        }
        guard !records.isEmpty else {
            let pages = (body["pages"] as? [String: Any] ?? [:]).map { "\($0.key) \($0.value)" }.sorted().joined(separator: ", ")
            throw WebHistoryImporter.ImportError.failed(
                "Couldn't find pets or orders in your \(displayName) account (\(pages.isEmpty ? "no pages" : pages)).")
        }
        return records
    }
}

/// RFC 4180: titles contain commas and quotes, so a plain split would cut
/// "Love, Death & Robots" in two.
enum CSV {
    static func parse(_ text: String) -> [[String]] {
        var rows: [[String]] = [], row: [String] = [], field = ""
        var quoted = false
        var chars = Array(text.hasPrefix("\u{FEFF}") ? String(text.dropFirst()) : text)
        var i = 0
        while i < chars.count {
            let c = chars[i]
            if quoted {
                if c == "\"" {
                    if i + 1 < chars.count, chars[i + 1] == "\"" { field.append("\""); i += 1 } else { quoted = false }
                } else { field.append(c) }
            } else {
                switch c {
                case "\"": quoted = true
                case ",": row.append(field); field = ""
                case "\n", "\r\n":
                    row.append(field); field = ""
                    rows.append(row); row = []
                case "\r": break
                default: field.append(c)
                }
            }
            i += 1
        }
        if !field.isEmpty || !row.isEmpty { row.append(field); rows.append(row) }
        chars.removeAll()
        return rows
    }
}
