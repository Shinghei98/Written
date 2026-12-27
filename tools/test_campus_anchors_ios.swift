import Foundation

enum AccountScope {
    static var current = UUID().uuidString.lowercased()
    static func key(_ name: String) -> String { "\(name).test.\(current)" }
}

enum PostgREST {
    static var calls = [String]()
    static var arguments = [String: Any]()
    static var reply: [String: Any] = ["state": "queued"]
    static var switchAccount = false
    static var corrections: [[String: Any]] = []
    static var retracted = true

    static func callFunction(_ name: String, arguments: [String: Any], expectedOwner: String?) async throws -> [[String: Any]] {
        precondition(expectedOwner == AccountScope.current)
        calls.append(name)
        self.arguments = arguments
        if switchAccount { AccountScope.current = UUID().uuidString.lowercased() }
        if name == "campus_corrections" { return corrections }
        if name == "retract_campus_correction" { return [["value": retracted]] }
        if name == "request_campus_anchor_profile" { return [["state": "queued"]] }
        return [["value": reply]]
    }
}

@main enum CampusAnchorChecks {
    static func main() async throws {
        let owner = AccountScope.current
        var queue = CampusAnchorQueue()
        func save(_ source: String, records: Bool = true, success: Bool = true) {
            let ticket = UUID()
            queue.uploading(source, owner: owner, ticket: ticket, hasRecords: records)
            queue.finished(ticket, owner: owner, source: source, saved: success)
        }
        save("steam") // silent refresh
        queue.connect("steam", owner: owner)
        queue.endConnection("steam", owner: owner)
        save("steam") // cancelled picker
        for source in ["health", "photos", "chatgpt", "user", "location", "twitter", "other"] {
            queue.connect(source, owner: owner)
            save(source)
        }
        queue.connect("steam", owner: owner)
        save("steam", success: false)
        queue.connect("steam", owner: owner)
        save("steam", records: false)
        let stale = UUID()
        queue.connect("steam", owner: owner)
        queue.uploading("steam", owner: owner, ticket: stale, hasRecords: true)
        queue.connect("steam", owner: owner)
        queue.finished(stale, owner: owner, source: "steam", saved: true)
        precondition(queue.offers.isEmpty)
        save("steam")
        let offer = queue.offers.first!
        queue.connect("apple_music", owner: owner)
        save("music_library")
        precondition(queue.offers.map(\.source) == ["music_library", "steam"])
        queue.connect("apple_music", owner: owner)
        save("apple_music")
        save("music_library")
        precondition(queue.offers.map(\.source) == ["apple_music", "steam"])
        queue.dismiss(queue.offers.first!)
        precondition(queue.offers == [offer] && PostgREST.calls.isEmpty)

        let request = try await offer.call(.request)
        precondition(request == .waiting && PostgREST.calls == ["request_campus_anchors"])
        precondition(PostgREST.arguments as? [String: String] == ["p_source": "steam", "p_policy": "campus-anchors-us-v1"])
        let run = UUID()
        PostgREST.reply = ["state": "ready", "run_id": run.uuidString, "id": "a-1", "question": "I play chess."]
        let ready = try await offer.call(.status)
        precondition(ready == .ready(run, .init(id: "a-1", text: "I play chess.", position: 1)))
        precondition(PostgREST.calls.last == "campus_anchors_status" && PostgREST.arguments.count == 1)
        for (answer, expected) in [(PersonalityAnswer.yes, "yes"), (.no, "no"), (.neutral, "skip"), (.favourite, "favourite")] {
            PostgREST.reply = ["state": "complete"]
            let response = try await offer.call(.answer(run, "a-1", answer))
            precondition(response == .complete && PostgREST.calls.last == "answer_campus_anchor")
            precondition(PostgREST.arguments as? [String: String] == [
                "p_run_id": run.uuidString.lowercased(), "p_id": "a-1", "p_answer": expected
            ])
        }
        PostgREST.reply = ["state": "revoked"]
        let stopped = try await offer.call(.stop)
        precondition(stopped == .revoked && PostgREST.calls.last == "revoke_campus_anchors")
        for state in ["expired", "denied", "unavailable", "held"] {
            let result = try CampusAnchor.Result.decode([["value": ["state": state]]])
            precondition(result == .unavailable)
        }
        for bad in ["", "invalid id", String(repeating: "a", count: 65)] {
            let row: [String: Any] = ["state": "ready", "run_id": run.uuidString, "id": bad, "question": "Other"]
            precondition((try? CampusAnchor.Result.decode([["value": row]])) == nil)
        }
        let global = PersonalityImportWindow.Request(owner: owner, importID: UUID(), revision: UUID())
        let scope = CampusProfile.Scope(request: global, connections: [])
        let queued = try await CampusProfile.call(.request, scope: scope, manifest: PhotoManifest.ready([]))
        precondition(queued == .queued && PostgREST.calls.last == "request_campus_anchor_profile")
        precondition(PostgREST.arguments["p_policy"] as? String == "campus-anchors-us-v1")
        precondition(PostgREST.arguments["p_sources"] as? [String] == ["chatgpt"])
        let first = UUID(), second = UUID()
        let statement = "I play chess."
        let sourceRow: [String: Any] = ["id": first.uuidString, "question": statement, "source": "steam"]
        let globalRow: [String: Any] = ["id": second.uuidString, "question": statement, "source": "global"]
        PostgREST.corrections = [sourceRow, globalRow]
        let corrections = try await CampusCorrection.list(owner: owner)
        precondition(PostgREST.calls.last == "campus_corrections" && PostgREST.arguments.isEmpty)
        precondition(corrections.map(\.id) == [first, second] && corrections.map(\.sourceLabel) == ["Steam", "Full profile"])
        precondition(corrections.allSatisfy { $0.question == statement })
        try await corrections[0].retract()
        precondition(PostgREST.calls.last == "retract_campus_correction")
        precondition(PostgREST.arguments as? [String: String] == ["p_id": first.uuidString.lowercased()])
        PostgREST.retracted = false
        do { try await corrections[1].retract(); fatalError("Accepted a failed retraction") } catch is URLError {}
        PostgREST.corrections = [sourceRow, sourceRow]
        do { _ = try await CampusCorrection.list(owner: owner); fatalError("Duplicate IDs") } catch is URLError {}
        PostgREST.corrections = [["id": second.uuidString, "source": "global", "question": "  "]]
        do { _ = try await CampusCorrection.list(owner: owner); fatalError("Empty correction") } catch is URLError {}
        PostgREST.corrections = []
        let emptyList = try await CampusCorrection.list(owner: owner)
        precondition(emptyList.isEmpty)
        PostgREST.switchAccount = true
        PostgREST.corrections = [sourceRow]
        do { _ = try await CampusCorrection.list(owner: owner); fatalError("Read across accounts") } catch is CancellationError {}
        let switched = PostgREST.calls.count
        do { try await corrections[0].retract(); fatalError("Deleted across accounts") } catch is CancellationError {}
        precondition(PostgREST.calls.count == switched)
        AccountScope.current = owner
        PostgREST.retracted = true
        do { try await corrections[0].retract(); fatalError("Late deletion response") } catch is CancellationError {}
        AccountScope.current = owner

        let previous = PostgREST.calls.count
        do { _ = try await offer.call(.status); fatalError("Cross-account read") } catch is CancellationError {}
        do { _ = try await offer.call(.request); fatalError("Cross-account write") } catch is CancellationError {}
        precondition(PostgREST.calls.count == previous + 1)

        var session = PersonalityReviewSession(owner: owner, previousBloom: nil)
        let empty = UUID(), short = UUID()
        session.finishIfReady(owner: owner, importID: empty, playable: 0, departing: false)
        precondition(session.hasBloomed(owner: owner, importID: empty))
        session.startIfReady(owner: owner, importID: short, playable: 1)
        precondition(session.isActive(owner: owner, importID: short))
        session.finishIfReady(owner: owner, importID: short, playable: 0, departing: false)
        session.endPresentation()
        session.startIfReady(owner: owner, importID: short, playable: 1)
        precondition(!session.isActive(owner: owner, importID: short))
        var deck = PersonalityDeck()
        let cards = (1...12).map { PersonalityQuestion(id: String($0), text: "Example", position: $0) }
        deck.receive(cards)
        precondition(deck.rows.count == 8)
        precondition(deck.take(cards[0], answer: .yes))
        deck.receive(cards)
        precondition(deck.rows.count == 7 && deck.rows.last?.position == 8)
        print("PASS: explicit source saves, consent RPCs, swipe semantics, private corrections, owner checks and short global review.")
    }
}
