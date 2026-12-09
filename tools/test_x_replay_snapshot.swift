import Foundation

@main
struct XReplaySnapshotChecks {
    static func main() throws {
        let raw = #"{"data":[{"id":"21","text":"城市徒步; trail=long","author_id":"7","referenced_tweets":[{"type":"replied_to","id":"19"}]},{"id":"22","text":"Trail maps","author_id":"7","note_tweet":{"text":"The full article."}}],"meta":{"next_token":"cursor","result_count":2}}"#
        let authored = try XReplaySnapshot.Page(endpoint: .authored, data: Data(raw.utf8))
        precondition(authored.count == 2 && authored.replies == 1 && authored.moreAvailable)
        precondition(authored.body == raw)
        let empty = try XReplaySnapshot.Page(endpoint: .bookmarks, data: Data(#"{"meta":{"result_count":0}}"#.utf8))
        precondition(empty.count == 0 && empty.replies == nil && !empty.moreAvailable)

        for endpoint in XReplaySnapshot.Endpoint.allCases {
            let url = URLComponents(url: endpoint.url(userID: "7")!, resolvingAgainstBaseURL: false)!
            precondition(url.host == "api.x.com" && url.path.hasPrefix("/2/users/7/"))
            precondition(url.queryItems?.first(where: { $0.name == "max_results" })?.value == "15")
            precondition(endpoint.url(userID: "../me") == nil)
        }
        let oversized = Data(("{\"data\":[" + (1...16).map { "{\"id\":\"\($0)\"}" }.joined(separator: ",") + "]}").utf8)
        do {
            _ = try XReplaySnapshot.Page(endpoint: .likes, data: oversized)
            preconditionFailure("Oversized response accepted")
        } catch XReplaySnapshot.Failure.invalidResponse {}

        let capture = Date(timeIntervalSince1970: 1_800_000_000)
        let snapshot = XReplaySnapshot(runID: UUID(), capturedAt: capture, accountID: "7", username: "tester",
                                       pages: [authored, empty], shortfalls: [.init(endpoint: .likes, reason: "HTTP 403")])
        let restored = try XReplaySnapshot.decode(snapshot.encode())
        precondition(restored.runID == snapshot.runID && restored.pages.map(\.body) == [raw, empty.body])
        precondition(restored.shortfalls.first?.endpoint == .likes)
        precondition(!restored.expires(at: capture.addingTimeInterval(23 * 3600 - 1)))
        precondition(restored.expires(at: capture.addingTimeInterval(23 * 3600)))
        print("X snapshot limits, authored/reply metadata, raw body preservation, and expiry checks passed")
    }
}
