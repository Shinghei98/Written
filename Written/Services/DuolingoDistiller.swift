import SwiftUI
import UIKit

/// Sign in on Duolingo's own page and try to read your account's learning
/// summary in the temporary browser. A public profile lookup is the fallback.
/// The browser does not capture credentials. A username, if available,
/// enables public refresh.
///
/// - Preview a public profile when neither the signed-in page nor a previous
///   confirmed import identifies it as the learner's own account.
/// - **XP is effort, never proficiency.** Rows say "XP", never "fluent" or a
///   level; the course's crowns are kept as Duolingo states them.
/// - **Change over time**: each read is compared with the last one kept on the
///   phone — per-language XP gained, days between reads — so a course is
///   *active* (XP grew, or it is the selected course) or *dormant*.
/// - **Not exposed here: leagues and rankings** (Duolingo serves those only to
///   a signed-in account). Account-security flags in the response (verified
///   email, linked phone, Apple or Google) are deliberately not kept.
/// - Legacy path only (envelope contract's legacy-only list).
struct DuolingoDistiller {
    enum DuolingoError: LocalizedError {
        case cancelled, notFound, failed(String)
        var errorDescription: String? {
            switch self {
            case .cancelled: return "Duolingo connection was cancelled."
            case .notFound: return "No Duolingo profile has that username."
            case .failed(let m): return m
            }
        }
    }

    struct ImportResult {
        let records: [DistilledRecord]
        let archiveStaged: Bool
    }

    private struct LearningSnapshot {
        let profile: [String: Any]
        let request: URLRequest
        let body: Data
        let status: Int
        let filtered: Bool
    }

    static var storedUsernameKey: String { AccountScope.key("duolingo-username") }
    static var refreshedKey: String { AccountScope.key("duolingo-refreshed") }
    private static var archiveStagedKey: String { AccountScope.key("duolingo-replay-staged") }
    private static let learningFields = [
        "id", "username", "name", "bio", "profileCountry", "creationDate",
        "motivation", "hasPlus", "hasRecentActivity15", "totalXp", "xpGoal",
        "streak", "streakData", "currentCourseId", "fromLanguage",
        "learningLanguage", "courses", "achievements", "_achievements", "currentCourse",
    ]
    private static let loginURL = URL(string: "https://www.duolingo.com/log-in")!
    private static let accountURL = URL(string: "https://www.duolingo.com/settings/account")!
    private static let duolingoHosts: Set<String> = ["www.duolingo.com", "duolingo.com"]
    private static let signInHosts = duolingoHosts.union([
        "accounts.google.com", "www.facebook.com", "m.facebook.com", "facebook.com", "appleid.apple.com"
    ])

    /// Connect: read the learning summary and confirm only unidentified profiles.
    @MainActor
    func distill(previous: [DistilledRecord]) async throws -> ImportResult {
        let owner = AccountScope.current
        let result: (snapshot: LearningSnapshot, isOwnAccount: Bool)
        do {
            result = try await Self.signInForProfile()
        } catch WebHistoryImporter.ImportError.alternateSelected {
            let username = try await Self.askUsername(prefill: UserDefaults.standard.string(forKey: Self.storedUsernameKey))
            result = (try await Self.fetch(username), false)
        } catch WebHistoryImporter.ImportError.cancelled {
            throw DuolingoError.cancelled
        }
        let user = result.snapshot.profile
        let profileID = user["id"].map { String(describing: $0) } ?? ""
        let previouslyConnected = !profileID.isEmpty && profileID.utf8.allSatisfy { (48...57).contains($0) }
            && previous.contains { $0.source == "duolingo" && $0.dataType == "profile" && $0.itemID == profileID }
        if !result.isOwnAccount && !previouslyConnected {
            guard try await Self.confirm(user) else { throw DuolingoError.cancelled }
        }
        return try await Self.save(result.snapshot, owner: owner, previous: previous)
    }

    /// Refreshes the previously connected public profile without opening a browser.
    static func refresh(previous: [DistilledRecord], owner: String) async -> ImportResult? {
        guard AccountScope.current == owner,
              let username = UserDefaults.standard.string(forKey: storedUsernameKey),
              let snapshot = try? await fetch(username) else { return nil }
        let previousID = previous.first { $0.source == "duolingo" && $0.dataType == "profile" }?.itemID
        let returnedID = snapshot.profile["id"].map { String(describing: $0) }
        if let previousID, previousID != "me", returnedID != previousID { return nil }
        return try? await save(snapshot, owner: owner, previous: previous)
    }

    static var isDue: Bool {
        guard UserDefaults.standard.string(forKey: storedUsernameKey) != nil else { return false }
        if AppConfig.rawArchiveEnabled, SupabaseAuth.storedUserID != nil,
           !UserDefaults.standard.bool(forKey: archiveStagedKey) { return true }
        guard let last = UserDefaults.standard.object(forKey: refreshedKey) as? Date else { return true }
        return Date().timeIntervalSince(last) > 7 * 24 * 3600
    }

    static func forget() {
        UserDefaults.standard.removeObject(forKey: storedUsernameKey)
        UserDefaults.standard.removeObject(forKey: refreshedKey)
        UserDefaults.standard.removeObject(forKey: archiveStagedKey)
    }

    @MainActor
    private static func save(_ snapshot: LearningSnapshot, owner: String, previous: [DistilledRecord]) async throws -> ImportResult {
        try Task.checkCancellation()
        guard AccountScope.current == owner else { throw DuolingoError.cancelled }
        let now = Date()
        var staged = !AppConfig.rawArchiveEnabled
        if AppConfig.rawArchiveEnabled {
            staged = await RawArchive.shared.captureDuolingo(
                owner: owner, request: snapshot.request, data: snapshot.body,
                httpStatus: snapshot.status, bodyFiltered: snapshot.filtered
            )
        }
        try Task.checkCancellation()
        guard AccountScope.current == owner else { throw DuolingoError.cancelled }
        UserDefaults.standard.set(snapshot.profile["username"] as? String, forKey: storedUsernameKey)
        UserDefaults.standard.set(now, forKey: refreshedKey)
        UserDefaults.standard.set(staged, forKey: archiveStagedKey)
        return ImportResult(records: records(snapshot.profile, previous: previous, collectedAt: now), archiveStaged: staged)
    }

    @MainActor
    private static func signInForProfile() async throws -> (snapshot: LearningSnapshot, isOwnAccount: Bool) {
        let config = WebHistoryImporter.Config(
            title: "Duolingo",
            startURL: loginURL,
            isLoginPage: { isDuolingoURL($0) && $0.path == "/log-in" },
            isReady: { url in
                isDuolingoURL(url) && (
                    ["/learn", "/profile", "/settings", "/settings/account", "/settings/profile"].contains(url.path)
                    || url.path.hasPrefix("/profile/")
                )
            },
            redirect: { _ in nil },
            script: accountReadScript,
            oneTimeImport: true,
            allowsMainFrameURL: { url in
                url.scheme == "https" && (url.port == nil || url.port == 443)
                    && signInHosts.contains(url.host ?? "")
            },
            alternateActionTitle: "Use username",
            emptyReadPrompt: "Open your Duolingo profile to continue.",
            emptyReadRedirect: { $0.path == "/learn" ? accountURL : nil },
            settleBeforeReading: false
        )
        let result = try await WebHistoryImporter.run(config)
        guard let object = (try? JSONSerialization.jsonObject(with: Data(result.utf8))) as? [String: Any] else {
            throw DuolingoError.failed("Duolingo returned an unreadable learning profile.")
        }
#if DEBUG
        let browserReadMs = object["browserReadMs"] as? Int ?? 0
#endif
        if let body = object["body"] as? String,
           let urlString = object["url"] as? String, let url = URL(string: urlString),
           isDuolingoURL(url), url.path.hasPrefix("/2017-06-30/users/"),
           let status = object["status"] as? Int, (200..<300).contains(status) {
#if DEBUG
            NSLog("[Duolingo] Read the signed-in learning profile in %ld ms.", browserReadMs)
#endif
            return (try snapshot(Data(body.utf8), request: URLRequest(url: url), status: status), true)
        }
        guard let username = object["username"] as? String, !username.isEmpty else {
            throw DuolingoError.failed("Duolingo did not return a learning profile.")
        }
#if DEBUG
        let lookupStart = ProcessInfo.processInfo.systemUptime
#endif
        let profile = try await fetch(username)
#if DEBUG
        let lookupMs = Int((ProcessInfo.processInfo.systemUptime - lookupStart) * 1000)
        NSLog("[Duolingo] Found the profile handle in %ld ms. Public lookup took %ld ms.", browserReadMs, lookupMs)
#endif
        return (profile, object["isOwnAccount"] as? Bool == true)
    }

    private static func isDuolingoURL(_ url: URL) -> Bool {
        url.scheme == "https" && (url.port == nil || url.port == 443)
            && duolingoHosts.contains(url.host ?? "")
    }

    // The signed-in Learn page requests course data for the active account.
    // Use only an unambiguous account identified by that page, and let the
    // same-origin browser request use its existing session. Fall back to the
    // public handle when this undocumented first-party read is unavailable.
    private static let accountReadScript = #"""
    const readStartedAt = performance.now();
    const result = data => JSON.stringify({ ...data, browserReadMs: Math.round(performance.now() - readStartedAt) });

    function signedInAccountID() {
        const candidates = new Set();
        for (const entry of performance.getEntriesByType('resource')) {
            const url = new URL(entry.name);
            if (url.origin !== location.origin) continue;
            const match = url.pathname.match(/^\/2017-06-30\/users\/([1-9][0-9]*)\/?$/);
            const fields = url.searchParams.get('fields') || '';
            if (match && /(?:^|[,{])currentCourse(?:$|[,{}])/.test(fields)) candidates.add(match[1]);
        }
        return candidates.size === 1 ? [...candidates][0] : null;
    }

    async function learningProfile(accountID) {
        const path = new URL('/2017-06-30/users/' + accountID, location.origin);
        path.searchParams.set('fields', '\#(learningFields.joined(separator: ","))');
        try {
            const response = await fetch(path, {
                credentials: 'same-origin', redirect: 'error', signal: AbortSignal.timeout(2500),
                headers: { Accept: 'application/json' },
            });
            if (!response.ok) return null;
            const body = await response.text();
            const data = JSON.parse(body);
            if (String(data.id) !== accountID || !Array.isArray(data.courses)) return null;
            return { body, url: path.href, status: response.status };
        } catch {
            return null;
        }
    }

    const fromUsername = (username, isOwnAccount = false) => result({ username, isOwnAccount });

    function username(value) {
        const text = (value || '').trim();
        return /^[\p{L}\p{N}_.-]+$/u.test(text) ? text : '';
    }

    function profileUsername(path) {
        const match = path.match(/^\/profile\/([^/]+)\/?$/);
        if (!match) return '';
        try {
            return username(decodeURIComponent(match[1]));
        } catch {
            return '';
        }
    }

    function accountField() {
        const field = document.querySelector(
            'input[name="username" i], input[id="username" i], ' +
            'input[aria-label="username" i], input[data-test*="username" i]'
        );
        const fromField = username(field?.value);
        if (fromField) return fromField;

        const labels = document.querySelectorAll('label, span, div, p');
        for (const label of labels) {
            if (label.childElementCount || label.textContent.trim().toLowerCase() !== 'username') continue;
            const fields = label.parentElement?.querySelectorAll('input');
            const match = label.control ?? (fields?.length === 1 ? fields[0] : null);
            const fromLabel = username(match?.value);
            if (fromLabel) return fromLabel;
        }
        return '';
    }

    const profileText = /^(?:your |my )?profile$/i;
    function profileLabel(element) {
        return (element.getAttribute('aria-label') || element.textContent || '').trim();
    }

    let openedProfile = false;
    let triedAccount = false;
    for (let attempt = 0; attempt < 32; attempt += 1) {
        if (!['www.duolingo.com', 'duolingo.com'].includes(location.hostname)) break;
        const path = location.pathname.replace(/\/$/, '');
        if (path === '/learn' && !triedAccount) {
            const accountID = signedInAccountID();
            if (accountID) {
                triedAccount = true;
                const profile = await learningProfile(accountID);
                if (profile) return result(profile);
            }
        }
        const fromProfile = profileUsername(path);
        if (fromProfile) return fromUsername(fromProfile);

        const settings = ['/settings', '/settings/account', '/settings/profile'].includes(path);
        if (settings) {
            const fromField = accountField();
            if (fromField) return fromUsername(fromField, true);
        }
        if (!settings && path !== '/learn' && path !== '/profile') break;

        if (path === '/profile') {
            const handle = document.querySelector('[data-test="profile-username"], [data-testid="profile-username"]');
            const heading = document.querySelector('main h1, [role="main"] h1, h1');
            const nearby = heading?.parentElement?.querySelectorAll('span, p') ?? [];
            const handleText = handle?.textContent.trim()
                || [...nearby].find(element => /^@[\p{L}\p{N}_.-]+$/u.test(element.textContent.trim()))?.textContent.trim();
            const fromHeader = username(handleText?.replace(/^@/, ''));
            if (fromHeader) return fromUsername(fromHeader, true);
        }

        const links = [...document.querySelectorAll('a[href^="/profile"], a[href^="https://www.duolingo.com/profile"]')];
        const profiles = new Map();
        for (const link of links) {
            const target = new URL(link.getAttribute('href'), location.href);
            if (target.origin !== location.origin) continue;
            const fromLink = profileUsername(target.pathname);
            const label = profileLabel(link);
            const ownLink = path === '/learn' && profileText.test(label)
                || settings && /^view your profile$/i.test(label);
            if (fromLink && (settings || ownLink)) {
                profiles.set(fromLink, ownLink || profiles.get(fromLink) === true);
            }
        }
        if (profiles.size === 1) {
            const [handle, isOwnAccount] = [...profiles][0];
            return fromUsername(handle, isOwnAccount);
        }

        if (path === '/learn' && !openedProfile) {
            const profileLink = links.find(link => {
                const target = new URL(link.getAttribute('href'), location.href);
                return target.origin === location.origin && target.pathname === '/profile';
            });
            const ownProfile = profileLink ?? [...document.querySelectorAll('button, [role="tab"]')]
                .find(element => profileText.test(profileLabel(element)));
            if (ownProfile) {
                openedProfile = true;
                ownProfile.click();
            }
        }

        await new Promise(resolve => setTimeout(resolve, 250));
    }
    return '';
    """#

    // MARK: Network

    private static func fetch(_ username: String) async throws -> LearningSnapshot {
        var url = URLComponents(string: "https://www.duolingo.com/2017-06-30/users")!
        url.queryItems = [
            URLQueryItem(name: "username", value: username),
            URLQueryItem(name: "fields", value: "users{\(learningFields.joined(separator: ","))}"),
        ]
        var request = URLRequest(url: url.url!)
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        let (data, response) = try await URLSession.shared.data(for: request)
        guard let status = (response as? HTTPURLResponse)?.statusCode, status == 200 else {
            throw DuolingoError.failed("Couldn't reach Duolingo (\((response as? HTTPURLResponse)?.statusCode ?? 0)).")
        }
        return try snapshot(data, request: request, status: status, publicUsername: username)
    }

    private static func snapshot(
        _ data: Data, request: URLRequest, status: Int, publicUsername: String? = nil
    ) throws -> LearningSnapshot {
        guard let json = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else {
            throw DuolingoError.failed("Duolingo returned an unreadable learning profile.")
        }
        let profile: [String: Any]
        var filtered = false
        if let publicUsername {
            let users = json["users"] as? [[String: Any]] ?? []
            guard let match = users.first(where: {
                ($0["username"] as? String)?.caseInsensitiveCompare(publicUsername) == .orderedSame
            }) else { throw DuolingoError.notFound }
            profile = match
            filtered = users.count != 1 || json.count != 1
        } else {
            profile = json
        }
        // Keep the provider's exact bytes when it honors the field projection.
        // Some builds of its endpoint have returned account flags in addition
        // to requested learning fields. Never put those in the archive.
        let fields = Set(learningFields)
        let scoped = profile.filter { fields.contains($0.key) }
        filtered = filtered || scoped.count != profile.count
        let body: Data
        if filtered {
            let payload: [String: Any] = publicUsername == nil ? scoped : ["users": [scoped]]
            body = try JSONSerialization.data(withJSONObject: payload)
        } else {
            body = data
        }
        return LearningSnapshot(profile: scoped, request: request, body: body, status: status, filtered: filtered)
    }

    // MARK: Asking and confirming

    /// The username, asked in the app's own sheet — the "What did we miss?"
    /// shape (`BiographicsSheet`): "Username" in bold, "No password required."
    /// beneath, one field, one Save button, tap outside to cancel (owner,
    /// 2026-11-29), rather than a system alert with Cancel and Next.
    @MainActor
    private static func askUsername(prefill: String?) async throws -> String {
        try await withCheckedThrowingContinuation { continuation in
            guard let presenter = WebHistoryImporter.topViewController() else {
                continuation.resume(throwing: DuolingoError.failed("Couldn't open the prompt.")); return
            }
            var host: UIViewController?
            var answered = false
            func close(_ result: Result<String, Error>) {
                guard !answered else { return }
                answered = true
                host?.dismiss(animated: true) { continuation.resume(with: result) }
            }
            let sheet = DuolingoUsernameSheet(
                initial: prefill ?? "",
                onSave: { name in close(.success(name)) },
                onCancel: { close(.failure(DuolingoError.cancelled)) })
            let controller = UIHostingController(rootView: sheet)
            controller.view.backgroundColor = .clear
            controller.modalPresentationStyle = .overFullScreen
            controller.modalTransitionStyle = .crossDissolve
            host = controller
            presenter.present(controller, animated: true)
        }
    }

    /// **"Is this you?"** — name, streak and languages, before anything is kept.
    @MainActor
    private static func confirm(_ user: [String: Any]) async throws -> Bool {
        let username = user["username"] as? String ?? ""
        let name = (user["name"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? "Duolingo profile"
        let courses = (user["courses"] as? [[String: Any]] ?? []).compactMap { $0["title"] as? String }
        let streak = user["streak"] as? Int ?? 0
        let since = (user["creationDate"] as? Double).map { Date(timeIntervalSince1970: $0) }
        let year = since.map { Calendar.current.component(.year, from: $0) }
        var lines = [username.isEmpty ? name : "\(name) (@\(username))"]
        lines.append("\(streak)-day streak · \(user["totalXp"] ?? 0) XP")
        if !courses.isEmpty { lines.append(courses.prefix(6).joined(separator: ", ") + (courses.count > 6 ? " +\(courses.count - 6)" : "")) }
        if let year { lines.append("Learning since \(year)") }
        return await withCheckedContinuation { continuation in
            let alert = UIAlertController(title: "Is this you?", message: lines.joined(separator: "\n"), preferredStyle: .alert)
            alert.addAction(UIAlertAction(title: "Not me", style: .cancel) { _ in continuation.resume(returning: false) })
            alert.addAction(UIAlertAction(title: "Yes, connect", style: .default) { _ in continuation.resume(returning: true) })
            guard let presenter = WebHistoryImporter.topViewController() else { continuation.resume(returning: false); return }
            presenter.present(alert, animated: true)
        }
    }

    // MARK: Rows

    static func records(_ user: [String: Any], previous: [DistilledRecord], collectedAt: Date) -> [DistilledRecord] {
        let day = DateFormatter()
        day.locale = Locale(identifier: "en_US_POSIX")
        day.dateFormat = "yyyy-MM-dd"
        let iso = ISO8601DateFormatter()
        // The last read's XP per course and its time, for change over time.
        var lastXP: [String: Int] = [:]
        var lastRead: Date?
        for r in previous where r.source == "duolingo" && r.dataType == "course" {
            if let xp = r.extra.split(separator: ";").first(where: { $0.hasPrefix("xp=") }).flatMap({ Int($0.dropFirst(3)) }) {
                lastXP[r.itemID] = xp
            }
            lastRead = max(lastRead ?? .distantPast, r.collectedAt)
        }
        let daysSince = lastRead.map { max(collectedAt.timeIntervalSince($0) / 86400, 0) }
        let current = user["currentCourseId"] as? String ?? ""
        var records: [DistilledRecord] = []

        var profile: [String: Any] = [
            "total_xp": user["totalXp"] ?? "", "streak": user["streak"] ?? "", "plus": user["hasPlus"] ?? "",
            "current_course": current, "from_language": user["fromLanguage"] ?? "",
            "motivation": user["motivation"] ?? "", "country": user["profileCountry"] ?? "",
            "recent_activity_15d": user["hasRecentActivity15"] ?? "",
        ]
        if let created = user["creationDate"] as? Double { profile["joined"] = day.string(from: Date(timeIntervalSince1970: created)) }
        if let bio = user["bio"] as? String, !bio.isEmpty { profile["bio"] = String(bio.prefix(300)) }
        records.append(DistilledRecord(
            source: "duolingo", dataType: "profile", itemID: "\(user["id"] ?? "me")",
            name: (user["name"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? "Duolingo profile", creator: "",
            detail: "\(user["streak"] ?? 0)-day streak · \(user["totalXp"] ?? 0) XP",
            extra: ExtraFields.make(profile), collectedAt: collectedAt))

        for course in user["courses"] as? [[String: Any]] ?? [] {
            guard let id = course["id"] as? String, let title = course["title"] as? String else { continue }
            let xp = course["xp"] as? Int ?? 0
            var fields: [String: Any] = [
                "xp": xp, "crowns": course["crowns"] ?? "", "learning": course["learningLanguage"] ?? "",
                "from": course["fromLanguage"] ?? "", "current": id == current,
            ]
            let status: String
            if let before = lastXP[id] {
                let gained = xp - before
                fields["xp_change"] = gained
                if let daysSince { fields["days_between_reads"] = Int(daysSince.rounded()) }
                status = gained > 0 || id == current ? "active" : "dormant"
            } else {
                status = id == current ? "active" : "first read"
            }
            fields["status"] = status
            records.append(DistilledRecord(
                source: "duolingo", dataType: "course", itemID: id, name: title,
                creator: "\(course["learningLanguage"] ?? "") from \(course["fromLanguage"] ?? "")",
                detail: "\(xp) XP · \(status)", extra: ExtraFields.make(fields), collectedAt: collectedAt))
        }

        let streaks = user["streakData"] as? [String: Any] ?? [:]
        for (key, label) in [("currentStreak", "Current streak"), ("previousStreak", "Previous streak"), ("longestStreak", "Longest streak")] {
            guard let s = streaks[key] as? [String: Any], let length = s["length"] as? Int else { continue }
            records.append(DistilledRecord(
                source: "duolingo", dataType: "streak", itemID: key, name: label, creator: "",
                detail: "\(length) days",
                extra: ExtraFields.make(["length": length, "start": s["startDate"] ?? "", "end": s["endDate"] ?? "",
                                         "last_extended": s["lastExtendedDate"] ?? ""]),
                collectedAt: collectedAt))
        }

        // Achievements, in whichever of the two shapes the profile carries.
        let achievements = (user["achievements"] as? [Any] ?? []) + (user["_achievements"] as? [Any] ?? [])
        var seen = Set<String>()
        for a in achievements {
            let dict = a as? [String: Any]
            let name = (dict?["name"] as? String) ?? (dict?["achievementName"] as? String) ?? (a as? String) ?? ""
            guard !name.isEmpty, seen.insert(name).inserted else { continue }
            records.append(DistilledRecord(
                source: "duolingo", dataType: "achievement", itemID: name, name: name, creator: "",
                detail: (dict?["tier"]).map { "Tier \($0)" } ?? "Achievement",
                extra: ExtraFields.make(dict ?? [:], skipping: ["name"]), collectedAt: collectedAt))
        }
        _ = iso
        return records
    }
}

/// Duolingo's username sheet: `BiographicsSheet`, as "What did we miss?" uses it.
struct DuolingoUsernameSheet: View {
    let initial: String
    let onSave: (String) -> Void
    let onCancel: () -> Void
    @State private var text = ""
    @FocusState private var focused: Bool

    private var trimmed: String {
        text.trimmingCharacters(in: .whitespaces).replacingOccurrences(of: "@", with: "")
    }

    var body: some View {
        BiographicsSheet(
            title: "Username",
            subtitle: "No password required.",
            confirmEnabled: !trimmed.isEmpty,
            confirmTitle: "Save",
            boldTitle: true,
            onConfirm: { onSave(trimmed) },
            onCancel: onCancel
        ) {
            TextField("Duolingo username", text: $text)
                .font(BrandFont.body(17))
                .foregroundStyle(GardenPalette.ink)
                .multilineTextAlignment(.center)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .submitLabel(.done)
                .onSubmit { if !trimmed.isEmpty { onSave(trimmed) } }
                .focused($focused)
                .padding(.vertical, 11)
                .padding(.horizontal, 14)
                .background(GardenPalette.parchment, in: RoundedRectangle(cornerRadius: 12))
                .overlay {
                    RoundedRectangle(cornerRadius: 12)
                        .strokeBorder(GardenPalette.ink.opacity(0.08), lineWidth: 1)
                }
        }
        .onAppear {
            text = initial
            focused = true
        }
    }
}
