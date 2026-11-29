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
        case "amazon": return "Amazon"
        case "petco": return "Petco"
        case "disney_plus": return "Disney+"
        case "hulu": return "Hulu"
        case "prime_video": return "Prime Video"
        case "hbo_max": return "HBO Max"
        default: return "PetSmart"
        }
    }

    /// Connect: the service's own sign-in page, typed into by the person (or
    /// filled from a stored login, unless `askAgain`). What they typed is kept
    /// **only after the read succeeded** — a login that failed is never stored.
    @MainActor
    func distill(askAgain: Bool = false) async throws -> [DistilledRecord] {
        var config = self.config
        // Prime Video signs in with the Amazon account: a stored Amazon login
        // fills it, so connecting both is one sign-in.
        config.login = askAgain ? nil : (StreamingCredentials.read(service)
            ?? (service == "prime_video" ? StreamingCredentials.read("amazon") : nil))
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
        case "netflix":
            var c = Self.netflix
            c.capturesResponses = true
            return c
        case "crunchyroll": return Self.crunchyroll
        case "chewy": return Self.chewy
        case "playstation": return Self.playstation
        case "amazon": return Self.amazon
        case "petco": return Self.petco
        case "disney_plus": return Self.disneyPlus
        case "hulu": return Self.hulu
        case "prime_video": return Self.primeVideo
        case "hbo_max": return Self.hboMax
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

    // MARK: Amazon (owner, 2026-11-28)
    //
    // **Amazon offers no OAuth for orders** — Login with Amazon shares only a
    // profile and postal code, and Order History Reports were retired — so it
    // connects like the pet stores: Amazon's own sign-in page, the login kept
    // on the phone, and the order history read from Amazon's own pages by the
    // signed-in session, year by year. Only what was bought and when — **never
    // payment details, addresses, gift recipients, or pharmacy and
    // prescription items**, filtered in the script and again in `amazonRows`.
    // Amazon asks for codes and puzzles readily: the visible sign-in lets a
    // person finish them; the weekly refresh often will not, and gives up
    // quietly. amazon.com only for now.

    // Mobile sign-in, as Shelf's (owner, 2026-11-28): the phone pages, not a
    // desktop identity.
    private static let amazon = WebHistoryImporter.Config(
        title: "Amazon",
        startURL: URL(string: "https://www.amazon.com/your-orders/orders")!,
        // Amazon's sign-in now runs through `/ax/claim` (email, then
        // password, codes and puzzles) as well as the older `/ap/` pages.
        // Missing `/ax/` sent the email step back to the order page, which sent
        // it back to sign-in — the email screen again, round and round.
        isLoginPage: { url in
            url.host?.contains("amazon.com") == true
                && (url.path.hasPrefix("/ap/") || url.path.hasPrefix("/ax/") || url.path.contains("signin"))
        },
        isReady: { url in
            url.host?.contains("amazon.com") == true
                && (url.path.hasPrefix("/your-orders") || url.path.hasPrefix("/gp/css/order-history")
                    || url.path.hasPrefix("/gp/your-account/order-history"))
        },
        // **Only from the home page**, never "anywhere not recognised": an
        // Amazon step this list does not know must be left alone, not sent
        // away mid-sign-in.
        redirect: { url in
            guard url.host?.contains("amazon.com") == true,
                  url.path == "/" || url.path.hasPrefix("/gp/homepage") || url.path.hasPrefix("/ref=") else { return nil }
            return URL(string: "https://www.amazon.com/your-orders/orders")
        },
        script: """
        const sleep = (ms) => new Promise(r => setTimeout(r, ms));
        await sleep(1200);
        const PHARMACY = /pharmacy|prescription|\\brx\\b|amazon pharmacy/i;
        const DATE = /([A-Z][a-z]+\\.? \\d{1,2}, \\d{4}|\\d{1,2} [A-Z][a-z]+ \\d{4})/;
        const NOYEAR = /(?:Ordered|Delivered|Arriving|Placed)[^A-Za-z]{0,12}(?:on )?([A-Z][a-z]+\\.? \\d{1,2})\\b/;
        const ITEM = /\\/(?:dp|gp\\/product|gp\\/aw\\/d)\\/([A-Z0-9]{10})/;
        const byKey = new Map();
        const pages = {};
        const thisYear = new Date().getFullYear();
        let loads = 0;
        // **Orders first, by their order-details links.** On Amazon's phone
        // pages an order is a card linking to its details (`orderID=`), its
        // items named on their images; product links outside any order
        // ("Buy it again") are not purchases. A card is the largest ancestor
        // of an order link that holds no other order's link.
        const ORDER = /orderI[dD]=([0-9A-Z-]{10,})|\\/order-details\\/([0-9A-Z-]{10,})|\\/od\\/([0-9A-Z-]{10,})/;
        const pathCounts = {};
        function orderId(a) {
          const m = (a.getAttribute('href') || '').match(ORDER);
          return m ? (m[1] || m[2] || m[3]) : '';
        }
        function read(doc, year) {
          let added = 0, links = 0, orders = 0;
          if (!doc || !doc.body) return { added, links, orders, title: 'no document' };
          for (const a of doc.querySelectorAll('a[href]')) {
            try {
              const path = new URL(a.getAttribute('href'), location.origin).pathname.split('/').slice(0, 3).join('/');
              pathCounts[path] = (pathCounts[path] || 0) + 1;
            } catch (e) {}
          }
          const cards = new Map();
          for (const a of doc.querySelectorAll('a[href]')) {
            const id = orderId(a);
            if (!id) continue;
            let card = a;
            while (card.parentElement && card.parentElement !== doc.body) {
              const others = [...card.parentElement.querySelectorAll('a[href]')].some(x => { const o = orderId(x); return o && o !== id; });
              if (others) break;
              card = card.parentElement;
            }
            cards.set(id, card);
          }
          for (const [id, card] of cards) {
            orders++;
            const text = (card.textContent || '').replace(/\\s+/g, ' ');
            let date = (text.match(DATE) || [])[1] || '';
            if (!date) { const n = text.match(NOYEAR); if (n && year) date = n[1] + ', ' + year; }
            const names = new Map();
            for (const el of card.querySelectorAll('a[href], img[alt]')) {
              let title = '', asin = '';
              if (el.tagName === 'IMG') title = (el.getAttribute('alt') || '').trim();
              else {
                const m = (el.getAttribute('href') || '').match(ITEM);
                if (!m) continue;
                links++;
                asin = m[1];
                title = (el.textContent || '').replace(/\\s+/g, ' ').trim();
                if (!title) { const img = el.querySelector('img'); title = img ? (img.getAttribute('alt') || '').trim() : ''; }
              }
              if (!title || title.length < 4 || PHARMACY.test(title) || /^(amazon|prime|logo|image)$/i.test(title)) continue;
              const prev = names.get(title.toLowerCase());
              if (!prev || (!prev.asin && asin)) names.set(title.toLowerCase(), { title, asin });
            }
            for (const { title, asin } of names.values()) {
              const key = id + '|' + title.toLowerCase();
              if (byKey.has(key)) continue;
              byKey.set(key, { title, asin, date, order: id });
              added++;
            }
          }
          return { added, links, orders, title: (doc.title || '').slice(0, 50) };
        }
        // **Rendered, not fetched.** Amazon's phone pages build the order list
        // in JavaScript, so a fetched page is an empty shell. A hidden,
        // same-origin frame runs that JavaScript; then the finished page is read.
        function render(url) {
          return new Promise(resolve => {
            const f = document.createElement('iframe');
            f.style.cssText = 'position:fixed;left:-10000px;top:0;width:1024px;height:6000px;border:0';
            let done = false;
            const finish = async () => {
              if (done) return;
              done = true;
              // Done when the product links stop growing, not after a fixed
              // wait: most pages settle in well under a second.
              let doc = null, last = -1, steady = 0;
              for (let i = 0; i < 20 && steady < 2; i++) {
                await sleep(300);
                try { doc = f.contentDocument; } catch (e) { doc = null; }
                const n = doc ? doc.querySelectorAll('a[href*="/dp/"], a[href*="/gp/product/"], a[href*="/gp/aw/d/"]').length : 0;
                steady = (n === last && (n > 0 || i >= 6)) ? steady + 1 : 0;
                last = n;
              }
              resolve({ doc, frame: f });
            };
            f.onload = finish;
            setTimeout(finish, 20000);
            f.src = url;
            document.body.appendChild(f);
          });
        }
        async function scanYear(year) {
          let yearAdded = 0, note = '';
          for (let start = 0; start < 1000 && loads < 160; start += 10) {
            const { doc, frame } = await render(`/your-orders/orders?timeFilter=year-${year}&startIndex=${start}`);
            loads++;
            const seen = read(doc, year);
            frame.remove();
            yearAdded += seen.added;
            note = `${seen.orders} orders, ${seen.links} links "${seen.title}"`;
            if (seen.added === 0) break;
          }
          pages[year] = `${yearAdded} items, ${note}`;
        }
        // Four years at a time.
        for (let year = thisYear; year >= thisYear - 15 && loads < 160; year -= 4) {
          await Promise.all([0, 1, 2, 3].map(k => year - k).filter(y => y >= thisYear - 15).map(scanYear));
          if (year <= thisYear - 4 && byKey.size === 0) break;
        }
        // The diagnosis that found the phone page's "past purchase" tiles
        // (fetched data sources, structure around the order text) lived here;
        // it is in git history if the page changes again.
        const here = read(document, thisYear);
        pages.visible = `${here.added} items, ${here.orders} orders "${here.title}"`;
        return JSON.stringify({ kind: 'amazon', orders: [...byKey.values()], pages });
        """
    )

    static func amazonRows(_ body: [String: Any], collectedAt: Date) throws -> [DistilledRecord] {
        let pharmacy = try! NSRegularExpression(pattern: #"pharmacy|prescription|\brx\b"#, options: .caseInsensitive)
        let parse = DateFormatter()
        parse.locale = Locale(identifier: "en_US_POSIX")
        parse.dateFormat = "MMMM d, yyyy"
        let month = DateFormatter()
        month.locale = Locale(identifier: "en_US_POSIX")
        month.dateFormat = "MMM yyyy"
        let iso = ISO8601DateFormatter()
        var records: [DistilledRecord] = []
        for order in body["orders"] as? [[String: Any]] ?? [] {
            guard let title = order["title"] as? String, !title.isEmpty,
                  pharmacy.firstMatch(in: title, range: NSRange(title.startIndex..., in: title)) == nil else { continue }
            let asin = order["asin"] as? String ?? ""
            let orderID = order["order"] as? String ?? ""
            let raw = (order["date"] as? String ?? "").replacingOccurrences(of: ".", with: "")
            let date = parse.date(from: raw) ?? {
                let short = DateFormatter()
                short.locale = Locale(identifier: "en_US_POSIX")
                short.dateFormat = "MMM d, yyyy"
                return short.date(from: raw)
            }()
            var extra = asin.isEmpty ? "" : "asin=\(asin)"
            if !orderID.isEmpty { extra += (extra.isEmpty ? "" : ";") + "order=\(orderID)" }
            if let date { extra += (extra.isEmpty ? "" : ";") + "ordered=\(iso.string(from: date))" }
            records.append(DistilledRecord(
                source: "amazon", dataType: "purchased_product",
                itemID: orderID.isEmpty
                    ? (asin.isEmpty ? "\(title)|\(order["date"] ?? "")" : "\(asin)|\(order["date"] ?? "")")
                    : "\(orderID)|\(asin.isEmpty ? title : asin)",
                name: title, creator: "",
                detail: date.map { "Ordered \(month.string(from: $0))" } ?? "Ordered",
                extra: extra, collectedAt: collectedAt))
        }
        // An empty read still keeps its scan row (internal testing): what each
        // page showed is the only way to see why nothing was found.
        // What each year's page showed — counts and page titles only, never a
        // product — so a short history can be diagnosed from the server.
        if let pages = body["pages"] as? [String: Any] {
            records.append(DistilledRecord(
                source: "amazon", dataType: "order_scan", itemID: "scan", name: "Order history scan",
                creator: "", detail: "\(records.count) products",
                extra: ExtraFields.make(pages), collectedAt: collectedAt))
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

    /// Petco (owner, 2026-11-28), the same way as PetSmart. Its pages answer
    /// 403 to anything but a real browser, so the candidate paths are the
    /// likely ones and the failure message names what each returned. Redirects
    /// only from the home page — an unrecognised sign-in step is left alone.
    private static let petco = WebHistoryImporter.Config(
        title: "Petco",
        startURL: URL(string: "https://www.petco.com/shop/en/petcostore/my-account")!,
        isLoginPage: { url in
            url.path.lowercased().range(of: #"login|sign-?in|logon|auth"#, options: .regularExpression) != nil
                || url.host?.hasPrefix("login.") == true || url.host?.hasPrefix("auth.") == true
                || url.host?.hasPrefix("account.") == true
        },
        isReady: { url in
            url.host?.contains("petco.com") == true
                && url.path.lowercased().range(of: #"login|sign-?in|logon"#, options: .regularExpression) == nil
                && url.path.lowercased().contains("account")
        },
        redirect: { url in
            guard url.host?.contains("petco.com") == true,
                  url.path == "/" || url.path == "/shop/en/petcostore" || url.path == "/shop/en/petcostore/" else { return nil }
            return URL(string: "https://www.petco.com/shop/en/petcostore/my-account")
        },
        script: retailScript(
            orders: ["/shop/en/petcostore/order-history", "/shop/en/petcostore/my-account/order-history",
                     "/shop/en/petcostore/my-account/orders", "/shop/en/petcostore/repeat-delivery"],
            pets: ["/shop/en/petcostore/my-pets", "/shop/en/petcostore/my-account/my-pets",
                   "/shop/en/petcostore/my-account/pets", "/shop/en/petcostore/pet-profiles"],
            productLink: #"\/product\/[a-z0-9-]+"#)
    )

    // MARK: Video services (owner, 2026-11-28)
    //
    // Disney+, Hulu, Prime Video and HBO Max: no public API or OAuth for watch
    // history, so the Netflix flow, built with every lesson the earlier sources
    // taught — sign-in detected broadly and never redirected away, the address
    // watched (single-page sites), the sheet closed once signed in, each page
    // rendered in a hidden frame with "more" pressed in any language, titles
    // read layout-free with any-locale dates, and a scan row saved even when
    // nothing is read. The desktop identity is for the three whose phone sites
    // send a browser to the app instead of the account; Prime Video stays on
    // Amazon's phone pages, which Amazon's own source already reads.
    // **Disney+ and HBO Max show no full history to their own users** — what is
    // reachable is Continue Watching and the watchlist, and that is what these
    // read. **Apple TV is not built**: its history has no API, and the only
    // route is an Apple ID password in a web view, which Apple forbids apps to
    // ask for.

    private static let desktopSafari = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15"

    private static func videoScript(paths: [String], titleLink: String) -> String {
        "const PATHS = \(jsArray(paths));\nconst TITLE = new RegExp(\(jsString(titleLink)));\n" + videoBody
    }

    private static let disneyPlus: WebHistoryImporter.Config = {
        var c = WebHistoryImporter.Config(
            title: "Disney+",
            startURL: URL(string: "https://www.disneyplus.com/home")!,
            isLoginPage: { url in
                url.path.lowercased().range(of: #"login|sign-?in|identity|enter-email|password"#, options: .regularExpression) != nil
                    || url.host?.hasPrefix("auth.") == true || url.host?.hasPrefix("login.") == true
            },
            isReady: { url in
                url.host?.contains("disneyplus.com") == true
                    && (url.path.hasPrefix("/home") || url.path.hasPrefix("/watchlist") || url.path.hasPrefix("/browse"))
            },
            redirect: { url in
                guard url.host?.contains("disneyplus.com") == true, url.path == "/" else { return nil }
                return URL(string: "https://www.disneyplus.com/home")
            },
            script: videoScript(paths: ["/home", "/watchlist"],
                                titleLink: #"\/(browse\/entity-|series\/|movies\/|video\/)[\w-]+"#))
        c.userAgent = desktopSafari
        c.capturesResponses = true
        return c
    }()

    private static let hulu: WebHistoryImporter.Config = {
        var c = WebHistoryImporter.Config(
            title: "Hulu",
            startURL: URL(string: "https://www.hulu.com/hub/home")!,
            isLoginPage: { url in
                url.host?.hasPrefix("auth.") == true
                    || url.path.lowercased().range(of: #"login|sign-?in|welcome"#, options: .regularExpression) != nil
            },
            isReady: { url in url.host == "www.hulu.com" && url.path.hasPrefix("/hub/") },
            redirect: { url in
                guard url.host?.contains("hulu.com") == true, url.path == "/" || url.path == "/profiles" else { return nil }
                return URL(string: "https://www.hulu.com/hub/home")
            },
            script: videoScript(paths: ["/hub/home", "/hub/keep-watching", "/hub/watch-history", "/my-stuff"],
                                titleLink: #"\/(series|movie|watch)\/[\w-]+"#))
        c.userAgent = desktopSafari
        c.capturesResponses = true
        return c
    }()

    private static let primeVideo: WebHistoryImporter.Config = {
        var c = primeVideoPage
        c.capturesResponses = true
        return c
    }()

    private static let primeVideoPage = WebHistoryImporter.Config(
        title: "Prime Video",
        startURL: URL(string: "https://www.amazon.com/gp/video/settings/watch-history")!,
        isLoginPage: { url in
            url.host?.contains("amazon.com") == true
                && (url.path.hasPrefix("/ap/") || url.path.hasPrefix("/ax/") || url.path.contains("signin"))
        },
        isReady: { url in url.host?.contains("amazon.com") == true && url.path.hasPrefix("/gp/video") },
        redirect: { url in
            guard url.host?.contains("amazon.com") == true, url.path == "/" else { return nil }
            return URL(string: "https://www.amazon.com/gp/video/settings/watch-history")
        },
        script: videoScript(paths: ["/gp/video/settings/watch-history", "/gp/video/mystuff/watchlist"],
                            titleLink: #"\/(gp\/video\/detail|dp)\/[A-Z0-9]{10}"#))

    private static let hboMax: WebHistoryImporter.Config = {
        var c = WebHistoryImporter.Config(
            title: "HBO Max",
            startURL: URL(string: "https://play.hbomax.com/")!,
            isLoginPage: { url in
                url.host?.hasPrefix("auth.") == true
                    || url.path.lowercased().range(of: #"login|sign-?in|signin"#, options: .regularExpression) != nil
            },
            isReady: { url in
                url.host == "play.hbomax.com"
                    && url.path.lowercased().range(of: #"login|sign-?in|profile"#, options: .regularExpression) == nil
            },
            redirect: { url in
                guard url.host?.contains("hbomax.com") == true, url.host != "play.hbomax.com", url.path == "/" else { return nil }
                return URL(string: "https://play.hbomax.com/")
            },
            script: videoScript(paths: ["/", "/my-stuff"],
                                titleLink: #"\/(show|movie|video\/watch|series|feature)\/[\w-]+"#))
        c.userAgent = desktopSafari
        c.capturesResponses = true
        return c
    }()

    static func videoRows(source: String, displayName: String, _ body: [String: Any], collectedAt: Date) throws -> [DistilledRecord] {
        let formats = ["yyyy-MM-dd", "MMMM d, yyyy", "MMM d, yyyy", "d MMMM yyyy", "M/d/yy", "M/d/yyyy", "d/M/yyyy", "dd.MM.yy"]
        func date(_ s: String) -> Date? {
            let raw = s.replacingOccurrences(of: ".", with: s.contains("-") ? "." : "")
            for format in formats {
                let f = DateFormatter()
                f.locale = Locale(identifier: "en_US_POSIX")
                f.dateFormat = format
                if let d = f.date(from: raw) ?? f.date(from: s) { return d }
            }
            return nil
        }
        let viewings = (body["items"] as? [[String: Any]] ?? []).compactMap { item -> (id: String, title: String, show: String, date: Date?, extra: String)? in
            guard let title = item["title"] as? String, !title.isEmpty else { return nil }
            let href = item["href"] as? String ?? ""
            let raw = item["date"] as? String ?? ""
            let from = item["from"] as? String ?? ""
            let parts = title.components(separatedBy: ": ")
            var extra: [String: Any] = ["url": href, "date_raw": raw, "page": from]
            if let progress = item["progress"] as? Double { extra["progress"] = Int(progress.rounded()) }
            if let watched = item["watched"] as? Bool { extra["watched"] = watched }
            return ("\(href.isEmpty ? title : href)|\(raw)", title, parts.count >= 2 ? parts[0] : "", date(raw),
                    ExtraFields.make(extra))
        }
        var records = viewings.isEmpty ? [] : try rows(source: source, viewings: viewings, collectedAt: collectedAt)
        if let pages = body["pages"] as? [String: Any] {
            records.append(DistilledRecord(
                source: source, dataType: "history_scan", itemID: "scan", name: "\(displayName) history scan",
                creator: "", detail: "\(viewings.count) titles", extra: ExtraFields.make(pages), collectedAt: collectedAt))
        }
        return records
    }

    private static let videoBody = #"""
    const sleep = (ms) => new Promise(r => setTimeout(r, ms));
    await sleep(1200);
    const MORE = /^\s*(show more|load more|see more|view more|more|더\s?보기|顯示更多|显示更多|もっと見る|ver más|mostrar más|afficher plus|mehr anzeigen|mostra altro)\s*$/i;
    const YEARFIRST = /(\d{4})\s*[.\/年-]\s*(\d{1,2})\s*[.\/月-]\s*(\d{1,2})/;
    const WORDS = /([A-Z][a-z]+\.? \d{1,2}, \d{4}|\d{1,2} [A-Z][a-z]+ \d{4})/;
    const SLASH = /(\d{1,2}[\/.]\d{1,2}[\/.]\d{2,4})/;
    const items = new Map();
    const pages = {};
    function dateIn(t) {
      const y = t.match(YEARFIRST);
      if (y) return `${y[1]}-${y[2].padStart(2, '0')}-${y[3].padStart(2, '0')}`;
      const w = t.match(WORDS); if (w) return w[1];
      const s = t.match(SLASH); return s ? s[1] : '';
    }
    // Rendered in a hidden frame, "more" pressed until the list stops growing.
    function render(path) {
      return new Promise(resolve => {
        const f = document.createElement('iframe');
        f.style.cssText = 'position:fixed;left:-10000px;top:0;width:1280px;height:6000px;border:0';
        let done = false;
        const finish = async () => {
          if (done) return;
          done = true;
          let doc = null, last = -1, steady = 0;
          for (let i = 0; i < 30 && steady < 3; i++) {
            await sleep(400);
            try { doc = f.contentDocument; } catch (e) { doc = null; }
            const n = doc ? doc.querySelectorAll('a[href]').length : 0;
            steady = (n === last && (n > 0 || i >= 8)) ? steady + 1 : 0;
            last = n;
          }
          // Rows load as they come into view: scroll to the bottom first.
          try {
            const win = f.contentWindow;
            for (let i = 0; win && i < 12; i++) {
              const h = doc ? doc.body.scrollHeight : 0;
              win.scrollTo(0, h);
              await sleep(500);
              if (doc && doc.body.scrollHeight === h && i > 2) break;
            }
          } catch (e) {}
          for (let i = 0; doc && i < 40; i++) {
            const more = [...doc.querySelectorAll('button, a')].find(b => MORE.test(b.textContent || '') || /show-?more|load-?more/i.test(b.getAttribute('data-uia') || b.getAttribute('data-testid') || ''));
            if (!more) break;
            const before = doc.querySelectorAll('a[href]').length;
            more.click();
            for (let w = 0; w < 10; w++) { await sleep(400); if (doc.querySelectorAll('a[href]').length > before) break; }
          }
          resolve({ doc, frame: f });
        };
        f.onload = finish;
        setTimeout(finish, 25000);
        f.src = path;
        document.body.appendChild(f);
      });
    }
    // Layout-free: every link to a title page, dated by the nearest date before it.
    function read(doc, from) {
      let added = 0, links = 0, date = '';
      if (!doc || !doc.body) return { added, links, title: 'no document' };
      const walker = doc.createTreeWalker(doc.body, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
      let node;
      while ((node = walker.nextNode())) {
        if (node.nodeType === 3) { const d = dateIn(node.textContent || ''); if (d) date = d; continue; }
        if (node.tagName !== 'A') continue;
        const href = (node.getAttribute('href') || '').split('?')[0];
        if (!TITLE.test(href) || node.closest('header, footer, nav')) continue;
        links++;
        const img = node.querySelector('img');
        const title = (node.getAttribute('aria-label') || node.getAttribute('title') || node.textContent || (img && img.getAttribute('alt')) || '').replace(/\s+/g, ' ').trim();
        if (title.length < 2 || title.length > 200) continue;
        const key = href + '|' + date;
        if (items.has(key)) continue;
        items.set(key, { title, href, date, from });
        added++;
      }
      return { added, links, title: (doc.title || '').slice(0, 40) };
    }
    // **The app's own data**, captured as it loaded (`responseCaptureScript`): every
    // object that names a title and identifies it, with its progress and last
    // watched time where the service states them. 90% or more is watched —
    // Trakt's reading of the same Disney+ data.
    const TITLE_KEYS = ['title', 'name', 'displayName', 'seriesTitle', 'programTitle', 'showTitle', 'episodeTitle'];
    const ID_KEYS = ['contentId', 'programId', 'seriesId', 'encodedSeriesId', 'familyId', 'id', 'urn', 'eab', 'asin', 'titleId'];
    const PROGRESS_KEYS = ['progress', 'percentWatched', 'percentComplete', 'playhead', 'playheadSeconds', 'bookmark', 'position', 'completionPercentage'];
    const TIME_KEYS = ['lastWatched', 'lastWatchedDate', 'dateLastWatched', 'watchedAt', 'lastViewed', 'lastPlayed', 'lastModified', 'updatedAt', 'timestamp'];
    const fromData = new Map();
    let responses = 0;
    function digContent(x, d) {
      if (!x || d > 7 || typeof x !== 'object') return '';
      for (const kk of Object.keys(x)) {
        const y = x[kk];
        if (kk === 'content' && typeof y === 'string' && y.length > 1) return y;
        const found = digContent(y, d + 1);
        if (found) return found;
      }
      return '';
    }
    function textTitle(o) {
      // Disney+ nests the name: text → title → full → series|program → default → content.
      if (o.text && typeof o.text === 'object') {
        const t = digContent(o.text.title || o.text, 0);
        if (t) return t;
      }
      for (const k of TITLE_KEYS) {
        const v = o[k];
        if (typeof v === 'string' && v.length > 1 && v.length < 200 && !/^https?:/.test(v)) return v;
        if (v && typeof v === 'object') {
          let found = '';
          (function dig(x, d) { if (found || !x || d > 6 || typeof x !== 'object') return; for (const kk of Object.keys(x)) { const y = x[kk]; if (kk === 'content' && typeof y === 'string') { found = y; return; } dig(y, d + 1); } })(v, 0);
          if (found) return found;
        }
      }
      return '';
    }
    function scan(node, depth, seenSet) {
      if (!node || typeof node !== 'object' || depth > 18 || seenSet.has(node)) return;
      seenSet.add(node);
      if (!Array.isArray(node)) {
        const title = textTitle(node);
        const id = ID_KEYS.map(k => node[k]).find(v => typeof v === 'string' || typeof v === 'number');
        if (title && id !== undefined) {
          let progress = null, when = '';
          for (const k of PROGRESS_KEYS) if (typeof node[k] === 'number') { progress = node[k]; break; }
          for (const k of TIME_KEYS) if (node[k]) { when = String(node[k]); break; }
          const key = String(id);
          const prev = fromData.get(key);
          if (!prev || (progress !== null && prev.progress === null)) fromData.set(key, { title, id: key, progress, when });
        }
      }
      for (const k of Object.keys(node)) { try { scan(node[k], depth + 1, seenSet); } catch (e) {} }
    }
    function harvest(win) {
      let list = [];
      try { list = win.__writtenCaptures || []; } catch (e) {}
      for (const c of list) {
        try { scan(JSON.parse(c.text), 0, new Set()); responses++; } catch (e) {}
      }
    }

    const here = read(document, location.pathname);
    pages['(page)'] = `${here.added} titles, ${here.links} links "${here.title}"`;
    harvest(window);
    for (const path of PATHS) {
      const { doc, frame } = await render(path);
      const seen = read(doc, path);
      let win = null;
      try { win = frame.contentWindow; } catch (e) {}
      const before = fromData.size;
      if (win) harvest(win);
      pages[path] = `${seen.added} titles, ${seen.links} links, ${fromData.size - before} from data "${seen.title}"`;
      frame.remove();
    }
    pages.data = `${responses} responses, ${fromData.size} titles`;
    for (const t of fromData.values()) {
      const pct = t.progress === null ? null : (t.progress > 1 ? t.progress : t.progress * 100);
      const key = 'data:' + t.id;
      if (!items.has(key)) items.set(key, { title: t.title, href: 'id:' + t.id, date: dateIn(t.when) || t.when.slice(0, 10), from: 'data', progress: pct, watched: pct !== null && pct >= 90 });
    }
    return JSON.stringify({ kind: 'history', items: [...items.values()], pages });
    """#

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
    await sleep(1200);
    const PRIVATE = /address|street|city|zip|postal|card|payment|billing|phone|email|cvv|expir|account.?number/i;
    const PHARMACY = /pharmacy|prescription|\brx\b|veterinar/i;
    const NOT_A_PRODUCT = /^(gift ?cards?|shop all|see all|view all|buy again|reorder|track package|write a review|details?)$/i;
    const ORDER = /order(?:s|-?details|history)?[\/=](?:details\/)?([0-9A-Za-z-]{6,})|orderI[dD]=([\w-]{6,})|orderNo=([\w-]{6,})/;
    const DATE = /([A-Z][a-z]+\.? \d{1,2}, \d{4}|\d{1,2}\/\d{1,2}\/\d{2,4})/;
    const pages = {};
    const products = new Map();
    const petsFound = new Map();

    // **Rendered, not fetched**, as Amazon taught: these stores build their
    // account pages in JavaScript, so a fetched page is an empty shell. A
    // hidden same-origin frame runs it; "Load more" is pressed until the list
    // stops growing; then the finished page is read.
    function render(path) {
      return new Promise(resolve => {
        const f = document.createElement('iframe');
        f.style.cssText = 'position:fixed;left:-10000px;top:0;width:1024px;height:6000px;border:0';
        let done = false;
        const finish = async () => {
          if (done) return;
          done = true;
          let doc = null, last = -1, steady = 0;
          for (let i = 0; i < 30 && steady < 3; i++) {
            await sleep(400);
            try { doc = f.contentDocument; } catch (e) { doc = null; }
            const n = doc ? doc.querySelectorAll('a[href], img[alt]').length : 0;
            steady = (n === last && (n > 0 || i >= 8)) ? steady + 1 : 0;
            last = n;
          }
          for (let i = 0; doc && i < 25; i++) {
            const more = [...doc.querySelectorAll('button, a')].find(b => /^\s*(load|show|view|see) more( orders)?\s*$/i.test(b.textContent || ''));
            if (!more) break;
            const before = doc.querySelectorAll('a[href], img[alt]').length;
            more.click();
            for (let w = 0; w < 10; w++) { await sleep(400); if (doc.querySelectorAll('a[href], img[alt]').length > before) break; }
          }
          resolve({ doc, frame: f });
        };
        f.onload = finish;
        setTimeout(finish, 25000);
        f.src = path;
        document.body.appendChild(f);
      });
    }
    function chrome(el) { return !!el.closest('header, footer, nav, [role="navigation"], [role="banner"], [role="contentinfo"]'); }
    function orderId(a) { const m = (a.getAttribute('href') || '').match(ORDER); return m ? (m[1] || m[2] || m[3]) : ''; }
    function addProduct(name, url, order, date) {
      name = (name || '').replace(/\s+/g, ' ').trim();
      if (name.length < 4 || NOT_A_PRODUCT.test(name) || PHARMACY.test(name) || (url && PHARMACY.test(url))) return 0;
      const key = (order || url || '') + '|' + name.toLowerCase();
      if (products.has(key)) return 0;
      products.set(key, { name, url: (url || '').split('?')[0], order: order || '', date: date || '' });
      return 1;
    }
    function readOrders(doc) {
      let added = 0, cards = 0, links = 0;
      if (!doc || !doc.body) return { added, cards, links, title: 'no document' };
      const byOrder = new Map();
      for (const a of doc.querySelectorAll('a[href]')) {
        const id = orderId(a);
        if (!id || chrome(a)) continue;
        let card = a;
        while (card.parentElement && card.parentElement !== doc.body) {
          const others = [...card.parentElement.querySelectorAll('a[href]')].some(x => { const o = orderId(x); return o && o !== id; });
          if (others) break;
          card = card.parentElement;
        }
        byOrder.set(id, card);
      }
      for (const [id, card] of byOrder) {
        cards++;
        const date = ((card.textContent || '').match(DATE) || [])[1] || '';
        for (const el of card.querySelectorAll('a[href], img[alt]')) {
          if (el.tagName === 'IMG') { added += addProduct(el.getAttribute('alt'), '', id, date); continue; }
          if (!LINK.test(el.getAttribute('href') || '')) continue;
          links++;
          const img = el.querySelector('img');
          added += addProduct(el.getAttribute('title') || el.textContent || (img && img.getAttribute('alt')), el.getAttribute('href'), id, date);
        }
      }
      // No order cards: product links in the page body, menus and footers out.
      if (!cards) for (const a of doc.querySelectorAll('a[href]')) {
        if (chrome(a) || !LINK.test(a.getAttribute('href') || '')) continue;
        links++;
        const img = a.querySelector('img');
        added += addProduct(a.getAttribute('title') || a.textContent || (img && img.getAttribute('alt')), a.getAttribute('href'), '', '');
      }
      return { added, cards, links, title: (doc.title || '').slice(0, 40) };
    }
    function walk(node, visit, depth = 0, seen = new Set()) {
      if (!node || depth > 14 || typeof node !== 'object' || seen.has(node)) return;
      seen.add(node);
      visit(node);
      for (const k of Object.keys(node)) { try { walk(node[k], visit, depth + 1, seen); } catch (e) {} }
    }
    function clean(o) {
      const out = {};
      for (const [k, v] of Object.entries(o)) {
        if (PRIVATE.test(k) || v === null || typeof v === 'object') continue;
        out[k] = v;
      }
      return out;
    }
    function readPets(doc, win) {
      let found = 0;
      const blobs = [];
      if (doc) for (const s of doc.querySelectorAll('script[type="application/json"], script#__NEXT_DATA__, script[type="application/ld+json"]')) {
        try { blobs.push(JSON.parse(s.textContent)); } catch (e) {}
      }
      if (win) for (const k of ['__NEXT_DATA__', '__PRELOADED_STATE__', '__INITIAL_STATE__', '__APOLLO_STATE__', '__NUXT__']) {
        try { if (win[k]) blobs.push(win[k]); } catch (e) {}
      }
      for (const blob of blobs) walk(blob, o => {
        const kind = o.species || o.petType || o.breed || o.animalType || (o.type === 'Dog' || o.type === 'Cat' ? o.type : null);
        const name = o.petName || (kind ? o.name : null);
        if (typeof name === 'string' && kind && name.length < 40) {
          const c = clean(o);
          const key = name + '|' + (c.species || c.petType || c.animalType || c.type || '');
          if (!petsFound.has(key)) { petsFound.set(key, c); found++; }
        }
      });
      return found;
    }

    const current = readOrders(document);
    pages['(page)'] = `${current.added} items, ${current.cards} orders, ${current.links} links`;
    for (const path of ORDERS) {
      const { doc, frame } = await render(path);
      const seen = readOrders(doc);
      pages[path] = `${seen.added} items, ${seen.cards} orders, ${seen.links} links "${seen.title}"`;
      frame.remove();
    }
    readPets(document, window);
    for (const path of PETS) {
      const { doc, frame } = await render(path);
      let win = null;
      try { win = frame.contentWindow; } catch (e) {}
      const n = readPets(doc, win);
      pages[path] = `${n} pets "${doc ? (doc.title || '').slice(0, 40) : 'no document'}"`;
      frame.remove();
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
        const tried = [];
        // **Ratings and My List**, beside the history: a thumbs up or down is
        // the strongest taste signal Netflix holds, and My List is intent.
        // Ratings from the page's own API; My List read off its rendered page.
        async function extras(buildId) {
          const ratings = [], mylist = [];
          for (const id of [buildId, 'mre'].filter(Boolean)) {
            for (let pg = 0; pg < 50; pg++) {
              const r = await fetch(`/api/shakti/${id}/ratinghistory?pg=${pg}&pgsize=100`, { credentials: 'include' });
              if (!r.ok) { tried.push(`ratings ${id}: http ${r.status}`); break; }
              let j; try { j = await r.json(); } catch (e) { break; }
              const got = j.ratingItems || j.items || [];
              ratings.push(...got.map(x => ({ title: x.title || '', id: String(x.movieID || x.id || ''), rating: x.yourRating ?? x.rating ?? '', type: x.ratingType || '', date: x.date || x.timestamp || '' })));
              if (got.length < 100) break;
            }
            if (ratings.length) break;
          }
          try {
            await new Promise(resolve => {
              const f = document.createElement('iframe');
              f.style.cssText = 'position:fixed;left:-10000px;top:0;width:1280px;height:6000px;border:0';
              f.onload = async () => {
                await sleep(2500);
                try {
                  for (let i = 0; i < 8; i++) { f.contentWindow.scrollTo(0, f.contentDocument.body.scrollHeight); await sleep(400); }
                  const seen = new Set();
                  for (const a of f.contentDocument.querySelectorAll('a[href*="/title/"], a[href*="/watch/"]')) {
                    const m = (a.getAttribute('href') || '').match(/\\/(?:title|watch)\\/(\\d+)/);
                    const title = (a.getAttribute('aria-label') || a.textContent || '').replace(/\\s+/g, ' ').trim();
                    if (m && title && !seen.has(m[1])) { seen.add(m[1]); mylist.push({ title, id: m[1] }); }
                  }
                } catch (e) {}
                f.remove();
                resolve();
              };
              setTimeout(() => { f.remove(); resolve(); }, 20000);
              f.src = '/browse/my-list';
              document.body.appendChild(f);
            });
          } catch (e) {}
          tried.push(`ratings ${ratings.length}, my list ${mylist.length}`);
          return { ratings, mylist };
        }
        // 1. The viewing-activity page's own API, every page of it — under the
        //    page's build id when it carries one, and under Netflix's newer
        //    fixed path, `mre`.
        const build = window.netflix?.reactContext?.models?.serverDefs?.data?.BUILD_IDENTIFIER;
        for (const id of [build, 'mre'].filter(Boolean)) {
          let all = [];
          for (let pg = 0; pg < 300; pg++) {
            const r = await fetch(`/api/shakti/${id}/viewingactivity?pg=${pg}&pgSize=100`, { credentials: 'include' });
            if (!r.ok) { tried.push(`api ${id === build ? 'build' : id}: http ${r.status}`); break; }
            let j;
            try { j = await r.json(); } catch (e) { tried.push(`api ${id}: not json`); break; }
            const items = j.viewedItems || [];
            all = all.concat(items);
            if (items.length < 100) break;
          }
          if (all.length) return JSON.stringify({ kind: 'json', items: all, ...(await extras(build)), tried });
          if (!tried.some(t => t.startsWith(`api ${id === build ? 'build' : id}`))) tried.push(`api ${id}: empty`);
        }
        if (!build) tried.push('no build id');
        // 2. Netflix's own "Download all".
        const link = [...document.querySelectorAll('a')].find(a => /csv/i.test(a.href));
        for (const href of [link && link.href, '/viewingactivitycsv'].filter(Boolean)) {
          const r = await fetch(href, { credentials: 'include' });
          if (r.ok) {
            const text = await r.text();
            if (/^\\uFEFF?\\s*"?Title/i.test(text)) return JSON.stringify({ kind: 'csv', text, ...(await extras(build)), tried });
            tried.push('csv: not a csv');
          } else tried.push(`csv: http ${r.status}`);
        }
        // 2b. What the page's own app already fetched (`responseCaptureScript`):
        //     its viewing-activity calls carry `viewedItems`, whatever their URL.
        try {
          const captured = [];
          for (const c of (window.__writtenCaptures || [])) {
            try { const j = JSON.parse(c.text); if (Array.isArray(j.viewedItems)) captured.push(...j.viewedItems); } catch (e) {}
          }
          tried.push(`captured ${captured.length}`);
          if (captured.length) return JSON.stringify({ kind: 'json', items: captured, ...(await extras(build)), tried });
        } catch (e) {}
        // 3. The page itself, layout-free: "Show more" until it stops growing,
        //    then every link to a title, dated by the nearest date before it.
        for (let i = 0; i < 80; i++) {
          // Any language: a Korean profile's button says 더 보기, and an
          // English-only match read six rows of a long history.
          const more = [...document.querySelectorAll('button, a')].find(b =>
            /^\\s*(show more|더\\s?보기|顯示更多|显示更多|もっと見る|ver más|mostrar más|afficher plus|mehr anzeigen|mostra altro)\\s*$/i.test(b.textContent || '')
            || /show-?more|load-?more/i.test(b.getAttribute('data-uia') || ''));
          if (!more) break;
          more.click();
          await sleep(700);
        }
        // Year-first (Korean "2026. 11. 28.", Japanese and Chinese "2026/11/28")
        // is normalised to yyyy-mm-dd; day- and month-first are kept as shown.
        const YEARFIRST = /(\\d{4})\\s*[.\\/年-]\\s*(\\d{1,2})\\s*[.\\/月-]\\s*(\\d{1,2})/;
        const DATE = /(\\d{1,2}[\\/.]\\d{1,2}[\\/.]\\d{2,4})/;
        const out = [];
        let date = '';
        const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT);
        let node;
        while ((node = walker.nextNode())) {
          if (node.nodeType === 3) {
            const t = node.textContent || '';
            const y = t.match(YEARFIRST);
            if (y) date = `${y[1]}-${y[2].padStart(2, '0')}-${y[3].padStart(2, '0')}`;
            else { const m = t.match(DATE); if (m) date = m[1]; }
            continue;
          }
          if (node.tagName !== 'A') continue;
          const m = (node.getAttribute('href') || '').match(/\\/title\\/(\\d+)/);
          const title = (node.textContent || '').replace(/\\s+/g, ' ').trim();
          if (m && title) out.push({ title, date });
        }
        if (out.length) {
          const text = 'Title,Date\\n' + out.map(o => `"${o.title.replace(/"/g, '""')}","${o.date}"`).join('\\n');
          tried.push(`page: ${out.length} titles`);
          return JSON.stringify({ kind: 'csv', text, ...(await extras(build)), tried });
        }
        tried.push(`page: 0 titles at ${location.pathname}`);
        return JSON.stringify({ kind: 'error', step: tried.join('; ') });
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
        // The watchlist and Crunchylists: what somebody means to watch, a
        // different signal from what they watched. Same token, same API.
        const tried = [];
        let watchlist = [], lists = [];
        try {
          const w = await fetch(`/content/v2/discover/${account}/watchlist?order=desc&n=500&locale=en-US`, { headers: auth });
          if (w.ok) watchlist = ((await w.json()).data || []).map(x => ({ title: x.panel?.title || x.title || '', id: x.panel?.id || x.id || '', series: x.panel?.episode_metadata?.series_title || '' }));
          tried.push('watchlist ' + w.status);
          const l = await fetch(`/content/v2/${account}/custom-lists?locale=en-US`, { headers: auth });
          tried.push('lists ' + l.status);
          if (l.ok) for (const list of ((await l.json()).data || []).slice(0, 10)) {
            const r = await fetch(`/content/v2/${account}/custom-lists/${list.list_id}?locale=en-US`, { headers: auth });
            if (!r.ok) continue;
            for (const x of ((await r.json()).data || [])) lists.push({ title: x.panel?.title || x.title || '', id: x.panel?.id || x.id || '', list: list.title || '' });
          }
        } catch (e) { tried.push('lists error'); }
        return JSON.stringify({ kind: 'json', items, watchlist, lists, tried });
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
            return try (service == "netflix"
                ? Self.netflixRows(items, collectedAt: collectedAt)
                : Self.crunchyrollRows(items, collectedAt: collectedAt)) + extraRows(body, collectedAt: collectedAt)
        case "csv":
            var rows = try Self.netflixCSVRows(body["text"] as? String ?? "", collectedAt: collectedAt)
                + extraRows(body, collectedAt: collectedAt)
            // Which faster route failed and why, kept when the page route had
            // to answer — the only way to see it from the server.
            if let tried = body["tried"] as? [String], !tried.isEmpty {
                rows.append(DistilledRecord(
                    source: service, dataType: "history_scan", itemID: "scan", name: "\(displayName) history scan",
                    creator: "", detail: "\(rows.count) rows", extra: ExtraFields.make(["tried": tried.joined(separator: " / ")]),
                    collectedAt: collectedAt))
            }
            return rows
        case "playstation":
            return try Self.playstationRows(body, collectedAt: collectedAt)
        case "amazon":
            return try Self.amazonRows(body, collectedAt: collectedAt)
        case "history":
            return try Self.videoRows(source: service, displayName: displayName, body, collectedAt: collectedAt)
        case "retail":
            return try Self.retailRows(source: service, displayName: displayName, body, collectedAt: collectedAt)
        case "error":
            throw WebHistoryImporter.ImportError.failed(
                "\(displayName) didn't let us read your history (step: \(body["step"] as? String ?? "?")). Please try again.")
        default:
            throw WebHistoryImporter.ImportError.failed("Couldn't find your \(displayName) viewing activity.")
        }
    }

    /// Ratings, watchlists and lists beside a history — intent and taste, kept
    /// as their own row types so nothing mistakes a list for a viewing. A
    /// `scan` row carries what each extra step returned.
    func extraRows(_ body: [String: Any], collectedAt: Date) -> [DistilledRecord] {
        var records: [DistilledRecord] = []
        func add(_ type: String, _ list: [[String: Any]], detail: (([String: Any]) -> String)) {
            var seen = Set<String>()
            for item in list {
                guard let title = item["title"] as? String, !title.isEmpty else { continue }
                let id = "\(item["id"] ?? title)|\(item["list"] ?? "")"
                guard seen.insert(id).inserted else { continue }
                records.append(DistilledRecord(
                    source: service, dataType: type, itemID: id, name: title,
                    creator: item["series"] as? String ?? item["list"] as? String ?? "",
                    detail: detail(item), extra: ExtraFields.make(item, skipping: ["title"]), collectedAt: collectedAt))
            }
        }
        add("rating", body["ratings"] as? [[String: Any]] ?? []) { item in
            switch "\(item["rating"] ?? "")" {
            case "1": return "Thumbs down"
            case "2": return "Thumbs up"
            case "3": return "Two thumbs up"
            default: return "Rated \(item["rating"] ?? "")"
            }
        }
        add("my_list", body["mylist"] as? [[String: Any]] ?? []) { _ in "On My List" }
        add("watchlist", body["watchlist"] as? [[String: Any]] ?? []) { _ in "On the watchlist" }
        add("custom_list", body["lists"] as? [[String: Any]] ?? []) { item in "In \(item["list"] ?? "a list")" }
        if let tried = body["tried"] as? [String], !tried.isEmpty, (body["kind"] as? String) == "json" {
            records.append(DistilledRecord(
                source: service, dataType: "history_scan", itemID: "scan", name: "\(displayName) history scan",
                creator: "", detail: "\(records.count) list rows", extra: ExtraFields.make(["tried": tried.joined(separator: " / ")]),
                collectedAt: collectedAt))
        }
        return records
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
        // A title watched twice in a day (or on two profiles) is two viewings
        // with one natural id; number the repeats so both are kept.
        var occurrences: [String: Int] = [:]
        for v in viewings {
            let n = (occurrences[v.id] ?? 0) + 1
            occurrences[v.id] = n
            records.append(DistilledRecord(
                source: source, dataType: "viewing", itemID: n == 1 ? v.id : "\(v.id)#\(n)", name: v.title, creator: v.show,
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
        let formats = ["M/d/yy", "d/M/yy", "M/d/yyyy", "d/M/yyyy", "yyyy-MM-dd", "dd.MM.yy", "yyyy. M. d.", "yyyy. M. d", "yyyy/M/d"]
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
        let notAProduct = try! NSRegularExpression(
            pattern: #"^(gift ?cards?|shop all|see all|view all|buy again|reorder|track package|write a review|details?)$"#,
            options: .caseInsensitive)
        let slash = DateFormatter()
        slash.locale = Locale(identifier: "en_US_POSIX")
        slash.dateFormat = "M/d/yyyy"
        let words = DateFormatter()
        words.locale = Locale(identifier: "en_US_POSIX")
        words.dateFormat = "MMMM d, yyyy"
        let short = DateFormatter()
        short.locale = Locale(identifier: "en_US_POSIX")
        short.dateFormat = "MMM d, yyyy"
        let month = DateFormatter()
        month.locale = Locale(identifier: "en_US_POSIX")
        month.dateFormat = "MMM yyyy"
        let iso = ISO8601DateFormatter()
        var products = 0
        for product in body["products"] as? [[String: Any]] ?? [] {
            let fields = safe(product)
            guard let name = fields["name"] as? String, !matches(pharmacy, name), !matches(notAProduct, name) else { continue }
            let url = fields["url"] as? String ?? ""
            let order = fields["order"] as? String ?? ""
            let raw = (fields["date"] as? String ?? "").replacingOccurrences(of: ".", with: "")
            let date = slash.date(from: raw) ?? words.date(from: raw) ?? short.date(from: raw)
            var extra: [String: Any] = [:]
            if !url.isEmpty { extra["url"] = url }
            if !order.isEmpty { extra["order"] = order }
            if let date { extra["ordered"] = iso.string(from: date) }
            records.append(DistilledRecord(
                source: source, dataType: "purchased_product",
                itemID: order.isEmpty ? (url.isEmpty ? name : url) : "\(order)|\(name)",
                name: name, creator: "",
                detail: date.map { "Ordered \(month.string(from: $0))" } ?? displayName,
                extra: ExtraFields.make(extra), collectedAt: collectedAt))
            products += 1
        }
        // What each page showed — counts and page titles, never a product —
        // saved even when nothing was read (internal testing), so a short read
        // can be diagnosed from the server, as Amazon's was.
        if let pages = body["pages"] as? [String: Any] {
            records.append(DistilledRecord(
                source: source, dataType: "order_scan", itemID: "scan", name: "\(displayName) account scan",
                creator: "", detail: "\(products) products",
                extra: ExtraFields.make(pages), collectedAt: collectedAt))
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
