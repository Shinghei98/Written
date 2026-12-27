#if WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS
import Foundation

/// A connection tap permits an invitation only. Match the actual upload receipt
/// before offering questions. Restores and scheduled refreshes have no tap.
struct CampusAnchorQueue {
    private var connecting = [String: String]()
    private var uploads = [String: CampusAnchor]()
    private(set) var offers: [CampusAnchor] = []

    mutating func connect(_ source: String, owner: String) {
        guard CampusConnectionReview(source: source, owner: owner) != nil else { return }
        connecting[source] = owner
        uploads[source] = nil
        offers.removeAll { $0.connection == source }
    }

    mutating func endConnection(_ source: String, owner: String) {
        if connecting[source] == owner { connecting[source] = nil }
    }

    mutating func uploading(_ source: String, owner: String, ticket: UUID, hasRecords: Bool) {
        // Apple Music may save only the device library, or both libraries.
        // Offer just one check, for the first populated batch of that tap.
        let connection = source == "music_library" ? "apple_music" : source
        offers.removeAll { $0.source == source }
        guard connecting[connection] == owner else { return }
        connecting[connection] = nil
        guard hasRecords else { return }
        uploads[connection] = CampusAnchor(id: ticket, owner: owner, source: source, connection: connection)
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
    static let policy = "campus-anchors-us-v1"
    let id: UUID
    let owner: String
    let source: String
    let connection: String

    enum Action: Equatable {
        case request, status, stop
        case answer(UUID, String, PersonalityAnswer)
    }

    enum Result: Equatable {
        case waiting, complete, unavailable, revoked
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

    /// Only the opaque current card travels back. Sol's other inferences
    /// and the server's ranking never enter the app.
    func call(_ action: Action) async throws -> Result {
        guard !Task.isCancelled, AccountScope.current == owner else { throw CancellationError() }
        var arguments: [String: Any] = ["p_source": source]
        let rpc: String
        switch action {
        case .request:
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
    static let notice = "When you choose False, Written saves that exact statement as a private correction for future profiles. You can review or remove it in Grow → Corrections."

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
