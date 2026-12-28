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
    private struct Seeded: RandomNumberGenerator {
        var seed: UInt64 = 117
        mutating func next() -> UInt64 {
            seed = seed &* 6364136223846793005 &+ 1442695040888963407
            return seed
        }
    }

    private static func testPhotos(owner: String) async throws {
        var rng = Seeded()
        let ids = (0..<5000).map { "photo-\($0)" }
        let draw = CampusPhotos.Draw(ids, using: &rng)!
        let first = draw.sample.identifiers
        let all = draw.extended!
        precondition(first.count == 50 && Set(first).count == 50)
        precondition(Set(all.identifiers) == Set(ids) && all.identifiers.count == 5000)
        precondition(first == all.quickIDs && first == Array(all.identifiers.prefix(50)))
        precondition(CampusPhotos(ids) == nil && CampusPhotos.Draw([], using: &rng) == nil)
        precondition(CampusPhotos.Draw(["a", "a"], using: &rng) == nil)
        // A short deadline can stop even a small library after a few reads.
        // Exercise the first reads too, with newest-first inputs.
        var smallRng = Seeded()
        for size in [1, 24, 25, 32, 49, 50, 51, 177, 912] {
            let limited = Array(ids.prefix(size).reversed())
            let small = CampusPhotos.Draw(limited, using: &smallRng)!
            let upload = small.extended ?? small.sample
            precondition(upload.identifiers.count == size && Set(upload.identifiers) == Set(limited))
            precondition(small.sample.identifiers == Array(upload.identifiers.prefix(min(size, 50))))
            precondition((small.extended == nil) == (size <= 50))
            if size > 1 {
                precondition(upload.identifiers.prefix(4) != limited.prefix(4))
            }
            let generation = "selected-v1:" + UUID().uuidString
            upload.save(owner: owner, generation: generation)
            let resumed = CampusPhotos.load(owner: owner, generation: generation)!
            precondition(resumed.identifiers == upload.identifiers)
            let read = try await CampusPhotoPass.collect(resumed.quickIDs, until: .now + .seconds(2)) { [$0] }
            precondition(read.map(\.0) == small.sample.identifiers)
            CampusPhotos.forget(owner: owner)
        }
        // Oldest to newest. Across draws, all ten date bands should have
        // similar representation. A recent-only prefix fails this test.
        var counts = [Int](repeating: 0, count: 10)
        for _ in 0..<100 {
            let chosen = CampusPhotos.Draw(ids, using: &rng)!.sample.identifiers
            for id in chosen { counts[Int(id.dropFirst(6))! / 500] += 1 }
        }
        precondition(counts.allSatisfy { (360...640).contains($0) })
        print("Random 50 from 5,000, ten chronological groups over 100 draws", counts)
        let large = CampusPhotos.Draw((0..<20000).map(String.init), using: &rng)!
        precondition(large.extended!.identifiers.count == 9975)
        precondition(large.sample.identifiers.contains { Int($0)! >= 10000 })
        precondition(large.sample.identifiers == large.extended!.quickIDs)
        precondition(CampusPhotos.backgroundLimit * CampusPhotos.reviewJPEGLimit < 4_294_967_296)
        precondition(CampusPhotoPass.readWindow + CampusPhotoPass.modelReserve == .seconds(30))

        let nonce = UUID(), generation = "selected-v1:" + nonce.uuidString
        defer { CampusPhotos.forget(owner: owner) }
        draw.sample.save(owner: owner, generation: generation)
        precondition(CampusPhotos.load(owner: owner, generation: generation)?.identifiers == first)
        let replacement = "selected-v1:" + UUID().uuidString
        all.save(owner: owner, generation: replacement)
        precondition(CampusPhotos.load(owner: owner, generation: replacement)?.identifiers == all.identifiers)
        precondition(CampusPhotos.load(owner: owner, generation: generation) == nil)
        precondition(CampusPhotos.load(owner: UUID().uuidString, generation: replacement) == nil)
        let attempted = try await CampusPhotoPass.collect(all.quickIDs, until: .now + .seconds(2)) { [$0] }
        precondition(attempted.map(\.0) == first)
        let expired = try await CampusPhotoPass.collect(first, until: .now) { _ in
            fatalError("Read began after deadline")
        }
        precondition(expired.isEmpty)
        let start = ContinuousClock.now
        let completed = try await CampusPhotoPass.collect(first, until: start + .milliseconds(200)) { id in
            if id == first[0] {
                await withCheckedContinuation { callback in
                    DispatchQueue.global().asyncAfter(deadline: .now() + 2) { callback.resume() }
                }
                return ["late"]
            }
            if id == first[1] { return nil }
            return ["chess_set"]
        }
        precondition(start.duration(to: .now) < .seconds(1))
        precondition(completed.map(\.0) == Array(first.dropFirst(2)))

        var queue = CampusAnchorQueue()
        let ticket = UUID()
        queue.connect("photos", owner: owner, selection: nonce)
        queue.uploading("photos", owner: owner, ticket: ticket, hasRecords: true)
        queue.finished(ticket, owner: owner, source: "photos", saved: true)
        let offer = queue.offers.first!
        let generic = try await offer.call(.request)
        let late = try await offer.requestPhotos([["dog"]], until: .now)
        let empty = try await offer.requestPhotos([], until: .now + .seconds(20))
        precondition(generic == .unavailable && late == .timedOut && empty == .complete)
        for invalid in [[["bad/id"]], [["cat", "cat"]], [[]], Array(repeating: ["dog"], count: 51)] {
            do {
                _ = try await offer.requestPhotos(invalid, until: .now + .seconds(20))
                fatalError("Invalid photo sample")
            } catch is URLError {}
        }
        precondition(PostgREST.calls.isEmpty)
        let accepted = try await offer.requestPhotos(completed.map(\.1), until: .now + .seconds(20))
        precondition(accepted == .waiting && PostgREST.calls == ["request_campus_photo_anchors"])
        let sent = PostgREST.arguments
        precondition(sent.count == 4 && sent["p_selection"] as? String == nonce.uuidString.lowercased())
        precondition(sent["p_sample"] as? [[String]] == Array(repeating: ["chess_set"], count: 48))
        precondition((1...20000).contains(sent["p_remaining_ms"] as! Int))
        precondition(sent["p_policy"] as? String == "campus-photo-anchors-us-v1")
        queue.connect("photos", owner: owner, selection: UUID())
        precondition(queue.offers.isEmpty)
        PostgREST.calls = []
    }

    static func main() async throws {
        let owner = AccountScope.current
        try await testPhotos(owner: owner)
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
