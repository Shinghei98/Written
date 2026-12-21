import Foundation

/// One permission covers both libraries. Only the cloud library needs a subscription.
struct AppleMusicImport {
    static let subscriptionDataType = "apple_music_subscription"

    enum Subscription: String {
        case subscribed
        case authorizedNoSubscription = "authorized_no_subscription"
        case unknown
    }

    typealias Cloud = (records: [DistilledRecord], missing: [String])
    typealias Batch = (source: String, records: [DistilledRecord], missing: [String])
    let batches: [Batch]
    let status: SourceStatus

    static func run(
        authorize: () async -> Bool,
        subscription: () async -> Subscription,
        readCloud: () async -> Cloud,
        readLibrary: () async -> [DistilledRecord]
    ) async -> Self {
        guard await authorize() else {
            return Self(batches: [], status: .failed(message:
                "Apple Music access was not granted. You can enable it in Settings → Written."))
        }

        let state = await subscription()
        var cloud: Cloud = ([], [])
        switch state {
        case .subscribed:
            cloud = await readCloud()
        case .authorizedNoSubscription:
            break
        case .unknown:
            cloud.missing = ["Apple Music subscription"]
        }
        let library = await readLibrary()
        let count = cloud.records.count + library.count
        guard count > 0 else {
            let message: String
            switch state {
            case .authorizedNoSubscription:
                message = "No active Apple Music subscription or saved songs found on this iPhone."
            case .unknown:
                message = "Couldn't check your Apple Music subscription. Try again."
            case .subscribed:
                message = cloud.missing.isEmpty
                    ? "No music found in Apple Music or on this iPhone."
                    : "Couldn't read your Apple Music data. Try again."
            }
            return Self(batches: [], status: .failed(message: message))
        }

        // Saving even an empty batch registers a connection. Account metadata
        // can accompany a real cloud import, but must never count as music.
        var batches: [Batch] = []
        if !cloud.records.isEmpty {
            cloud.records.append(DistilledRecord(
                source: "user", dataType: subscriptionDataType, itemID: subscriptionDataType,
                name: state.rawValue, creator: "", detail: "", extra: "measured=1", collectedAt: Date()
            ))
            batches.append(("apple_music", cloud.records, cloud.missing))
        }
        if !library.isEmpty {
            batches.append(("music_library", library, []))
        }
        let status: SourceStatus = cloud.missing.isEmpty
            ? .done(count: count)
            : .partial(count: count, missing: cloud.missing)
        return Self(batches: batches, status: status)
    }
}
