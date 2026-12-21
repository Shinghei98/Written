import AuthenticationServices
import Foundation

/// Opens Steam's official OpenID login and reads the library through
/// Written's server. The internal pilot also saves the original API responses.
struct SteamDistiller {
    struct Result {
        let records: [DistilledRecord]
        let missing: [String]
    }

    enum SteamError: LocalizedError {
        case cancelled
        case notVerified
        case notConfigured
        case privateLibrary
        case emptyLibrary
        case server(String)

        var errorDescription: String? {
            switch self {
            case .cancelled: return "Steam sign-in was cancelled."
            case .notVerified: return "Steam couldn't confirm that sign-in. Please try again."
            case .notConfigured: return "Steam isn't set up on our side yet."
            // An absence is not a refusal, and it is not "plays nothing":
            // Steam returns nothing at all for a profile whose game details
            // are private, so say which setting to change.
            case .privateLibrary:
                return "Your Steam game details are private. In Steam, set Privacy → Game details to Public, then connect again."
            case .emptyLibrary: return "No games in that Steam library yet."
            case .server(let message): return message
            }
        }
    }

    /// The edge function Steam returns to; also the OpenID realm.
    private static var functionURL: URL {
        AppConfig.supabaseURL.appendingPathComponent("functions/v1/steam")
    }

    @MainActor
    func distill(owner: String, archive: Bool = false) async throws -> Result {
        let returnURL: URL
        do {
            returnURL = try await Self.returnURL(owner: owner, archive: archive)
        } catch is ArchiveUnavailable {
            // The preparation happens before OpenID. Still offer a single
            // sign-in on servers that only support the normal Steam import.
            return try await distill(owner: owner, archive: false)
        }
        let payload = try await signIn(returnURL: returnURL, archive: archive)
        let library = try await Self.request(Self.functionURL, owner: owner, payload: payload)
        var missing = (library["missing"] as? [String] ?? []).map { "steam_\($0)" }
        if archive, (library["owned"] as? [String: Any])?["game_count"] == nil,
           (library["owned"] as? [String: Any])?["games"] == nil,
           !missing.contains("steam_owned_games") {
            missing.append("steam_game_details")
        }
        let rows = try Self.records(from: library, collectedAt: Date(), allowEmpty: archive || !missing.isEmpty)
        return Result(records: rows, missing: missing)
    }

    private struct ArchiveUnavailable: Error {}

    private static func returnURL(owner: String, archive: Bool) async throws -> URL {
        if archive {
            let reply = try await request(functionURL, owner: owner, payload: ["mode": "prepare_archive"])
            guard let text = reply["return_url"] as? String, let url = URL(string: text),
                  url.scheme == functionURL.scheme, url.host == functionURL.host,
                  url.port == functionURL.port, url.path == functionURL.path else {
                throw SteamError.notVerified
            }
            return url
        }
        var components = URLComponents(url: functionURL, resolvingAgainstBaseURL: false)!
        components.queryItems = [URLQueryItem(name: "mode", value: "return")]
        return components.url!
    }

    @MainActor
    private func signIn(returnURL: URL, archive: Bool) async throws -> [String: String] {
        try Task.checkCancellation()
        var login = URLComponents(string: "https://steamcommunity.com/openid/login")!
        login.queryItems = [
            URLQueryItem(name: "openid.ns", value: "http://specs.openid.net/auth/2.0"),
            URLQueryItem(name: "openid.mode", value: "checkid_setup"),
            URLQueryItem(name: "openid.return_to", value: returnURL.absoluteString),
            URLQueryItem(name: "openid.realm", value: AppConfig.supabaseURL.absoluteString),
            URLQueryItem(name: "openid.identity", value: "http://specs.openid.net/auth/2.0/identifier_select"),
            URLQueryItem(name: "openid.claimed_id", value: "http://specs.openid.net/auth/2.0/identifier_select"),
        ]

        let presenter = SteamSignInPresenter()
        let callback: URL = try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { continuation in
                let session = ASWebAuthenticationSession(url: login.url!, callbackURLScheme: "written-steam") { url, error in
                    guard presenter.session != nil else { return }
                    presenter.session = nil
                    if let url {
                        continuation.resume(returning: url)
                    } else if let error = error as? ASWebAuthenticationSessionError, error.code == .canceledLogin {
                        continuation.resume(throwing: SteamError.cancelled)
                    } else {
                        continuation.resume(throwing: error ?? SteamError.notVerified)
                    }
                }
                session.presentationContextProvider = presenter
                session.prefersEphemeralWebBrowserSession = false
                presenter.session = session
                if !session.start(), presenter.session != nil {
                    presenter.session = nil
                    continuation.resume(throwing: SteamError.notVerified)
                }
            }
        } onCancel: {
            Task { @MainActor in presenter.session?.cancel() }
        }
        try Task.checkCancellation()

        let items = URLComponents(url: callback, resolvingAgainstBaseURL: false)?.queryItems ?? []
        func value(_ name: String) -> String? { items.first { $0.name == name }?.value }
        if let error = value("error") {
            throw error == "cancelled" ? SteamError.cancelled : SteamError.notVerified
        }
        guard let steamid = value("steamid"), let exp = value("exp"), let sig = value("sig") else {
            throw SteamError.notVerified
        }
        var payload = ["steamid": steamid, "exp": exp, "sig": sig]
        if archive {
            guard let ticket = value("archive") else { throw SteamError.notVerified }
            payload["archive"] = ticket
        }
        return payload
    }

    static func eraseArchives(owner: String) async throws {
        let url = AppConfig.supabaseURL.appendingPathComponent("rest/v1/rpc/delete_steam_replay_archives")
        _ = try await request(url, owner: owner, payload: [:])
    }

    private static func request(_ url: URL, owner: String, payload: [String: String]) async throws -> [String: Any] {
        try Task.checkCancellation()
        guard AccountScope.current == owner,
              let token = await SupabaseAuth.shared.validAccessToken(),
              await SupabaseAuth.shared.userID == owner,
              AccountScope.current == owner else {
            throw SteamError.server("Sign in to Written first.")
        }
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.setValue(AppConfig.supabaseAnonKey, forHTTPHeaderField: "apikey")
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONSerialization.data(withJSONObject: payload)
        let (data, response) = try await URLSession.shared.data(for: request)
        try Task.checkCancellation()
        guard AccountScope.current == owner else { throw SteamError.cancelled }
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        let body = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
        guard (200..<300).contains(status) else {
            if payload["mode"] == "prepare_archive",
               status == 400 || body["error"] as? String == "archive_unavailable" {
                throw ArchiveUnavailable()
            }
            switch body["error"] as? String {
            case "steam_not_configured": throw SteamError.notConfigured
            case "link_expired", "bad_signature", "archive_account_mismatch": throw SteamError.notVerified
            case "bad_request" where url == functionURL: throw SteamError.notVerified
            case "archive_unavailable": throw SteamError.server("Steam replay storage is unavailable.")
            case "archive_partial": throw SteamError.server("The Steam archive is incomplete. Responses already saved can still be analyzed.")
            default: throw SteamError.server("Couldn't reach Steam (\(status)). Please try again.")
            }
        }
        return body
    }

    // MARK: - Records

    static func records(from library: [String: Any], collectedAt: Date, allowEmpty: Bool = false) throws -> [DistilledRecord] {
        let steamid = library["steamid"] as? String ?? ""
        let owned = library["owned"] as? [String: Any]
        let games = owned?["games"] as? [[String: Any]] ?? []
        let recent = (library["recent"] as? [String: Any])?["games"] as? [[String: Any]] ?? []
        // 3 is "public"; anything else hides game details from the API.
        let visibility = library["communityVisibility"] as? Int

        if games.isEmpty && !allowEmpty {
            throw visibility == 3 ? SteamError.emptyLibrary : SteamError.privateLibrary
        }

        var records: [DistilledRecord] = []
        if let player = library["player"] as? [String: Any] {
            var fields = player
            fields["steam_level"] = library["level"]
            fields["game_count"] = owned?["game_count"]
            let name = player["personaname"] as? String ?? "Steam profile"
            let level = (library["level"] as? Int).map { "Steam level \($0)" } ?? "Steam profile"
            records.append(DistilledRecord(
                source: "steam", dataType: "profile", itemID: steamid, name: name,
                creator: "", detail: level, extra: extra(fields, skipping: ["personaname"]),
                collectedAt: collectedAt))
        }
        for game in games {
            records.append(gameRecord(game, type: "owned_game", collectedAt: collectedAt))
        }
        for game in recent {
            records.append(gameRecord(game, type: "recently_played", collectedAt: collectedAt))
        }
        return records
    }

    private static func gameRecord(_ game: [String: Any], type: String, collectedAt: Date) -> DistilledRecord {
        let appid = (game["appid"] as? Int).map(String.init) ?? "\(game["appid"] ?? "")"
        let minutes = game["playtime_forever"] as? Int ?? 0
        let detail = minutes == 0 ? "Never played"
            : minutes < 60 ? "\(minutes) min played"
            : "\(minutes / 60) h played"
        return DistilledRecord(
            source: "steam", dataType: type, itemID: appid,
            name: game["name"] as? String ?? "App \(appid)",
            creator: "", detail: detail,
            extra: extra(game, skipping: ["name", "appid"]),
            collectedAt: collectedAt)
    }

    /// Every remaining field as `key=value`, sorted so a re-distill of an
    /// unchanged game compares equal and is not stored again
    /// (`append_source_records`). The separators are stripped from values,
    /// since a stray `;` would split one field into two.
    private static func extra(_ fields: [String: Any], skipping: Set<String>) -> String {
        fields.keys.sorted().compactMap { key -> String? in
            guard !skipping.contains(key), let raw = fields[key] else { return nil }
            let value: String
            switch raw {
            case let array as [Any]: value = array.map { "\($0)" }.joined(separator: ",")
            case is NSNull: return nil
            default: value = "\(raw)"
            }
            let clean = value.replacingOccurrences(of: ";", with: " ").replacingOccurrences(of: "=", with: " ")
            return "\(key)=\(clean)"
        }.joined(separator: ";")
    }
}

/// Holds the session for its lifetime and anchors the sheet.
@MainActor
private final class SteamSignInPresenter: NSObject, ASWebAuthenticationPresentationContextProviding {
    var session: ASWebAuthenticationSession?
    func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor {
        ASPresentationAnchor()
    }
}
