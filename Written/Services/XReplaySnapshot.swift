import Foundation

struct XReplaySnapshot: Codable, Sendable {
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

        var pageSize: Int { self == .following ? 1_000 : 100 }

        func url(userID: String, cursor: String?, compact: Bool = false) -> URL? {
            guard XReplaySnapshot.isXID(userID) else { return nil }
            guard var components = URLComponents(string: "https://api.x.com/2/users/\(userID)/\(suffix)") else { return nil }
            var query = [URLQueryItem(name: "max_results", value: String(pageSize))]
            if let cursor { query.append(URLQueryItem(name: "pagination_token", value: cursor)) }
            if self == .following {
                query.append(URLQueryItem(name: "user.fields", value: compact
                    ? "description,protected" : "created_at,description,entities,protected,public_metrics,url,verified,withheld"))
            } else {
                let core = "text,created_at,author_id,lang,referenced_tweets,in_reply_to_user_id"
                let metadata = "attachments,conversation_id,edit_history_tweet_ids,entities,note_tweet,public_metrics,withheld"
                query.append(URLQueryItem(name: "tweet.fields", value: compact ? core : core + "," + metadata))
            }
            // Treat the pagination token as opaque, including literal plus signs.
            components.queryItems = query
            components.percentEncodedQuery = components.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
            return components.url
        }
    }

    struct Page: Codable, Sendable {
        let endpoint: Endpoint
        let number: Int
        let count: Int
        let nextCursor: String?
        let hasErrors: Bool
        let body: String

        init(endpoint: Endpoint, number: Int, data: Data) throws {
            let decoded = try JSONDecoder().decode(ListResponse.self, from: data)
            let rows = decoded.data ?? []
            let hasErrors = decoded.errors?.isEmpty == false
            guard let body = String(data: data, encoding: .utf8), Data(body.utf8) == data,
                  rows.allSatisfy({ XReplaySnapshot.isXID($0.id) }),
                  decoded.data != nil || decoded.meta?.result_count == 0 || hasErrors else {
                throw Failure.invalidResponse
            }
            self.endpoint = endpoint
            self.number = number
            self.count = rows.count
            self.nextCursor = decoded.meta?.next_token.flatMap { $0.isEmpty ? nil : $0 }
            self.hasErrors = hasErrors
            self.body = body
        }
    }

    struct Outcome: Codable, Sendable {
        let endpoint: Endpoint
        var pages = 0
        var items = 0
        var reasons: [String] = []

        mutating func addReason(_ reason: String) {
            if !reasons.contains(reason) { reasons.append(reason) }
        }
    }

    struct Report: Codable, Sendable {
        let outcomes: [Outcome]
        var count: Int { outcomes.reduce(0) { $0 + $1.items } }
        var shortfalls: [Outcome] { outcomes.filter { !$0.reasons.isEmpty } }
    }

    struct Entry: Codable, Sendable {
        let capture: XReplaySnapshot
        let page: Page?
        let report: Report?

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
    }

    struct Account: Decodable {
        let id: String
        let username: String
    }

    struct Identity: Decodable { let data: Account }

    enum Failure: Error, LocalizedError {
        case invalidResponse
        case repeatedCursor
        case accountChanged
        case unavailable
        case archiveInterrupted
        case http(Int)

        var errorDescription: String? {
            switch self {
            case .invalidResponse: return "X sent an unreadable response."
            case .repeatedCursor: return "X repeated a pagination token."
            case .accountChanged: return "The Written account changed during the X import."
            case .unavailable: return "X archives are unavailable for this build."
            case .archiveInterrupted: return "The X archive stopped accepting this import."
            case .http(402): return "X credits are unavailable. Try again after checking the API balance."
            case .http(429): return "X is rate limiting reads. Try again later."
            case .http(let code): return "X returned HTTP \(code)."
            }
        }

        var stopsImport: Bool {
            switch self {
            case .unavailable, .http(401), .http(402), .http(429): return true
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

    func expires(at time: Date) -> Bool { time.timeIntervalSince(capturedAt) >= Self.lifetime }

    static func isXID(_ value: String) -> Bool {
        !value.isEmpty && value.utf8.count <= 25 && value.utf8.allSatisfy { (48...57).contains($0) }
    }

    private struct ListResponse: Decodable {
        struct Meta: Decodable {
            let next_token: String?
            let result_count: Int?
        }
        struct Item: Decodable { let id: String }
        struct Problem: Decodable {}
        let data: [Item]?
        let meta: Meta?
        let errors: [Problem]?
    }

    struct Pagination {
        private var seen: Set<String> = []
        private(set) var cursor: String?
        private(set) var pageNumber = 1

        mutating func advance(after page: Page) throws -> Bool {
            guard let next = page.nextCursor else { return false }
            guard seen.insert(next).inserted else { throw Failure.repeatedCursor }
            cursor = next
            pageNumber += 1
            return true
        }
    }
}
