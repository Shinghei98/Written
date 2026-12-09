import Foundation

struct XReplaySnapshot: Codable, Sendable {
    static let limit = 15
    static let lifetime: TimeInterval = 23 * 60 * 60

    enum Endpoint: String, Codable, CaseIterable, Sendable {
        case following
        case likes
        case bookmarks
        case authored

        var suffix: String {
            switch self {
            case .following: return "following"
            case .likes: return "liked_tweets"
            case .bookmarks: return "bookmarks"
            case .authored: return "tweets"
            }
        }

        func url(userID: String, compact: Bool = false) -> URL? {
            guard XReplaySnapshot.isXID(userID) else { return nil }
            var components = URLComponents(string: "https://api.x.com/2/users/\(userID)/\(suffix)")
            var query = [URLQueryItem(name: "max_results", value: String(XReplaySnapshot.limit))]
            if self == .following {
                query.append(URLQueryItem(name: "user.fields", value: "description,protected"))
            } else {
                let core = "text,created_at,author_id,lang,referenced_tweets,in_reply_to_user_id"
                query.append(URLQueryItem(name: "tweet.fields", value: compact ? core : core + ",entities,note_tweet"))
                if self == .authored { query.append(URLQueryItem(name: "exclude", value: "retweets")) }
            }
            components?.queryItems = query
            return components?.url
        }
    }

    struct Page: Codable, Sendable {
        let endpoint: Endpoint
        let count: Int
        let moreAvailable: Bool
        let replies: Int?
        let body: String

        init(endpoint: Endpoint, data: Data) throws {
            let decoded = try JSONDecoder().decode(ListResponse.self, from: data)
            let rows = decoded.data ?? []
            guard let body = String(data: data, encoding: .utf8), Data(body.utf8) == data,
                  rows.count <= XReplaySnapshot.limit,
                  rows.allSatisfy({ XReplaySnapshot.isXID($0.id) }),
                  decoded.data != nil || decoded.meta?.result_count == 0 else { throw Failure.invalidResponse }
            self.endpoint = endpoint
            self.count = rows.count
            self.moreAvailable = decoded.meta?.next_token?.isEmpty == false
            self.replies = endpoint == .authored ? rows.filter(\.isReply).count : nil
            self.body = body
        }
    }

    struct Shortfall: Codable, Sendable {
        let endpoint: Endpoint
        let reason: String
    }

    struct Account: Decodable {
        let id: String
        let username: String
    }

    struct Identity: Decodable { let data: Account }

    enum Failure: Error, LocalizedError {
        case invalidResponse
        case accountChanged
        case unavailable
        case http(Int)

        var errorDescription: String? {
            switch self {
            case .invalidResponse: return "X sent an unreadable response."
            case .accountChanged: return "The Written account changed during the X import."
            case .unavailable: return "X archives are unavailable for this build."
            case .http(402): return "X credits are unavailable. Try again after checking the API balance."
            case .http(429): return "X is rate limiting reads. Try again later."
            case .http(let code): return "X returned HTTP \(code)."
            }
        }

        var stopsImport: Bool {
            switch self {
            case .accountChanged, .unavailable, .http(401), .http(402), .http(429): return true
            default: return false
            }
        }

        var archiveCode: String {
            if case .http(let code) = self { return "HTTP \(code)" }
            return String(describing: self)
        }
    }

    let runID: UUID
    let capturedAt: Date
    let accountID: String
    let username: String
    let pages: [Page]
    let shortfalls: [Shortfall]

    func encode() throws -> Data {
        let encoder = JSONEncoder()
        encoder.dateEncodingStrategy = .iso8601
        return try encoder.encode(self)
    }

    static func decode(_ data: Data) throws -> Self {
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .iso8601
        return try decoder.decode(Self.self, from: data)
    }

    func expires(at time: Date) -> Bool { time.timeIntervalSince(capturedAt) >= Self.lifetime }

    static func isXID(_ value: String) -> Bool {
        !value.isEmpty && value.utf8.count <= 25 && value.utf8.allSatisfy { (48...57).contains($0) }
    }

    private struct ListResponse: Decodable {
        struct Meta: Decodable {
            let next_token: String?
            let result_count: Int?
        }
        struct Item: Decodable {
            struct Reference: Decodable { let type: String }
            let id: String
            let referenced_tweets: [Reference]?
            let referenced_posts: [Reference]?
            let in_reply_to_user_id: String?

            var isReply: Bool {
                in_reply_to_user_id != nil
                    || (referenced_posts ?? referenced_tweets ?? []).contains { $0.type == "replied_to" }
            }
        }
        let data: [Item]?
        let meta: Meta?
    }
}
