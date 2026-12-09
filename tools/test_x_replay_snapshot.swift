import Foundation

@main
struct XReplaySnapshotChecks {
    static func main() throws {
        for endpoint in XReplaySnapshot.Endpoint.allCases {
            let expectedSize = endpoint == .following ? "1000" : "100"
            let cursor = "opaque+/=token"
            let url = URLComponents(
                url: endpoint.url(userID: "7", cursor: cursor)!, resolvingAgainstBaseURL: false
            )!
            precondition(url.host == "api.x.com" && url.path == "/2/users/7/\(endpoint.suffix)")
            precondition(url.queryItems?.first(where: { $0.name == "max_results" })?.value == expectedSize)
            precondition(url.queryItems?.first(where: { $0.name == "pagination_token" })?.value == cursor)
            precondition(url.percentEncodedQuery?.contains("opaque%2B") == true)
            precondition(url.queryItems?.contains(where: { $0.name == "exclude" }) == false)
            precondition(endpoint.url(userID: "../me", cursor: nil) == nil)

            var pagination = XReplaySnapshot.Pagination()
            var total = 0
            for (index, size) in [100, 100, 30].enumerated() {
                let rows = (1...size).map { #"{"id":"\#($0)","text":"城市徒步"}"# }.joined(separator: ",")
                let token = index < 2 ? #""next_token":"cursor\#(index + 1)","# : ""
                let raw = #"{"data":[\#(rows)],"meta":{\#(token)"result_count":\#(size)}}"#
                let page = try XReplaySnapshot.Page(endpoint: endpoint, number: pagination.pageNumber, data: Data(raw.utf8))
                precondition(page.number == index + 1 && page.count == size && page.body == raw)
                let hasNextPage = try pagination.advance(after: page)
                precondition(hasNextPage == (index < 2))
                total += page.count
            }
            precondition(total == 230)
        }

        let raw = #"{"data":[{"id":"21","text":"城市徒步; trail=long","author_id":"7","referenced_tweets":[{"type":"replied_to","id":"19"}]},{"id":"22","text":"Trail maps","author_id":"7","note_tweet":{"text":"The full article."}}],"meta":{"next_token":"cursor","result_count":2}}"#
        let authored = try XReplaySnapshot.Page(endpoint: .authored, number: 1, data: Data(raw.utf8))
        let empty = try XReplaySnapshot.Page(endpoint: .bookmarks, number: 1, data: Data(#"{"meta":{"result_count":0}}"#.utf8))
        let partial = try XReplaySnapshot.Page(
            endpoint: .likes, number: 1,
            data: Data(#"{"errors":[{"type":"https://api.x.com/2/problems/resource-not-found"}]}"#.utf8)
        )
        precondition(empty.count == 0 && empty.nextCursor == nil && !empty.hasErrors)
        precondition(partial.count == 0 && partial.hasErrors)

        var pagination = XReplaySnapshot.Pagination()
        _ = try pagination.advance(after: authored)
        do {
            _ = try pagination.advance(after: authored)
            preconditionFailure("Repeated cursor accepted")
        } catch XReplaySnapshot.Failure.repeatedCursor {}

        let timestamp = Date(timeIntervalSince1970: 1_800_000_000)
        let capture = XReplaySnapshot(runID: UUID(), capturedAt: timestamp, accountID: "7", username: "tester")
        let entry = XReplaySnapshot.Entry(capture: capture, page: authored, report: nil)
        let restored = try XReplaySnapshot.Entry.decode(entry.encode())
        precondition(restored.capture.runID == capture.runID && restored.page?.body == raw)
        precondition(!restored.capture.expires(at: timestamp.addingTimeInterval(23 * 3600 - 1)))
        precondition(restored.capture.expires(at: timestamp.addingTimeInterval(23 * 3600)))
        print("X pagination, raw body preservation, partial and empty responses, and expiry checks passed")
    }
}
