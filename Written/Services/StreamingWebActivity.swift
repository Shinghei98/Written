import Foundation

enum StreamingWebActivity: String {
    case hulu
    case disneyPlus = "disney_plus"

    private var title: String { self == .hulu ? "Hulu" : "Disney+" }
    private var host: String { self == .hulu ? "www.hulu.com" : "www.disneyplus.com" }
    private var homePath: String { self == .hulu ? "/hub/home" : "/home" }
    private var homePaths: Set<String> { self == .hulu ? [homePath] : [homePath, "/browse"] }
    private var savedPath: String { self == .hulu ? "/my-stuff" : "/browse/watchlist" }
    private var archiveSource: ReplayArchiveSource { self == .hulu ? .hulu : .disneyPlus }

    func checkAvailability() async throws {
        guard self == .hulu else { return }
        let saved = URL(string: "https://\(host)\(savedPath)")!
        let destination = try? await TransientWebSession.firstRedirect(from: saved)
        try Task.checkCancellation()
        guard destination?.scheme == "https",
              let host = destination?.host, ["www.disneyplus.com", "disneyplus.com"].contains(host) else { return }
        throw WebHistoryImporter.ImportError.failed("Hulu sent your browser to Disney+ from this network. Written couldn’t reach Hulu’s My Stuff page to import your activity.")
    }

    private func isViewingPage(_ path: String) -> Bool {
        homePaths.contains(path) || (self == .hulu && path.range(of: #"^/hub/home/collection/[A-Za-z0-9_-]+$"#, options: .regularExpression) != nil)
    }

    func configuration(userAgent: String) -> WebHistoryImporter.Config {
        let home = URL(string: "https://\(host)\(homePath)")!
        let saved = URL(string: "https://\(host)\(savedPath)")!
        var login = URLComponents(string: self == .hulu ? "https://auth.hulu.com/web/login" : "https://www.disneyplus.com/login")!
        if self == .hulu { login.queryItems = [URLQueryItem(name: "next", value: saved.absoluteString)] }
        let loginURL = login.url!
        let homePaths = self.homePaths
        let serviceHost = host
        let isDisneyPlus = self == .disneyPlus
        let allowedHosts = self == .hulu ? [host, "auth.hulu.com"] : [host]
        var config = WebHistoryImporter.Config(
            title: title, startURL: isDisneyPlus ? saved : loginURL,
            isLoginPage: { url in
                url.host == "auth.hulu.com" || (url.host == serviceHost &&
                    (url.path == "/login" || url.path.hasPrefix("/identity/login")))
            },
            isReady: { url in
                url.host == serviceHost && (homePaths.contains(url.path) || url.path == saved.path)
            },
            redirect: { url in
                guard url.host == serviceHost else { return nil }
                if isDisneyPlus && url.path == "/get-app" {
                    throw WebHistoryImporter.ImportError.failed("Disney+ opened its app download page after sign-in. Written couldn’t reach your viewing activity.")
                }
                if url.path == "/welcome" { return loginURL }
                return url.path == "/" ? home : nil
            },
            script: Self.readActivity,
            allowsMainFrameURL: { url in
                url.scheme == "https" && allowedHosts.contains(url.host ?? "") &&
                    url.user == nil && url.password == nil && (url.port == nil || url.port == 443)
            }
        )
        if isDisneyPlus {
            config.contentMode = .desktop
            config.capturesLogin = false
            config.followUpURLForPage = { $0.path == saved.path ? home : saved }
        } else {
            config.userAgent = userAgent
        }
        config.readyDocument = Self.signedInDocument
        config.dismissWhileSettling = true
        config.followUpPage = self == .hulu ? (home, Self.combine) : (saved, Self.combine)
        config.followUpFallback = { try Self.combine([$0]) }
        return config
    }

    private static let signedInDocument = #"""
    (() => {
      if (document.querySelector('input[type=email], input[type=password]')) return false;
      const hulu = location.hostname === 'www.hulu.com';
      if (hulu && /unable to determine your location/i.test(document.body?.innerText || '')) return false;
      const saved = hulu ? '/my-stuff' : '/browse/watchlist';
      const heading = [...document.querySelectorAll('h1, [role=heading]')];
      const hasSavedHeading = heading.some(node => /^(my stuff|watchlist)$/i.test(node.textContent.trim()));
      return (location.pathname === saved && hasSavedHeading) ||
        [...document.querySelectorAll('a[href]')].some(link => link.host === location.host && link.pathname === saved);
    })()
    """#

    private static func combine(_ first: String, _ second: String) throws -> String {
        try combine([first, second])
    }

    private static func combine(_ texts: [String]) throws -> String {
        let pages = try texts.map(decode)
        let items = pages.flatMap { $0["items"] as? [[String: Any]] ?? [] }
        let watchlist = pages.flatMap { $0["watchlist"] as? [[String: Any]] ?? [] }
        let summary = pages.reduce(into: [String: String]()) { result, page in
            guard let path = page["path"] as? String, let sections = page["sections"] as? [String] else { return }
            result[path] = sections.isEmpty ? "No activity collection exposed" : sections.joined(separator: ", ")
        }
        let data = try JSONSerialization.data(withJSONObject: [
            "kind": "streaming_activity", "items": items, "watchlist": watchlist, "pages": summary, "rawPages": texts,
        ])
        return String(decoding: data, as: UTF8.self)
    }

    private static func decode(_ text: String) throws -> [String: Any] {
        guard let page = try JSONSerialization.jsonObject(with: Data(text.utf8)) as? [String: Any] else {
            throw WebHistoryImporter.ImportError.failed("The activity page sent something unexpected.")
        }
        return page
    }

    func missingData(in text: String) throws -> [String] {
        let result = try Self.decode(text)
        let pages = try (result["rawPages"] as? [String] ?? []).map(Self.decode)
        let coveredPaths = Set(pages.compactMap { page in
            page["covered"] as? Bool == true ? page["path"] as? String : nil
        })
        let hasViewing = coveredPaths.contains(where: isViewingPage)
        guard hasViewing || coveredPaths.contains(savedPath) else {
            throw WebHistoryImporter.ImportError.failed("\(title) signed in but Written couldn't verify any viewing or saved activity.")
        }
        var missing: [String] = []
        if !hasViewing { missing.append("viewing") }
        if !coveredPaths.contains(savedPath) { missing.append("watchlist") }
        missing.append("viewing_history")
        return missing
    }

    func archive(_ text: String, owner: String) async -> Bool {
        guard AppConfig.internalAPIReplayEnabled, !Task.isCancelled,
              let result = try? Self.decode(text), let texts = result["rawPages"] as? [String],
              let run = await RawArchive.shared.beginRun(source: archiveSource, expectedOwner: owner) else { return false }

        var shortfalls: [RawArchive.Shortfall] = []
        var capturedPaths: Set<String> = []
        for pageText in texts {
            guard let page = try? Self.decode(pageText), let path = page["path"] as? String else { continue }
            capturedPaths.insert(path)
            let saved = await RawArchive.shared.captureStreamingActivity(run, path: path, text: pageText)
            if !saved || page["covered"] as? Bool != true {
                shortfalls.append(.init(endpoint: path,
                                        reason: saved ? "Activity collection not exposed" : "Archive staging failed",
                                        dataTypes: [path == savedPath ? "watchlist" : "viewing"]))
            }
        }
        if !capturedPaths.contains(where: isViewingPage) {
            shortfalls.append(.init(endpoint: homePath, reason: "Activity page did not load", dataTypes: ["viewing"]))
        }
        if !capturedPaths.contains(savedPath) {
            shortfalls.append(.init(endpoint: savedPath, reason: "Saved list did not load", dataTypes: ["watchlist"]))
        }
        shortfalls.append(.init(endpoint: "watch_history", reason: "\(title) account pages expose activity snapshots", dataTypes: ["viewing_history"]))
        let staged = await RawArchive.shared.finishRun(run, shortfalls: shortfalls)
        Task(priority: .utility) { await RawArchive.shared.flushReplayArchives() }
        return staged
    }

#if DEBUG
    /// Intake for the local desktop Chrome pilot. The browser supplies activity
    /// data only. Written stages it under its own signed-in storage identity.
    func archiveBrowserSnapshot(_ data: Data, owner: String) async throws -> Bool {
        let snapshot = try decodeBrowserSnapshot(data)
        return await archive(snapshot.text, owner: owner)
    }

    func decodeBrowserSnapshot(_ data: Data) throws -> (text: String, capturedAt: Date) {
        let provider = self == .hulu ? "hulu" : "disney"
        let invalid = WebHistoryImporter.ImportError.failed("Invalid \(title) desktop activity snapshot.")
        guard let snapshot = try JSONSerialization.jsonObject(with: data) as? [String: Any],
              snapshot["schema"] as? String == "written-\(provider)-browser-snapshot-v1",
              snapshot["source"] as? String == rawValue,
              snapshot["coverage"] as? String == "partial",
              snapshot["history_scope"] as? String == "visible_activity_collections",
              let capturedAt = snapshot["captured_at"] as? String,
              let captureDate = ISO8601DateFormatter().date(from: capturedAt),
              let pages = snapshot["pages"] as? [[String: Any]], !pages.isEmpty else { throw invalid }

        var seenPaths: Set<String> = []
        let texts = try pages.map { page in
            guard let path = page["path"] as? String, path == savedPath || isViewingPage(path), seenPaths.insert(path).inserted,
                  let covered = page["covered"] as? Bool,
                  let sections = page["sections"] as? [String],
                  sections.allSatisfy({ !$0.isEmpty }),
                  let items = page["items"] as? [[String: Any]],
                  let watchlist = page["watchlist"] as? [[String: Any]],
                  (path == savedPath ? items.isEmpty : watchlist.isEmpty),
                  (!covered || !items.isEmpty || (path == savedPath && sections.contains(self == .hulu ? "My Stuff" : "Watchlist"))),
                  items.allSatisfy({ isSnapshotItem($0, path: path, sections: sections, watchlist: false) }),
                  watchlist.allSatisfy({ isSnapshotItem($0, path: path, sections: sections, watchlist: true) }) else { throw invalid }
            let body: [String: Any] = [
                "path": path, "covered": covered, "sections": sections, "items": items, "watchlist": watchlist,
                "capture_method": "desktop_browser", "browser_captured_at": capturedAt,
            ]
            return String(decoding: try JSONSerialization.data(withJSONObject: body), as: UTF8.self)
        }
        let text = try Self.combine(texts)
        _ = try missingData(in: text)
        return (text, captureDate)
    }

    private func isSnapshotItem(_ item: [String: Any], path: String, sections: [String], watchlist: Bool) -> Bool {
        var keys: Set<String> = watchlist ? ["id", "title", "url"] : ["title", "href", "from", "section", "progress", "episode", "remaining"]
        if watchlist, self == .hulu { keys.formUnion(["category", "detail"]) }
        let contentPaths = self == .hulu ? ["/series/", "/movie/", "/watch/", "/network/"] : ["/browse/entity-", "/series/", "/movie/", "/movies/", "/play/", "/video/"]
        guard Set(item.keys).isSubset(of: keys), let title = item["title"] as? String, !title.isEmpty,
              let urlText = item[watchlist ? "url" : "href"] as? String, let url = URLComponents(string: urlText),
              url.scheme == "https", url.host == host, url.port == nil,
              url.user == nil, url.password == nil, url.query == nil, url.fragment == nil,
              contentPaths.contains(where: url.path.hasPrefix)
        else { return false }
        if watchlist {
            guard item["id"] as? String == url.path else { return false }
            if self == .hulu {
                guard let category = item["category"] as? String, sections.contains(category) else { return false }
                if let detail = item["detail"], !(detail is String) { return false }
            }
            return true
        }
        for key in ["episode", "remaining"] where item[key] != nil {
            guard item[key] is String else { return false }
        }
        if let progress = item["progress"] {
            guard let value = progress as? Double, (0...100).contains(value) else { return false }
        }
        let viewingSections = self == .hulu ? ["Continue Watching", "Keep Watching", "Watch History", "Watch Again", "Viewing History"] : ["Continue Watching", "Watch Again"]
        guard let section = item["section"] as? String else { return false }
        return item["from"] as? String == path && sections.contains(section) && viewingSections.contains(section)
    }
#endif

    private static let readActivity = #"""
    const sleep = millis => new Promise(resolve => setTimeout(resolve, millis));
    const path = location.pathname;
    const hulu = location.hostname === 'www.hulu.com';
    const savedPage = path === (hulu ? '/my-stuff' : '/browse/watchlist');
    const sectionName = /^(continue watching|keep watching|watch again|viewing history|watch history)$/i;
    const titlePath = hulu ? /^\/(series|movie|watch|network)\// : /^\/(browse\/entity-|series\/|movies?\/|play\/|video\/)/;
    const sections = new Set();
    const markup = new Map();
    const items = new Map();
    const watchlist = new Map();
    let savedIsEmpty = false;

    function titles(root) {
      return [...root.querySelectorAll('a[href]')].filter(link => link.host === location.host && titlePath.test(link.pathname));
    }

    function title(link) {
      const candidates = [link.innerText, link.querySelector('img[alt]')?.alt,
        link.getAttribute('title'), link.getAttribute('aria-label')];
      const name = candidates.map(value => value?.trim()).find(Boolean) || '';
      return name.replace(/^Cover art for (.+)\.$/i, '$1');
    }

    function progress(card) {
      const meter = card.querySelector('progress[value]');
      if (meter && meter.max > 0) return 100 * meter.value / meter.max;
      for (const node of card.querySelectorAll('img[alt], [aria-label], [aria-valuetext]')) {
        const label = [node.alt, node.getAttribute('aria-label'), node.getAttribute('aria-valuetext')].join(' ');
        const percent = label.match(/(\d+(?:\.\d+)?)%\s*(?:progressed|watched|complete)/i);
        if (percent) return Number(percent[1]);
      }
      return null;
    }

    function capture(card, section) {
      const links = titles(card);
      if (card.matches('a[href]') && card.host === location.host && titlePath.test(card.pathname)) links.unshift(card);
      const named = links.filter(link => title(link));
      const primary = named.find(link => /\/(series|movie)\//.test(link.pathname)) || named[0];
      const playback = links.find(link => /^\/(watch|play)\//.test(link.pathname));
      const details = card.querySelector('[data-testid=cw-set-item-metadata]');
      const lines = (details?.innerText || '').split('\n').map(line => line.trim()).filter(Boolean);
      const remaining = lines.find(line => /remaining$/i.test(line));
      const episode = lines.find(line => /^S\d+:E\d+/i.test(line));
      const name = lines.find(line => line !== remaining && line !== episode) || (primary && title(primary));
      if (!card.querySelector('form, input, script, iframe')) {
        const html = card.outerHTML;
        const id = playback?.pathname || primary?.pathname || card.querySelector('button[aria-label]')?.getAttribute('aria-label') || html;
        markup.set(`${section}|${id}`, {section, html});
      }
      if (!name) return;
      if (savedPage && primary) {
        const item = {id: primary.pathname, title: name, url: primary.href};
        if (hulu) { item.category = section; item.detail = card.innerText.trim(); }
        watchlist.set(hulu ? `${section}|${primary.pathname}` : primary.pathname, item);
      }
      const percent = progress(card);
      if (!savedPage || (!hulu && percent !== null && percent > 0)) {
        const watched = playback || primary;
        if (watched) items.set(watched.pathname, {title: name, href: watched.href, from: path, progress: percent, episode, remaining});
      }
    }

    function captureLinks(root, group) {
      for (const link of titles(root)) {
        const card = link.closest('[data-testid=cw-set-item-wrapper], li, article, [data-testid*=tile], [data-testid*=card]');
        capture(card && root.contains(card) ? card : link, group);
      }
    }

    function scan() {
      if (savedPage) {
        const text = document.querySelector('main, [role=main]')?.innerText || '';
        savedIsEmpty = /(?:\b(?:your )?(?:watchlist|my stuff)(?: is|’s|'s) empty\b|\bnothing on your watchlist\b)/i.test(text);
      }
      if (savedPage && hulu) {
        for (const card of document.querySelectorAll('[data-testid=my-stuff-tile]')) {
          const heading = card.closest('[data-testid=my-stuff-tiles]')?.parentElement?.querySelector('h2');
          const group = heading?.textContent.trim() || 'My Stuff';
          sections.add(group);
          capture(card, group);
        }
      } else if (savedPage) {
        const main = document.querySelector('main, [role=main]');
        if (main?.querySelector('[data-testid=set-item]') || savedIsEmpty) {
          sections.add('Watchlist');
          captureLinks(main, 'Watchlist');
        }
      } else {
        for (const heading of document.querySelectorAll('h2, h3, h4, [role=heading], section[aria-label]')) {
          const group = (heading.getAttribute('aria-label') || heading.textContent).trim();
          if (!sectionName.test(group)) continue;
          sections.add(group);
          for (let root = heading; root && root !== document.body; root = root.parentElement) {
            if (root.matches('main, [role=main]') || root.querySelectorAll('h2, h3, h4').length > 1) break;
            if (titles(root).length) {
              captureLinks(root, group);
              break;
            }
          }
        }
      }
    }

    // Keep the original activity markup as each virtualized collection renders.
    for (let step = 0; step < 32; step++) {
      scan();
      const top = window.scrollY;
      window.scrollBy(0, Math.max(1, Math.floor(window.innerHeight * 0.85)));
      await sleep(275);
      if (window.scrollY === top && step >= 3) break;
    }
    scan();
    const covered = savedPage ? watchlist.size > 0 || savedIsEmpty : items.size > 0;
    return JSON.stringify({path, sections: [...sections], covered,
      markup: [...markup.values()], items: [...items.values()], watchlist: [...watchlist.values()]});
    """#
}
