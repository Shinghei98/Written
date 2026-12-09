import Foundation

/// Walks the cursor chain without losing pages collected before an interruption.
enum YouTubePages {
    struct Page<Item: Decodable>: Decodable {
        let nextPageToken: String?
        let items: [Item]
    }

    enum Failure: Error, LocalizedError {
        case accountChanged
        case interrupted(String)
        case invalidResponse
        case repeatedCursor
        case http(status: Int, reason: String?)

        var errorDescription: String? {
            switch self {
            case .accountChanged: return "The Written account changed during the YouTube import."
            case .interrupted: return "The connection to YouTube was interrupted."
            case .invalidResponse: return "YouTube returned an unreadable page."
            case .repeatedCursor: return "YouTube returned a repeated pagination token."
            case let .http(status, _): return "YouTube refused the request (HTTP \(status))."
            }
        }

        var archiveReason: String {
            switch self {
            case .accountChanged: return "account_changed"
            case .interrupted(let code): return code
            case .invalidResponse: return "invalid_response"
            case .repeatedCursor: return "repeated_cursor"
            case let .http(status, reason): return reason.map { "HTTP \(status): \($0)" } ?? "HTTP \(status)"
            }
        }

        /// Further calls with the same grant or quota cannot make progress.
        var stopsImport: Bool {
            switch self {
            case .accountChanged, .interrupted: return true
            case .invalidResponse, .repeatedCursor: return false
            case let .http(status, reason):
                return status == 401 || status == 429 || status >= 500
                    || ["dailyLimitExceeded", "quotaExceeded", "rateLimitExceeded",
                        "userRateLimitExceeded", "insufficientPermissions"].contains(reason ?? "")
            }
        }
    }

    struct Result<Item> {
        var items: [Item] = []
        var pagesRead = 0
        var failure: Failure?
    }

    private struct ErrorEnvelope: Decodable {
        struct Status: Decodable {
            struct Detail: Decodable { let reason: String? }
            let errors: [Detail]?
        }
        let error: Status?
    }

    static func refusal(status: Int, data: Data) -> Failure {
        let reason = (try? JSONDecoder().decode(ErrorEnvelope.self, from: data))?
            .error?.errors?.first?.reason
        return .http(status: status, reason: reason)
    }

    static func collect<Item: Decodable>(
        _ itemType: Item.Type,
        retainedItemLimit: Int = .max,
        load: (String?) async throws -> Data
    ) async -> Result<Item> {
        var result = Result<Item>()
        var requested: Set<String> = []
        var cursor: String?
        do {
            repeat {
                try Task.checkCancellation()
                let data = try await load(cursor)
                guard let page = try? JSONDecoder().decode(Page<Item>.self, from: data) else {
                    throw Failure.invalidResponse
                }
                let capacity = max(0, retainedItemLimit - result.items.count)
                result.items.append(contentsOf: page.items.prefix(capacity))
                result.pagesRead += 1
                cursor = page.nextPageToken
                if let cursor, !requested.insert(cursor).inserted { throw Failure.repeatedCursor }
            } while cursor != nil
        } catch let failure as Failure {
            result.failure = failure
        } catch {
            let error = error as NSError
            result.failure = .interrupted("\(error.domain):\(error.code)")
        }
        return result
    }
}
