import AuthenticationServices
import Foundation

/// **Twitch — the Games branch's second source** (owner, 2026-11-28).
///
/// An official API, so it connects like Steam rather than like Netflix: Twitch's
/// own consent screen in the system sheet, asking only to read the person's
/// follows, and **no password anywhere in Written**. The `twitch` edge function
/// holds the client secret, exchanges the approval for a token, and returns it
/// only as an encrypted five-minute ticket; redeeming the ticket reads the
/// follows and **revokes the token at once**. Nothing is kept on either side;
/// a connection is a snapshot.
///
/// What it gives the Games branch: every followed channel and what it streams
/// — the games and categories somebody watches. Twitch exposes no watch history
/// to apps.
struct TwitchDistiller {
    enum TwitchError: LocalizedError {
        case cancelled
        case notConfigured
        case noFollows
        case failed(String)

        var errorDescription: String? {
            switch self {
            case .cancelled: return "Twitch sign-in was cancelled."
            case .notConfigured: return "Twitch isn't set up on our side yet."
            case .noFollows: return "That Twitch account doesn't follow any channels yet."
            case .failed(let message): return message
            }
        }
    }

    private static var functionURL: URL {
        AppConfig.supabaseURL.appendingPathComponent("functions/v1/twitch")
    }

    @MainActor
    func distill() async throws -> [DistilledRecord] {
        let ticket = try await signIn()
        let body = try await redeem(ticket)
        return try Self.records(from: body, collectedAt: Date())
    }

    @MainActor
    private func signIn() async throws -> String {
        var start = URLComponents(url: Self.functionURL, resolvingAgainstBaseURL: false)!
        start.queryItems = [URLQueryItem(name: "mode", value: "start")]
        let presenter = TwitchSignInPresenter()
        let callback: URL = try await withCheckedThrowingContinuation { continuation in
            let session = ASWebAuthenticationSession(url: start.url!, callbackURLScheme: "written-twitch") { url, error in
                presenter.session = nil
                if let url {
                    continuation.resume(returning: url)
                } else if let error = error as? ASWebAuthenticationSessionError, error.code == .canceledLogin {
                    continuation.resume(throwing: TwitchError.cancelled)
                } else {
                    continuation.resume(throwing: error ?? TwitchError.failed("Twitch didn't answer."))
                }
            }
            session.presentationContextProvider = presenter
            session.prefersEphemeralWebBrowserSession = false
            presenter.session = session
            session.start()
        }
        let items = URLComponents(url: callback, resolvingAgainstBaseURL: false)?.queryItems ?? []
        func value(_ name: String) -> String? { items.first { $0.name == name }?.value }
        switch value("error") {
        case "cancelled": throw TwitchError.cancelled
        case "not_configured": throw TwitchError.notConfigured
        case .some: throw TwitchError.failed("Twitch couldn't confirm that sign-in. Please try again.")
        case .none: break
        }
        guard let ticket = value("ticket") else { throw TwitchError.failed("Twitch didn't answer.") }
        return ticket
    }

    private func redeem(_ ticket: String) async throws -> [String: Any] {
        guard let token = await SupabaseAuth.shared.validAccessToken() else {
            throw TwitchError.failed("Sign in to Written first.")
        }
        var request = URLRequest(url: Self.functionURL)
        request.httpMethod = "POST"
        request.setValue(AppConfig.supabaseAnonKey, forHTTPHeaderField: "apikey")
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONSerialization.data(withJSONObject: ["ticket": ticket])
        let (data, response) = try await URLSession.shared.data(for: request)
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        let body = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
        guard (200..<300).contains(status) else {
            if body["error"] as? String == "not_configured" { throw TwitchError.notConfigured }
            throw TwitchError.failed("Couldn't reach Twitch (\(status)). Please try again.")
        }
        return body
    }

    private static let month: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM"
        return f
    }()

    static func records(from body: [String: Any], collectedAt: Date) throws -> [DistilledRecord] {
        let follows = body["follows"] as? [[String: Any]] ?? []
        guard !follows.isEmpty else { throw TwitchError.noFollows }
        var channels: [String: [String: Any]] = [:]
        for channel in body["channels"] as? [[String: Any]] ?? [] {
            if let id = channel["broadcaster_id"] as? String { channels[id] = channel }
        }
        let live = Set((body["live"] as? [[String: Any]] ?? []).compactMap { $0["user_id"] as? String })
        let iso = ISO8601DateFormatter()

        var records: [DistilledRecord] = []
        if let user = body["user"] as? [String: Any] {
            records.append(DistilledRecord(
                source: "twitch", dataType: "profile", itemID: user["id"] as? String ?? "me",
                name: user["display_name"] as? String ?? "Twitch profile", creator: "",
                detail: "\(follows.count) followed channel\(follows.count == 1 ? "" : "s")",
                extra: ExtraFields.make(user, skipping: ["display_name", "email", "profile_image_url", "offline_image_url"]),
                collectedAt: collectedAt))
        }

        var games: [String: Int] = [:]
        for follow in follows {
            let id = follow["broadcaster_id"] as? String ?? ""
            let channel = channels[id] ?? [:]
            let game = channel["game_name"] as? String ?? ""
            if !game.isEmpty { games[game, default: 0] += 1 }
            var fields = follow
            for (k, v) in channel { fields["channel_\(k)"] = v }
            fields["live"] = live.contains(id)
            let since = (follow["followed_at"] as? String).flatMap { iso.date(from: $0) }
            records.append(DistilledRecord(
                source: "twitch", dataType: "followed_channel", itemID: id,
                name: follow["broadcaster_name"] as? String ?? channel["broadcaster_name"] as? String ?? "Channel",
                creator: game,
                detail: since.map { "Followed since \(month.string(from: $0))" } ?? "Followed",
                extra: ExtraFields.make(fields, skipping: ["broadcaster_name"]),
                collectedAt: collectedAt))
        }
        // The games those channels stream, by how many of them stream each.
        for (game, count) in games.sorted(by: { $0.key < $1.key }) {
            records.append(DistilledRecord(
                source: "twitch", dataType: "followed_game", itemID: game, name: game, creator: "",
                detail: "\(count) followed channel\(count == 1 ? "" : "s")",
                extra: "channels=\(count)", collectedAt: collectedAt))
        }
        return records
    }
}

private final class TwitchSignInPresenter: NSObject, ASWebAuthenticationPresentationContextProviding {
    var session: ASWebAuthenticationSession?
    func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor {
        ASPresentationAnchor()
    }
}
