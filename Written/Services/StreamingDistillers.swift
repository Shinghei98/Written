import Foundation

/// Netflix and Crunchyroll: the Media branch's streaming sources (owner,
/// 2026-11-28). Both connect by `WebHistoryImporter` with the login kept by
/// `StreamingCredentials`; this file is what each service's pages are, what to
/// read on them, and how the answer becomes rows. **Their endpoints are the
/// sites' own and undocumented** — expect to adjust when a site changes, and
/// read the failure message: each says which step stopped.
struct StreamingDistiller {
    let service: String

    var displayName: String { service == "netflix" ? "Netflix" : "Crunchyroll" }

    /// Connect: ask for the login when none is stored (or `askAgain`), keep it,
    /// sign in, read, parse.
    @MainActor
    func distill(askAgain: Bool = false) async throws -> [DistilledRecord] {
        var login = askAgain ? nil : StreamingCredentials.read(service)
        if login == nil {
            let asked = try await StreamingCredentials.ask(serviceName: displayName)
            StreamingCredentials.save(asked, for: service)
            login = asked
        }
        var config = self.config
        config.login = login
        let text = try await WebHistoryImporter.run(config)
        let records = try parse(text, collectedAt: Date())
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
        service == "netflix" ? Self.netflix : Self.crunchyroll
    }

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
