import Foundation

/// swiftc Written/Models/DistilledRecord.swift Written/Services/AppleMusicImport.swift tools/test_apple_music_import.swift -o /tmp/test-apple-music-import
@main
enum TestAppleMusicImport {
    static func main() async {
        let denied = await run(.subscribed, authorized: false)
        checkEmpty(denied, messageContains: "access was not granted")

        let noPlan = await run(.authorizedNoSubscription)
        checkEmpty(noPlan, messageContains: "No active Apple Music subscription")
        let localOnly = await run(.authorizedNoSubscription, library: [localSong])
        precondition(localOnly.status == .done(count: 1))
        precondition(localOnly.batches.map(\.source) == ["music_library"])
        precondition(localOnly.batches[0].records == [localSong])

        let unknown = await run(.unknown)
        checkEmpty(unknown, messageContains: "Couldn't check")
        let unverified = await run(.unknown, library: [localSong])
        precondition(unverified.status == .partial(count: 1, missing: ["Apple Music subscription"]))
        precondition(unverified.batches.map(\.source) == ["music_library"])

        let empty = await run(.subscribed)
        checkEmpty(empty, messageContains: "No music found")
        let failed = await run(.subscribed, missing: ["library_song", "rating"])
        checkEmpty(failed, messageContains: "Couldn't read")
        let partial = await run(.subscribed, missing: ["library_song"], library: [localSong])
        precondition(partial.status == .partial(count: 1, missing: ["library_song"]))
        precondition(partial.batches.map(\.source) == ["music_library"])

        let cloudOnly = await run(.subscribed, cloud: [cloudSong])
        precondition(cloudOnly.status == .done(count: 1))
        precondition(cloudOnly.batches.map(\.source) == ["apple_music"])
        precondition(cloudOnly.batches[0].records.map(\.dataType) == ["library_song", "apple_music_subscription"])
        let both = await run(.subscribed, cloud: [cloudSong], missing: ["rating"], library: [localSong])
        precondition(both.status == .partial(count: 2, missing: ["rating"]))
        precondition(both.batches.map(\.source) == ["apple_music", "music_library"])
        precondition(both.batches[0].missing == ["rating"] && both.batches[1].missing.isEmpty)
        print("All 10 Apple Music import scenarios passed")
    }

    private static func run(
        _ plan: AppleMusicImport.Subscription, authorized: Bool = true,
        cloud: [DistilledRecord] = [], missing: [String] = [], library: [DistilledRecord] = []
    ) async -> AppleMusicImport {
        var calls: [String] = []
        let result = await AppleMusicImport.run(
            authorize: { calls.append("permission"); return authorized },
            subscription: { calls.append("subscription"); return plan },
            readCloud: { calls.append("cloud"); return (cloud, missing) },
            readLibrary: { calls.append("library"); return library }
        )
        var expected = ["permission"]
        if authorized {
            expected.append("subscription")
            if plan == .subscribed { expected.append("cloud") }
            expected.append("library")
        }
        precondition(calls == expected, "Unexpected access order \(calls)")
        return result
    }

    private static func checkEmpty(_ result: AppleMusicImport, messageContains text: String) {
        precondition(result.batches.isEmpty)
        guard case .failed(let message) = result.status else { preconditionFailure("False connection") }
        precondition(message.contains(text))
    }

    private static let cloudSong = song("apple_music")
    private static let localSong = song("music_library")
    private static func song(_ source: String) -> DistilledRecord {
        DistilledRecord(source: source, dataType: "library_song", itemID: source, name: "Fixture",
                        creator: "", detail: "", extra: "", collectedAt: Date(timeIntervalSince1970: 0))
    }
}
