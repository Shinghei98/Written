// swiftc -D DEBUG -D WRITTEN_INTERNAL_RECALL -D WRITTEN_PHONE_TIMING Written/Services/{PhoneCardClock,PersonalityDeck,PendingPersonalityAnswers}.swift tools/test_phone_card_clock.swift -o /tmp/phone-clock && /tmp/phone-clock
import Foundation

@main enum PhoneCardClockChecks {
    @MainActor
    static func main() async throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root) }
        let file = root.appendingPathComponent("clock.jsonl")
        let id = UUID(uuidString: "12345678-1234-4000-8000-123456789abc")!
        let first = "Q1234567890abcdef12345678", second = "Q000000000000000000000002"
        let outbox = PendingPersonalityAnswers(owner: "synthetic-owner", importID: id, root: root)
        func trace() throws -> [[String: Any]] {
            PhoneCardClock.flushForTesting()
            let raw = try String(contentsOf: file, encoding: .utf8)
            for text in [id.uuidString.lowercased(), first, second, outbox.owner, "neutral"] {
                precondition(!raw.contains(text))
            }
            return try raw.split(separator: "\n").map {
                try JSONSerialization.jsonObject(with: Data($0.utf8)) as! [String: Any]
            }
        }

        PhoneCardClock.beginPaste(to: file)
        PhoneCardClock.connected(id)
        PhoneCardClock.appeared(UUID(), first)
        PhoneCardClock.received(id, [second, first])
        PhoneCardClock.received(id, [second, first])
        PhoneCardClock.appeared(id, first)
        PhoneCardClock.appeared(id, first)
        try outbox.stage(first, value: .neutral)
        PhoneCardClock.swiped(id, first, remaining: 1)
        do {
            try await outbox.flush { _, _ in throw URLError(.networkConnectionLost) }
                refused: { _ in preconditionFailure() }
            preconditionFailure()
        } catch is URLError {}
        let pending = try trace()
        precondition(pending.compactMap { $0["event"] as? String } == ["paste", "connected", "final", "visible", "swipe"])
        PhoneCardClock.appeared(id, second)
        try await outbox.flush { _, _ in true } refused: { _ in preconditionFailure() }
        PhoneCardClock.acknowledged(id, first, accepted: true)
        try outbox.stage(second, value: .yes)
        PhoneCardClock.swiped(id, second, remaining: 0)
        try await outbox.flush { _, _ in false } refused: { precondition($0 == second) }
        let rows = try trace()
        let cards = rows.filter { $0["card"] != nil }
        precondition(rows.dropFirst().allSatisfy { $0["run"] as? String == "f9c91f7940e9ca396c856f58c2670e61" })
        precondition(cards.compactMap { $0["event"] as? String } == ["visible", "swipe", "visible", "ack", "swipe", "refused"])
        precondition(cards.compactMap { $0["rank"] as? Int } == [1, 1, 2, 1, 2, 2])
        precondition(cards.compactMap { $0["ids"] as? [Int] } == [[2], [2], [1], [2], [1], [1]])
        for row in cards where row["rank"] as? Int == 1 {
            precondition(row["card"] as? String == "fed4f04fd765d4c558720a87b7310837")
        }
        let times = rows.compactMap { $0["seconds"] as? Double }
        precondition(times.count == rows.count && times == times.sorted())

        let next = UUID()
        PhoneCardClock.beginPaste(to: file)
        PhoneCardClock.connected(next)
        PhoneCardClock.appeared(next, first)
        let restarted = try trace()
        precondition(restarted.count == 3 && restarted.last?["rank"] as? Int == 1)
        precondition(restarted.last?["card"] as? String != cards.first?["card"] as? String)
        PhoneCardClock.adaptive(id, session: "neutral", count: 30, to: file)
        PhoneCardClock.received(id, [second, first])
        PhoneCardClock.appeared(id, second)
        PhoneCardClock.swiped(id, second, remaining: 1)
        PhoneCardClock.reordered(id, [first])
        PhoneCardClock.adaptive(id, session: "neutral", count: 1, to: file)
        let adaptive = try trace()
        precondition(adaptive.compactMap { $0["event"] as? String }
                     == ["adaptive", "final", "visible", "swipe", "reordered"])
        precondition(adaptive.first?["remaining"] as? Int == 30)
        precondition(adaptive.last?["ids"] as? [Int] == [2])
        print("Phone exposure order, pending delivery, acknowledgements, privacy and run isolation passed")
    }
}
