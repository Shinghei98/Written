#if (WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS) || (DEBUG && WRITTEN_STAGING)
import Foundation

enum CampusPhotoPass {
    static let parallelReads = 4
    static let readWindow = Duration.seconds(30)
    // The model timeout starts after the phone freezes its evidence.
    static let responseWindow = Duration.seconds(30)

    static func shuffled<T>(_ items: [T], using rng: inout some RandomNumberGenerator) -> [T] {
        items.shuffled(using: &rng)
    }

    #if !WRITTEN_STAGING
    static func milliseconds(until deadline: ContinuousClock.Instant) -> Int {
        let remaining = min(responseWindow, max(.zero, ContinuousClock.now.duration(to: deadline))).components
        return Int(remaining.seconds * 1000 + remaining.attoseconds / 1_000_000_000_000_000)
    }

    /// Start another read whenever a slot opens. The clock ends the
    /// stream even when an outstanding iCloud callback ignores cancellation.
    static func collect<Output: Sendable>(_ items: [String], until deadline: ContinuousClock.Instant,
                        read: @escaping @Sendable (String) async -> Output?) async throws -> [(String, Output)] {
        try Task.checkCancellation()
        guard !items.isEmpty, Set(items).count == items.count,
              ContinuousClock.now < deadline else { return [] }
        let stream = AsyncStream<(Int, Output)> { sink in
            let timer = Task {
                try await Task.sleep(until: deadline, clock: .continuous)
                sink.finish()
            }
            let producer = Task {
                defer { sink.finish() }
                await withTaskGroup(of: Void.self) { group in
                    for (index, id) in items.enumerated() {
                        if index >= parallelReads { await group.next() }
                        guard !Task.isCancelled, ContinuousClock.now < deadline else { break }
                        group.addTask {
                            guard !Task.isCancelled, ContinuousClock.now < deadline,
                                  let value = await read(id),
                                  !Task.isCancelled, ContinuousClock.now < deadline else { return }
                            sink.yield((index, value))
                        }
                    }
                }
            }
            sink.onTermination = { _ in
                producer.cancel()
                timer.cancel()
            }
        }
        var result = [(Int, Output)]()
        for await row in stream { result.append(row) }
        try Task.checkCancellation()
        return result.sorted { $0.0 < $1.0 }.map { (items[$0.0], $0.1) }
    }
    #endif
}

/// A connection tap permits an invitation only. Match the actual upload receipt
/// before offering questions. Restores and scheduled refreshes have no tap.
struct CampusAnchorQueue {
    private var connecting = [String: String]()
    private var photoSelection: UUID?
    private var photoIDs = [String]()
    private var uploads = [String: CampusAnchor]()
    private(set) var offers: [CampusAnchor] = []

    mutating func connect(_ source: String, owner: String, selection: UUID? = nil, photoIDs: [String] = []) {
        if source == "photos" {
            guard UUID(uuidString: owner) != nil, let selection else { return }
            photoSelection = selection
            self.photoIDs = photoIDs
        } else {
            guard CampusConnectionReview(source: source, owner: owner) != nil else { return }
        }
        connecting[source] = owner
        uploads[source] = nil
        offers.removeAll { $0.connection == source }
    }

    mutating func endConnection(_ source: String, owner: String) {
        if connecting[source] == owner {
            connecting[source] = nil
            if source == "photos" { photoSelection = nil; photoIDs = [] }
        }
    }

    mutating func uploading(_ source: String, owner: String, ticket: UUID, hasRecords: Bool) {
        // Apple Music may save only the device library, or both libraries.
        // Offer just one check, for the first populated batch of that tap.
        let connection = source == "music_library" ? "apple_music" : source
        offers.removeAll { $0.source == source }
        guard connecting[connection] == owner else { return }
        let selection = source == "photos" ? photoSelection : nil
        let ids = source == "photos" ? photoIDs : []
        endConnection(connection, owner: owner)
        guard hasRecords else { return }
        uploads[connection] = CampusAnchor(id: ticket, owner: owner, source: source, connection: connection,
                                          selection: selection, photoIDs: ids)
    }

    mutating func finished(_ ticket: UUID, owner: String, source: String, saved: Bool) {
        guard let offer = uploads.values.first(where: { $0.id == ticket }),
              offer.owner == owner, offer.source == source else { return }
        uploads[offer.connection] = nil
        if saved { offers.insert(offer, at: 0) }
    }

    mutating func dismiss(_ offer: CampusAnchor) {
        offers.removeAll { $0 == offer }
    }
}

struct CampusAnchor: Identifiable, Equatable {
    let id: UUID
    let owner: String
    let source: String
    let connection: String
    let selection: UUID?
    let photoIDs: [String]
}
#endif

// The offline walkthrough only shares the queue, ticket and sample rules.
#if WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS && !WRITTEN_STAGING
extension CampusAnchor {
    static let policy = "campus-anchors-us-v1"
    static let photoPolicy = "campus-photo-anchors-us-v2"

    enum Action: Equatable {
        case request, status, stop
        case answer(UUID, String, PersonalityAnswer)
    }

    enum Result: Equatable {
        case waiting, complete, unavailable, revoked, timedOut
        case ready(UUID, PersonalityQuestion)

        static func decode(_ rows: [[String: Any]]) throws -> Self {
            guard rows.count == 1, let row = rows[0]["value"] as? [String: Any],
                  let state = row["state"] as? String else { throw URLError(.badServerResponse) }
            switch state {
            case "queued", "running": return .waiting
            case "complete": return .complete
            case "revoked": return .revoked
            case "held", "denied", "unavailable", "expired": return .unavailable
            case "ready":
                guard let rawID = row["run_id"] as? String, let run = UUID(uuidString: rawID),
                      let id = row["id"] as? String, id.wholeMatch(of: #/[A-Za-z0-9_-]{1,64}/#) != nil,
                      let text = row["question"] as? String,
                      !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                else { throw URLError(.badServerResponse) }
                return .ready(run, PersonalityQuestion(id: id, text: text, position: 1))
            default: throw URLError(.badServerResponse)
            }
        }
    }

    func requestPhotos(_ sample: [[String]], until deadline: ContinuousClock.Instant) async throws -> Result {
        guard !Task.isCancelled, AccountScope.current == owner, source == "photos",
              let selection else { throw CancellationError() }
        guard !sample.isEmpty else { return .complete }
        // Each completed image votes at most once per label. Send only
        // the tally, so repeated observations do not grow the request.
        guard sample.count <= photoIDs.count else { throw URLError(.badURL) }
        var counts = [String: Int]()
        for labels in sample {
            guard (1...4).contains(labels.count), Set(labels).count == labels.count else { throw URLError(.badURL) }
            for label in labels {
                guard label.wholeMatch(of: #/[a-z][a-z0-9_]{0,63}/#) != nil else { throw URLError(.badURL) }
                counts[label, default: 0] += 1
            }
        }
        let tally: [String: Any] = ["images": sample.count, "counts": counts]
        let remaining = CampusPhotoPass.milliseconds(until: deadline)
        guard remaining > 0 else { return .timedOut }
        let rows = try await PostgREST.callFunction("request_campus_photo_anchors", arguments: [
            "p_selection": selection.uuidString.lowercased(), "p_sample": tally,
            "p_remaining_ms": remaining, "p_policy": Self.photoPolicy
        ], expectedOwner: owner)
        guard !Task.isCancelled, AccountScope.current == owner else { throw CancellationError() }
        guard ContinuousClock.now < deadline else { return .timedOut }
        return try Result.decode(rows)
    }

    /// Only the opaque current card travels back. Sol's other inferences
    /// and the server's ranking never enter the app.
    func call(_ action: Action) async throws -> Result {
        guard !Task.isCancelled, AccountScope.current == owner else { throw CancellationError() }
        var arguments: [String: Any] = ["p_source": source]
        let rpc: String
        switch action {
        case .request:
            guard source != "photos" else { return .unavailable }
            rpc = "request_campus_anchors"
            arguments["p_policy"] = Self.policy
        case .status: rpc = "campus_anchors_status"
        case .stop: rpc = "revoke_campus_anchors"
        case let .answer(run, id, answer):
            rpc = "answer_campus_anchor"
            arguments = ["p_run_id": run.uuidString.lowercased(), "p_id": id,
                         "p_answer": answer == .neutral ? "skip" : answer.rawValue]
        }
        let rows = try await PostgREST.callFunction(rpc, arguments: arguments, expectedOwner: owner)
        guard !Task.isCancelled, AccountScope.current == owner else { throw CancellationError() }
        return try Result.decode(rows)
    }
}

/// Scope the list and each retraction to the account that read the row.
/// No correction text or identifiers are cached on disk.
struct CampusCorrection: Identifiable, Equatable {
    static let notice = "When you choose False, Written saves that exact statement as a private correction for future profiles. You can review or remove it in Memories → Corrections."

    let id: UUID
    let question: String
    let source: String
    private let owner: String

    var sourceLabel: String {
        switch source {
        case "global": return "Full profile"
        case "music_library": return "Music library"
        default: return Modality.displayName(forSource: source)
        }
    }

    static func list(owner: String) async throws -> [Self] {
        guard !Task.isCancelled, UUID(uuidString: owner) != nil, AccountScope.current == owner
        else { throw CancellationError() }
        let rows = try await PostgREST.callFunction("campus_corrections", arguments: [:], expectedOwner: owner)
        guard !Task.isCancelled, AccountScope.current == owner else { throw CancellationError() }
        var seen = Set<UUID>()
        return try rows.map { row in
            guard let rawID = row["id"] as? String, let id = UUID(uuidString: rawID), seen.insert(id).inserted,
                  let source = row["source"] as? String,
                  source == "global" || CampusConnectionReview.details[source] != nil,
                  let text = row["question"] as? String, text.count <= 300,
                  !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            else { throw URLError(.badServerResponse) }
            return Self(id: id, question: text, source: source, owner: owner)
        }
    }

    func retract() async throws {
        guard !Task.isCancelled, AccountScope.current == owner else { throw CancellationError() }
        let rows = try await PostgREST.callFunction("retract_campus_correction",
            arguments: ["p_id": id.uuidString.lowercased()], expectedOwner: owner)
        guard !Task.isCancelled, AccountScope.current == owner else { throw CancellationError() }
        guard rows.count == 1, rows[0]["value"] as? Bool == true else { throw URLError(.badServerResponse) }
    }
}
#endif
