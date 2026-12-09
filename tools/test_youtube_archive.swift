import Foundation

@main
struct YouTubeArchiveChecks {
    struct Item: Decodable, Equatable {
        let id: String
    }

    private static func page(_ id: String, next: String? = nil) -> Data {
        var body: [String: Any] = ["items": [["id": id, "future_field": "留在原文"]]]
        body["nextPageToken"] = next
        return try! JSONSerialization.data(withJSONObject: body)
    }

    static func main() async {
        var received = 0
        let full = await YouTubePages.collect(Item.self) { cursor in
            let index = cursor.flatMap(Int.init) ?? 0
            received += 1
            return page(String(index), next: index < 21 ? String(index + 1) : nil)
        }
        precondition(full.failure == nil && full.pagesRead == 22 && received == 22)
        precondition(full.items.map(\.id) == (0...21).map(String.init))

        let boundedProjection = await YouTubePages.collect(Item.self, retainedItemLimit: 1) { cursor in
            page(cursor ?? "first", next: cursor == nil ? "second" : nil)
        }
        precondition(boundedProjection.pagesRead == 2)
        precondition(boundedProjection.items == [Item(id: "first")])
        precondition(boundedProjection.failure == nil)

        let repeated = await YouTubePages.collect(Item.self) { cursor in
            page(cursor ?? "first", next: "same")
        }
        if case .repeatedCursor? = repeated.failure {} else { preconditionFailure("Repeated cursor was missed") }
        precondition(repeated.pagesRead == 2 && repeated.items.count == 2)

        let quota = await YouTubePages.collect(Item.self) { cursor in
            if cursor == nil { return page("first", next: "second") }
            let error = Data(#"{"error":{"errors":[{"reason":"quotaExceeded"}]}}"#.utf8)
            throw YouTubePages.refusal(status: 403, data: error)
        }
        precondition(quota.items == [Item(id: "first")] && quota.pagesRead == 1)
        precondition(quota.failure?.stopsImport == true)
        precondition(quota.failure?.archiveReason == "HTTP 403: quotaExceeded")

        let malformed = await YouTubePages.collect(Item.self) { _ in Data("{}".utf8) }
        if case .invalidResponse? = malformed.failure {} else { preconditionFailure("Invalid page was missed") }
        precondition(malformed.pagesRead == 0)

        // An older page and manifest still belong to the YouTube replay queue.
        let instant = Date(timeIntervalSince1970: 1_600_000_000.125)
        let key = ReplayArchiveFormat.runKey(source: .youtube, id: UUID(), startedAt: instant)
        let object = ReplayArchiveFormat.pageName(runKey: key, number: 1)
        let manifest = ReplayArchiveFormat.manifestName(runKey: key)
        let legacy = "youtube__videos__1600000000125.json.gz"
        precondition(ReplayArchiveSource(filename: object) == .youtube)
        precondition(ReplayArchiveSource(filename: manifest) == .youtube)
        precondition(ReplayArchiveSource(filename: legacy) == .youtube)
        precondition(ReplayArchiveSource(filename: "apple_music__library__1600000000125.json.gz") == .appleMusic)
        precondition(ReplayArchiveSource(filename: "spotify__tracks__1600000000125.json.gz") == nil)
        precondition(ReplayArchiveFormat.canUpload(legacy, withPending: [legacy]))
        precondition(!ReplayArchiveFormat.canUpload(manifest, withPending: [object, manifest]))
        precondition(ReplayArchiveFormat.canUpload(manifest, withPending: [manifest]))

        print("YouTube pagination and archive checks passed")
    }
}
