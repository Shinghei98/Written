import SwiftUI
import UIKit

/// **Duolingo — Interests, by username only** (owner, 2026-11-29). Duolingo
/// publishes a profile's learning record at an undocumented, unauthenticated
/// endpoint, `/2017-06-30/users?username=…`, so the connection is: enter a
/// username → **preview "Is this you?"** → confirm → distil. No password, no
/// sign-in page, nothing stored but the username (for the weekly refresh).
///
/// - **The preview is the safeguard**: a username can name anybody, and
///   Duolingo profiles are public; the person confirms the name, streak and
///   languages are theirs before anything is kept.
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

    static var storedUsernameKey: String { AccountScope.key("duolingo-username") }
    static var refreshedKey: String { AccountScope.key("duolingo-refreshed") }

    /// Connect: ask, fetch, preview, confirm, build rows.
    @MainActor
    func distill(previous: [DistilledRecord]) async throws -> [DistilledRecord] {
        let username = try await Self.askUsername(prefill: UserDefaults.standard.string(forKey: Self.storedUsernameKey))
        let user = try await Self.fetch(username)
        guard try await Self.confirm(user) else { throw DuolingoError.cancelled }
        UserDefaults.standard.set(username, forKey: Self.storedUsernameKey)
        UserDefaults.standard.set(Date(), forKey: Self.refreshedKey)
        return Self.records(user, previous: previous, collectedAt: Date())
    }

    /// The weekly refresh: stored username, no questions, nil on any failure.
    static func refresh(previous: [DistilledRecord]) async -> [DistilledRecord]? {
        guard let username = UserDefaults.standard.string(forKey: storedUsernameKey),
              let user = try? await fetch(username) else { return nil }
        UserDefaults.standard.set(Date(), forKey: refreshedKey)
        return records(user, previous: previous, collectedAt: Date())
    }

    static var isDue: Bool {
        guard UserDefaults.standard.string(forKey: storedUsernameKey) != nil else { return false }
        guard let last = UserDefaults.standard.object(forKey: refreshedKey) as? Date else { return true }
        return Date().timeIntervalSince(last) > 7 * 24 * 3600
    }

    static func forget() {
        UserDefaults.standard.removeObject(forKey: storedUsernameKey)
        UserDefaults.standard.removeObject(forKey: refreshedKey)
    }

    // MARK: Network

    static func fetch(_ username: String) async throws -> [String: Any] {
        var url = URLComponents(string: "https://www.duolingo.com/2017-06-30/users")!
        url.queryItems = [URLQueryItem(name: "username", value: username)]
        var request = URLRequest(url: url.url!)
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        let (data, response) = try await URLSession.shared.data(for: request)
        guard (response as? HTTPURLResponse)?.statusCode == 200,
              let json = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else {
            throw DuolingoError.failed("Couldn't reach Duolingo (\((response as? HTTPURLResponse)?.statusCode ?? 0)).")
        }
        guard let user = (json["users"] as? [[String: Any]])?.first else { throw DuolingoError.notFound }
        return user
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
        let name = (user["name"] as? String).flatMap { $0.isEmpty ? nil : $0 } ?? (user["username"] as? String ?? "")
        let courses = (user["courses"] as? [[String: Any]] ?? []).compactMap { $0["title"] as? String }
        let streak = user["streak"] as? Int ?? 0
        let since = (user["creationDate"] as? Double).map { Date(timeIntervalSince1970: $0) }
        let year = since.map { Calendar.current.component(.year, from: $0) }
        var lines = ["\(name) (@\(user["username"] ?? ""))"]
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
