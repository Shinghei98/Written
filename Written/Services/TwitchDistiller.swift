import AuthenticationServices
import Foundation

/// Reads Twitch through the official OAuth flow. The internal replay pilot
/// saves the original API pages on the server during an authorized import.
struct TwitchDistiller {
    enum TwitchError: LocalizedError {
        case cancelled
        case notConfigured
        case failed(String)

        var errorDescription: String? {
            switch self {
            case .cancelled: return "Twitch sign-in was cancelled."
            case .notConfigured: return "Twitch isn't set up on our side yet."
            case .failed(let message): return message
            }
        }
    }

    private static var functionURL: URL {
        AppConfig.supabaseURL.appendingPathComponent("functions/v1/twitch")
    }

    @MainActor
    func distill(owner: String, archive: Bool) async throws -> [DistilledRecord] {
        let ticket = try await signIn(try await startURL(owner: owner, archive: archive))
        let body = try await Self.request(Self.functionURL, owner: owner, payload: ["ticket": ticket, "archive": archive])
        return Self.records(from: body, collectedAt: Date())
    }

    @MainActor
    private func startURL(owner: String, archive: Bool) async throws -> URL {
        if archive {
            let body = try await Self.request(Self.functionURL, owner: owner, payload: ["mode": "prepare_archive"])
            guard let raw = body["authorization_url"] as? String, let url = URL(string: raw),
                  url.scheme == "https", url.host == "id.twitch.tv" else {
                throw TwitchError.failed("Twitch sign-in is unavailable.")
            }
            return url
        }
        var start = URLComponents(url: Self.functionURL, resolvingAgainstBaseURL: false)!
        start.queryItems = [URLQueryItem(name: "mode", value: "start")]
        return start.url!
    }

    @MainActor
    private func signIn(_ url: URL) async throws -> String {
        try Task.checkCancellation()
        let presenter = TwitchSignInPresenter()
        let callback: URL = try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { continuation in
                let session = ASWebAuthenticationSession(url: url, callbackURLScheme: "written-twitch") { url, error in
                    guard presenter.session != nil else { return }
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
                if !session.start(), presenter.session != nil {
                    presenter.session = nil
                    continuation.resume(throwing: TwitchError.failed("Couldn't open Twitch sign-in."))
                }
            }
        } onCancel: {
            Task { @MainActor in presenter.session?.cancel() }
        }
        try Task.checkCancellation()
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

    static func eraseArchives(owner: String) async throws {
        let url = AppConfig.supabaseURL.appendingPathComponent("rest/v1/rpc/delete_twitch_replay_archives")
        _ = try await request(url, owner: owner, payload: [:])
    }

    private static func request(_ url: URL, owner: String, payload: [String: Any]) async throws -> [String: Any] {
        try Task.checkCancellation()
        guard AccountScope.current == owner,
              let token = await SupabaseAuth.shared.validAccessToken(),
              await SupabaseAuth.shared.userID == owner,
              AccountScope.current == owner else {
            throw TwitchError.failed("Sign in to Written first.")
        }
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.setValue(AppConfig.supabaseAnonKey, forHTTPHeaderField: "apikey")
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONSerialization.data(withJSONObject: payload)
        let (data, response) = try await URLSession.shared.data(for: request)
        try Task.checkCancellation()
        guard AccountScope.current == owner else { throw TwitchError.cancelled }
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        let body = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
        guard (200..<300).contains(status) else {
            switch body["error"] as? String {
            case "not_configured": throw TwitchError.notConfigured
            case "archive_unavailable": throw TwitchError.failed("Twitch replay storage is unavailable.")
            case "archive_partial": throw TwitchError.failed("The Twitch import stopped early. Pages already saved can still be analyzed.")
            default: throw TwitchError.failed("The Twitch request failed (\(status)).")
            }
        }
        return body
    }

    private static let month: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM"
        return f
    }()

    static func records(from body: [String: Any], collectedAt: Date) -> [DistilledRecord] {
        let follows = body["follows"] as? [[String: Any]] ?? []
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

@MainActor
private final class TwitchSignInPresenter: NSObject, ASWebAuthenticationPresentationContextProviding {
    var session: ASWebAuthenticationSession?
    func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor {
        ASPresentationAnchor()
    }
}
