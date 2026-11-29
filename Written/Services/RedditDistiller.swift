import AuthenticationServices
import Foundation

/// **Reddit — Media, by its official OAuth Data API** (owner, 2026-11-29).
///
/// Reddit's own consent screen in the system sheet, an "installed app" client
/// (no secret, so nothing to hide in the binary), and **read-only scopes**:
/// `identity mysubreddits history read`. What it gives: the subreddits somebody
/// joined, what they upvoted, downvoted and saved, and what they posted and
/// commented — titles, subreddits and the communities' descriptions.
///
/// - **A snapshot, like Twitch.** `duration=temporary` asks for no refresh
///   token, and the access token is revoked the moment the reading is done:
///   nothing kept on either side. Reconnecting refreshes it.
/// - **Legacy path only, and that is Reddit's term, not ours to relax**: its
///   Data API Terms forbid training models on Reddit content without
///   permission, so `reddit` is on the envelope contract's legacy-only list and
///   can never enter `semanticIngestionSources` without failing CI.
/// - **Hidden until registered**: Reddit requires an app registration (and an
///   agreement for commercial use). `Modality.sources` offers the row only once
///   `AppConfig.redditClientID` is real.
/// - Browsing history and passive reading are not in the API; an absence is
///   not a refusal.
struct RedditDistiller {
    enum RedditError: LocalizedError {
        case cancelled
        case denied
        case nothingFound
        case failed(String)

        var errorDescription: String? {
            switch self {
            case .cancelled: return "Reddit sign-in was cancelled."
            case .denied: return "Reddit wasn't given permission. Please try again and allow access."
            case .nothingFound: return "That Reddit account hasn't joined, saved, voted on or posted anything yet."
            case .failed(let message): return message
            }
        }
    }

    static let redirectScheme = "written-reddit"
    static let redirectURI = "\(redirectScheme)://auth"
    private static let scopes = "identity mysubreddits history read"
    /// Reddit requires a descriptive User-Agent on every API call.
    private static let userAgent = "ios:com.written.datingapp:1.0 (Written)"
    /// Pages of 100 per listing; Reddit itself stops listings at ~1,000.
    private static let maxPages = 10

    @MainActor
    func distill() async throws -> [DistilledRecord] {
        let code = try await authorize()
        let token = try await exchange(code)
        defer { Task { await Self.revoke(token) } }
        return try await read(token: token)
    }

    // MARK: OAuth

    @MainActor
    private func authorize() async throws -> String {
        let state = UUID().uuidString
        var url = URLComponents(string: "https://www.reddit.com/api/v1/authorize.compact")!
        url.queryItems = [
            URLQueryItem(name: "client_id", value: AppConfig.redditClientID),
            URLQueryItem(name: "response_type", value: "code"),
            URLQueryItem(name: "state", value: state),
            URLQueryItem(name: "redirect_uri", value: Self.redirectURI),
            URLQueryItem(name: "duration", value: "temporary"),
            URLQueryItem(name: "scope", value: Self.scopes),
        ]
        let presenter = RedditSignInPresenter()
        let callback: URL = try await withCheckedThrowingContinuation { continuation in
            let session = ASWebAuthenticationSession(url: url.url!, callbackURLScheme: Self.redirectScheme) { url, error in
                presenter.session = nil
                if let url { continuation.resume(returning: url) }
                else if let error = error as? ASWebAuthenticationSessionError, error.code == .canceledLogin {
                    continuation.resume(throwing: RedditError.cancelled)
                } else {
                    continuation.resume(throwing: error ?? RedditError.failed("Reddit didn't answer."))
                }
            }
            session.presentationContextProvider = presenter
            session.prefersEphemeralWebBrowserSession = false
            presenter.session = session
            session.start()
        }
        let items = URLComponents(url: callback, resolvingAgainstBaseURL: false)?.queryItems ?? []
        func value(_ name: String) -> String? { items.first { $0.name == name }?.value }
        guard value("state") == state else { throw RedditError.failed("Reddit's answer didn't match the request. Please try again.") }
        if value("error") == "access_denied" { throw RedditError.denied }
        guard let code = value("code") else { throw RedditError.failed("Reddit didn't answer (\(value("error") ?? "no code")).") }
        return code
    }

    /// Installed apps authenticate the token request with the client id and an
    /// empty password, over HTTP Basic — Reddit's rule, not a missing secret.
    private func exchange(_ code: String) async throws -> String {
        var request = URLRequest(url: URL(string: "https://www.reddit.com/api/v1/access_token")!)
        request.httpMethod = "POST"
        request.setValue("Basic " + Data("\(AppConfig.redditClientID):".utf8).base64EncodedString(), forHTTPHeaderField: "Authorization")
        request.setValue("application/x-www-form-urlencoded", forHTTPHeaderField: "Content-Type")
        request.setValue(Self.userAgent, forHTTPHeaderField: "User-Agent")
        var body = URLComponents()
        body.queryItems = [
            URLQueryItem(name: "grant_type", value: "authorization_code"),
            URLQueryItem(name: "code", value: code),
            URLQueryItem(name: "redirect_uri", value: Self.redirectURI),
        ]
        request.httpBody = body.percentEncodedQuery?.data(using: .utf8)
        let (data, response) = try await URLSession.shared.data(for: request)
        let json = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
        guard (response as? HTTPURLResponse)?.statusCode == 200, let token = json["access_token"] as? String else {
            throw RedditError.failed("Reddit refused the sign-in (token, \((response as? HTTPURLResponse)?.statusCode ?? 0)).")
        }
        return token
    }

    private static func revoke(_ token: String) async {
        var request = URLRequest(url: URL(string: "https://www.reddit.com/api/v1/revoke_token")!)
        request.httpMethod = "POST"
        request.setValue("Basic " + Data("\(AppConfig.redditClientID):".utf8).base64EncodedString(), forHTTPHeaderField: "Authorization")
        request.setValue("application/x-www-form-urlencoded", forHTTPHeaderField: "Content-Type")
        request.setValue(userAgent, forHTTPHeaderField: "User-Agent")
        request.httpBody = "token=\(token)&token_type_hint=access_token".data(using: .utf8)
        _ = try? await URLSession.shared.data(for: request)
    }

    // MARK: Reading

    private func get(_ path: String, token: String) async throws -> [String: Any] {
        var request = URLRequest(url: URL(string: "https://oauth.reddit.com\(path)")!)
        request.setValue("bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue(Self.userAgent, forHTTPHeaderField: "User-Agent")
        let (data, response) = try await URLSession.shared.data(for: request)
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard status == 200, let json = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else {
            let endpoint = path.split(separator: "?").first.map(String.init) ?? path
            throw RedditError.failed("Couldn't read Reddit (\(endpoint), \(status)).")
        }
        return json
    }

    /// Every page of a listing, up to `maxPages`.
    private func listing(_ path: String, token: String) async -> [[String: Any]] {
        var out: [[String: Any]] = []
        var after = ""
        for _ in 0..<Self.maxPages {
            let sep = path.contains("?") ? "&" : "?"
            guard let json = try? await get("\(path)\(sep)limit=100&raw_json=1\(after.isEmpty ? "" : "&after=\(after)")", token: token),
                  let data = json["data"] as? [String: Any] else { break }
            let children = (data["children"] as? [[String: Any]] ?? []).compactMap { $0["data"] as? [String: Any] }
            out += children
            guard let next = data["after"] as? String, !next.isEmpty, !children.isEmpty else { break }
            after = next
        }
        return out
    }

    private func read(token: String) async throws -> [DistilledRecord] {
        let me = try await get("/api/v1/me?raw_json=1", token: token)
        guard let name = me["name"] as? String else { throw RedditError.failed("Reddit didn't say who you are.") }
        let user = "/user/\(name)"
        async let subscribed = listing("/subreddits/mine/subscriber", token: token)
        async let upvoted = listing("\(user)/upvoted", token: token)
        async let downvoted = listing("\(user)/downvoted", token: token)
        async let saved = listing("\(user)/saved", token: token)
        async let submitted = listing("\(user)/submitted", token: token)
        async let comments = listing("\(user)/comments", token: token)
        return try Self.records(
            me: me, subscribed: await subscribed, upvoted: await upvoted, downvoted: await downvoted,
            saved: await saved, submitted: await submitted, comments: await comments, collectedAt: Date())
    }

    static func records(me: [String: Any], subscribed: [[String: Any]], upvoted: [[String: Any]],
                        downvoted: [[String: Any]], saved: [[String: Any]], submitted: [[String: Any]],
                        comments: [[String: Any]], collectedAt: Date) throws -> [DistilledRecord] {
        let month = DateFormatter()
        month.locale = Locale(identifier: "en_US_POSIX")
        month.dateFormat = "MMM yyyy"
        func when(_ item: [String: Any]) -> String {
            (item["created_utc"] as? Double).map { month.string(from: Date(timeIntervalSince1970: $0)) } ?? ""
        }
        var records: [DistilledRecord] = []
        // The profile: age of the account and karma, never the username's owner details.
        records.append(DistilledRecord(
            source: "reddit", dataType: "profile", itemID: me["id"] as? String ?? "me",
            name: "Reddit profile", creator: "",
            detail: "\(subscribed.count) communities",
            extra: ExtraFields.make([
                "link_karma": me["link_karma"] ?? "", "comment_karma": me["comment_karma"] ?? "",
                "created": when(me), "over_18_setting": me["over_18"] ?? "",
            ]),
            collectedAt: collectedAt))
        for sub in subscribed {
            guard let name = sub["display_name_prefixed"] as? String ?? sub["display_name"] as? String else { continue }
            records.append(DistilledRecord(
                source: "reddit", dataType: "subscribed_community", itemID: sub["name"] as? String ?? name,
                name: name, creator: "",
                detail: (sub["title"] as? String) ?? "Joined",
                extra: ExtraFields.make([
                    "subscribers": sub["subscribers"] ?? "", "description": (sub["public_description"] as? String ?? "").prefix(500),
                    "nsfw": sub["over18"] ?? false, "category": sub["advertiser_category"] ?? "",
                ]),
                collectedAt: collectedAt))
        }
        func posts(_ list: [[String: Any]], type: String, detail: String) {
            for post in list {
                let isComment = (post["name"] as? String)?.hasPrefix("t1_") == true
                let title = isComment ? (post["link_title"] as? String ?? "Comment") : (post["title"] as? String ?? "Post")
                records.append(DistilledRecord(
                    source: "reddit", dataType: type, itemID: post["name"] as? String ?? UUID().uuidString,
                    name: title, creator: post["subreddit_name_prefixed"] as? String ?? "",
                    detail: [detail, when(post)].filter { !$0.isEmpty }.joined(separator: " · "),
                    extra: ExtraFields.make([
                        "score": post["score"] ?? "", "kind": isComment ? "comment" : "post",
                        "nsfw": post["over_18"] ?? false, "flair": post["link_flair_text"] ?? "",
                        "domain": post["domain"] ?? "",
                        "text": ((post["selftext"] as? String) ?? (post["body"] as? String) ?? "").prefix(500),
                    ]),
                    collectedAt: collectedAt))
            }
        }
        posts(upvoted, type: "upvoted", detail: "Upvoted")
        posts(downvoted, type: "downvoted", detail: "Downvoted")
        posts(saved, type: "saved", detail: "Saved")
        posts(submitted, type: "submitted", detail: "Posted")
        posts(comments, type: "commented", detail: "Commented")
        guard records.count > 1 else { throw RedditError.nothingFound }
        return records
    }
}

private final class RedditSignInPresenter: NSObject, ASWebAuthenticationPresentationContextProviding {
    var session: ASWebAuthenticationSession?
    func presentationAnchor(for session: ASWebAuthenticationSession) -> ASPresentationAnchor {
        ASPresentationAnchor()
    }
}
