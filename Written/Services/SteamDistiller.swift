import AuthenticationServices
import Foundation

/// **Steam — the Games branch's first source** (owner, 2026-11-28).
///
/// Chosen over "Apple Games" because iOS cannot say which apps or games are
/// installed — Game Center exposes only this app's own achievements, and the
/// Screen Time picker hands back opaque tokens — while Steam's Web API returns
/// every game somebody owns with the hours they have played it.
///
/// **One button, no password in this app.** Steam's own sign-in page opens in
/// the system sheet (`ASWebAuthenticationSession`, reusing Safari's Steam
/// cookies, so a returning player usually just taps *Sign In*); the Steam Web
/// API terms forbid ever handling the Steam password, and this never sees it.
/// Steam returns the browser to the `steam` edge function, which verifies the
/// sign-in with Steam and sends the app the SteamID with a five-minute
/// signature; the app redeems that for the library. **The Web API key lives in
/// the function**: Steam's terms require it be kept confidential, which a key
/// in the binary is not.
///
/// **A connection is a snapshot**, as everywhere here: the signature expires,
/// so a re-distill signs in again (one tap with the cookie).
///
/// **If it can be distilled, distil it**: every field Steam returns for a game
/// or the profile goes into `extra`, arrays joined by commas.
struct SteamDistiller {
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
    func distill() async throws -> [DistilledRecord] {
        let link = try await signIn()
        let library = try await fetchLibrary(link)
        return try Self.records(from: library, collectedAt: Date())
    }

    // MARK: - Sign-in

    private struct Link { let steamid: String, exp: String, sig: String }

    @MainActor
    private func signIn() async throws -> Link {
        var returnTo = URLComponents(url: Self.functionURL, resolvingAgainstBaseURL: false)!
        returnTo.queryItems = [URLQueryItem(name: "mode", value: "return")]
        var login = URLComponents(string: "https://steamcommunity.com/openid/login")!
        login.queryItems = [
            URLQueryItem(name: "openid.ns", value: "http://specs.openid.net/auth/2.0"),
            URLQueryItem(name: "openid.mode", value: "checkid_setup"),
            URLQueryItem(name: "openid.return_to", value: returnTo.url!.absoluteString),
            URLQueryItem(name: "openid.realm", value: AppConfig.supabaseURL.absoluteString),
            URLQueryItem(name: "openid.identity", value: "http://specs.openid.net/auth/2.0/identifier_select"),
            URLQueryItem(name: "openid.claimed_id", value: "http://specs.openid.net/auth/2.0/identifier_select"),
        ]

        let presenter = SteamSignInPresenter()
        let callback: URL = try await withCheckedThrowingContinuation { continuation in
            let session = ASWebAuthenticationSession(url: login.url!, callbackURLScheme: "written-steam") { url, error in
                // Keeps the presenter (and through it the session) alive until
                // Steam calls back; the session holds its provider weakly.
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
            session.start()
        }

        let items = URLComponents(url: callback, resolvingAgainstBaseURL: false)?.queryItems ?? []
        func value(_ name: String) -> String? { items.first { $0.name == name }?.value }
        if let error = value("error") {
            throw error == "cancelled" ? SteamError.cancelled : SteamError.notVerified
        }
        guard let steamid = value("steamid"), let exp = value("exp"), let sig = value("sig") else {
            throw SteamError.notVerified
        }
        return Link(steamid: steamid, exp: exp, sig: sig)
    }

    // MARK: - Library

    private func fetchLibrary(_ link: Link) async throws -> [String: Any] {
        // Awaits a restore rather than reading the cached token, which a cold
        // launch does not have yet (CLAUDE.md, "Never guard a request on the
        // stored accessToken").
        guard let token = await SupabaseAuth.shared.validAccessToken() else {
            throw SteamError.server("Sign in to Written first.")
        }
        var request = URLRequest(url: Self.functionURL)
        request.httpMethod = "POST"
        request.setValue(AppConfig.supabaseAnonKey, forHTTPHeaderField: "apikey")
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONSerialization.data(withJSONObject: [
            "steamid": link.steamid, "exp": link.exp, "sig": link.sig,
        ])
        let (data, response) = try await URLSession.shared.data(for: request)
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        let body = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
        guard (200..<300).contains(status) else {
            switch body["error"] as? String {
            case "steam_not_configured": throw SteamError.notConfigured
            case "link_expired", "bad_signature": throw SteamError.notVerified
            default: throw SteamError.server("Couldn't reach Steam (\(status)). Please try again.")
            }
        }
        return body
    }

    // MARK: - Records

    static func records(from library: [String: Any], collectedAt: Date) throws -> [DistilledRecord] {
        let steamid = library["steamid"] as? String ?? ""
        let owned = library["owned"] as? [String: Any]
        let games = owned?["games"] as? [[String: Any]] ?? []
        let recent = (library["recent"] as? [String: Any])?["games"] as? [[String: Any]] ?? []
        // 3 is "public"; anything else hides game details from the API.
        let visibility = library["communityVisibility"] as? Int

        if games.isEmpty {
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
private final class SteamSignInPresenter: NSObject, ASWebAuthenticationPresentationContextProviding {
    var session: ASWebAuthenticationSession?
    func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor {
        ASPresentationAnchor()
    }
}
