// Build alongside Written/Services/PersonalityDeck.swift with the internal flag.
// No network or real answers. Optional aggregate ordinal-only trace from evaluate_deck.py.
import Foundation

@main enum TestDeck {
    typealias Row = PersonalityQuestion
    struct Arrival: Decodable { let seconds: Double; let ids: [Int]; let sealed: Bool }
    struct Swipe: Decodable { let seconds: Double; let id: Int }
    struct Replay: Decodable {
        let deliveries: [Arrival]
        let swipes: [Swipe]
        let passed: Bool
        let first_visible_s: Double?
        let deferred_cards: Int
    }
    static func rows(_ ids: [Int]) -> [Row] { ids.enumerated().map { Row(id: String($0.element), text: "?", position: $0.offset + 1) } }

    static func checkMusicOrder() throws {
        typealias Fields = [String: Any]
        func wire(_ n: Int, _ strategy: String = "overlap", _ session: String = "new") -> Fields {
            let area = n == 4 ? "y" : "x"
            let rank: Fields = [
                "id": "interest-\(n)", "session": session, "strategy": strategy,
                "score": [100,99,98,96][n-1], "role": n < 3 ? "performer" : "composer",
                "action": "like", "releases": [n == 4 ? "two" : "one"],
                "genres": [area], "area": area
            ]
            // Token and server order are deliberately unrelated to stable term order.
            return ["id": String(format: "Q%024x", 10-n), "question": "Question \(n)?",
                    "position": 5-n, "music_rank": rank]
        }
        func update(_ row: Fields, _ values: Fields) -> Fields {
            var result = row
            result["music_rank"] = (row["music_rank"] as! Fields).merging(values) { _, value in value }
            return result
        }
        func checkOverlap(_ left: Fields, _ right: Fields, _ expected: Double) throws {
            let pair = try PersonalityQuestion.decode([left, right]).compactMap(\.musicRank)
            precondition(pair[0].overlap(with: pair[1]) == expected)
        }
        try checkOverlap(wire(1), update(wire(2), ["releases": ["two"]]), 0)
        try checkOverlap(wire(1), wire(2), 0.5)
        try checkOverlap(wire(1), update(wire(2), ["genres": ["y"], "area": "y"]), 0.5)
        try checkOverlap(update(wire(1), ["releases": ["one", "two"]]),
                         update(wire(2), ["releases": ["two", "three"]]), 0.5 / 3)
        try checkOverlap(update(wire(1), ["releases": []]), update(wire(2), ["releases": []]), 0)
        try checkOverlap(wire(1), wire(3), 0)
        try checkOverlap(update(wire(1), ["role": "unknown"]), update(wire(2), ["role": "unknown"]), 0)
        let source = (1...4).map { wire($0) }
        // With disjoint releases, positive genre feedback can lift a
        // slightly lower-scoring card above one in a different style.
        var feedback = PersonalityDeck()
        feedback.receive(try PersonalityQuestion.decode([
            source[0], update(source[1], ["score": 95, "releases": ["two"]]),
            update(source[3], ["role": "performer"])
        ]))
        precondition(feedback.next(ifAnswer: .yes)?.musicRank?.id == "interest-2")
        let batch = try PersonalityQuestion.decode(source)
        for (answer, expected) in [(PersonalityAnswer.yes, 3), (.favourite, 3), (.no, 3), (.neutral, 4)] {
            var deck = PersonalityDeck()
            deck.receive(batch)
            let current = deck.rows.first!
            precondition(current.id == source[0]["id"] as? String)
            let next = deck.next(ifAnswer: answer)!
            precondition(next.id == source[expected - 1]["id"] as? String)
            precondition(deck.rows.first == current)
            precondition(deck.take(current, answer: answer))
            precondition(deck.rows.first == next)
            let order = deck.rows.map(\.id)
            // A concurrent read may still list the answered card.
            deck.receive(batch)
            precondition(deck.rows.map(\.id) == order)
            var pending = PersonalityDeck()
            pending.restorePending([current.id: answer])
            pending.receive(batch)
            precondition(pending.rows.map(\.id) == order)
            var snapshot = Array(source.dropFirst())
            var vote = source[0]["music_rank"] as! Fields
            vote["answer"] = answer.rawValue
            snapshot[0] = update(snapshot[0], ["answered": [vote]])
            let synced = try PersonalityQuestion.decode(snapshot)
            for var after in [deck, pending, PersonalityDeck()] {
                after.receive(synced)
                precondition(after.rows.map(\.id) == order)
            }
            pending.retryOnNextRead(current.id)
            pending.receive(batch)
            precondition(pending.rows.first == current)
            // Same subjects in a different session cannot inherit feedback.
            deck.receive(try PersonalityQuestion.decode((2...4).map { wire($0, "overlap", "next") }))
            precondition(deck.rows.first?.id == source[1]["id"] as? String)
            vote["session"] = "earlier"
            snapshot[0] = update(snapshot[0], ["answered": [vote]])
            precondition((try? PersonalityQuestion.decode(snapshot)) == nil)
        }
        for old in ["active", "diverse"] {
            precondition((try? PersonalityQuestion.decode([wire(1, old)])) == nil)
        }
        let same = update(wire(2), ["score": 100])
        var ordinary = wire(3)
        ordinary["music_rank"] = NSNull()
        var deck = PersonalityDeck()
        deck.receive(try PersonalityQuestion.decode([wire(1), ordinary, same, wire(4)]))
        precondition(deck.rows.map(\.position) == [4,2,3,1])
        // Equal means from two and three style tags must break ties by
        // stable question ID, including after a neutral answer.
        let three = ["x", "y", "z"]
        deck = PersonalityDeck()
        deck.receive(try PersonalityQuestion.decode([
            update(wire(1), ["genres": three]),
            update(wire(2), ["role": "other", "genres": ["x", "y"], "releases": ["two", "three"]]),
            update(wire(3), ["score": 99, "action": "library", "genres": three])
        ]))
        precondition(deck.next(ifAnswer: .neutral)?.musicRank?.id == "interest-2")
        for bad in [wire(2, "unknown"), wire(2, "active"), wire(2, "overlap", "old"),
                    update(wire(2), ["id": "interest-1"]), update(wire(2), ["score": -1])] {
            precondition((try? PersonalityQuestion.decode([wire(1), bad])) == nil)
        }
        print("Music order, all swipe previews, session boundaries, stale reads and relaunch passed")
    }

    static func checkAdaptiveCards() throws {
        func token(_ number: Int) -> String { String(format: "Q%024x", number) }
        func wire(_ n: Int, _ next: [[String: Any]]? = nil) -> [String: Any] {
            var row: [String: Any] = ["id": token(n), "question": "Question \(n)?", "position": n]
            row["follow_ups"] = next
            return row
        }
        let batch = try PersonalityQuestion.decode([
            wire(3, [wire(5)]), wire(1, [wire(2), wire(4)])
        ])
        for bad in [[wire(1), wire(1)], [wire(1, [wire(2)]), wire(2)],
                    [wire(1, [wire(1)])], [wire(3, [wire(2)])],
                    [wire(1, [wire(2, [wire(3)])])]] {
            precondition((try? PersonalityQuestion.decode(bad)) == nil)
        }
        for answer in [PersonalityAnswer.yes, .favourite, .no, .neutral] {
            var deck = PersonalityDeck()
            deck.receive(batch)
            precondition(deck.rows.map(\.id) == [1, 3].map(token))
            let current = deck.rows.first!
            let preview = deck.next(ifAnswer: answer)
            precondition(preview?.id == token(answer.confirmation == true ? 2 : 3))
            precondition(deck.take(current, answer: answer))
            precondition(deck.rows.first == preview)
            let expected = (answer.confirmation == true ? [2, 3, 4] : [3]).map(token)
            precondition(deck.rows.map(\.id) == expected)
            var resumed = PersonalityDeck()
            resumed.restorePending([current.id: answer])
            resumed.receive(batch)
            precondition(resumed.rows.map(\.id) == expected)
            resumed.retryOnNextRead(current.id)
            resumed.receive(batch)
            precondition(resumed.rows.map(\.id) == [1, 3].map(token))
        }
        var last = PersonalityDeck()
        last.receive([batch[0]])
        precondition(last.next(ifAnswer: .neutral) == nil && last.next(ifAnswer: .no) == nil)
        precondition(last.take(batch[0], answer: .yes))
        precondition(last.rows.map(\.id) == [token(5)])
        last.restorePending([token(5): .no])
        last.receive(batch)
        precondition(last.rows.map(\.id) == [token(1)])
        precondition(PersonalityAnswer.neutral.confirmation == nil)
        precondition(PersonalityAnswer.no.confirmation == false)
        precondition(PersonalityAnswer.yes.confirmation == true)
        precondition(PersonalityAnswer.favourite.confirmation == true)
        print("Sealed follow-ups, preview order, resume and one-level token checks passed")
    }

    static func checkReviewSession() {
        let owner = "owner-A", id = UUID(), other = UUID()
        var visit = PersonalityReviewSession(owner: owner, previousBloom: nil)
        var deck = PersonalityDeck()
        func closed() -> Bool { visit.isClosed(owner: owner, importID: id) }
        func bloomed() -> Bool { visit.hasBloomed(owner: owner, importID: id) }
        func active() -> Bool { visit.isActive(owner: owner, importID: id) }
        func finish(departing: Bool = false) {
            visit.finishIfReady(owner: owner, importID: id, playable: deck.rows.count, departing: departing)
        }
        func present() {
            visit.startIfReady(owner: owner, importID: id, playable: deck.rows.count)
            finish()
        }

        // A pending swipe and a locked follow-up do not count at opening.
        deck.restorePending(["1": .no])
        for count in [0, 1, 29] {
            visit = PersonalityReviewSession(owner: owner, previousBloom: nil)
            var snapshot = rows(Array(1...(count + 1)))
            snapshot[0].followUps = rows([99])
            deck.receive(snapshot)
            precondition(deck.rows.count == count)
            present()
            precondition(closed() && !active() && bloomed() && !deck.hasSwiped)
            precondition(deck.rows.count == count)
        }
        // Final deck arrives during sheet dismissal. Only distinct, playable
        // questions count toward admission, and an opened deck can resume.
        visit = PersonalityReviewSession(owner: owner, previousBloom: nil)
        deck.receive(rows(Array(1...31)))
        precondition(deck.rows.count == 30)
        finish()
        precondition(!closed() && !active() && !bloomed())
        present()
        precondition(active() && !closed() && !bloomed())
        precondition(!visit.isActive(owner: owner, importID: other))
        precondition(!visit.isActive(owner: "owner-B", importID: id))
        precondition(deck.take(deck.rows.first!, answer: .no))
        visit.endPresentation()
        precondition(!active())
        present()
        precondition(active())
        visit = PersonalityReviewSession(owner: owner, previousBloom: nil, previousOpening: id)
        visit.startIfReady(owner: owner, importID: other, playable: 1)
        visit.startIfReady(owner: "owner-B", importID: id, playable: 1)
        precondition(!visit.isActive(owner: owner, importID: other))
        precondition(!visit.isActive(owner: "owner-B", importID: id))
        present()
        // All remaining swipes operate without another server read.
        for index in 3...31 {
            precondition(active() && !closed() && !bloomed())
            precondition(deck.rows.first?.id == String(index) && deck.take(deck.rows.first!, answer: .neutral))
            finish(departing: true)
        }
        precondition(closed() && !active() && !bloomed())
        visit.cardDidExit(owner: "owner-B", importID: id)
        precondition(!bloomed())
        visit.cardDidExit(owner: owner, importID: id)
        precondition(closed() && bloomed())
        precondition(!visit.isClosed(owner: "owner-B", importID: id))
        precondition(!visit.hasBloomed(owner: owner, importID: other))
        visit.endPresentation()
        present()
        precondition(closed() && !active() && bloomed())
        print("One completed deck, 30 playable opening, short list, resume, account isolation and bloom passed")
    }

    static func main() throws {
        try checkMusicOrder()
        try checkAdaptiveCards()
        checkReviewSession()
        var deck = PersonalityDeck()
        let all = rows(Array(1...2000))
        deck.receive(all)
        for id in 1...2000 {
            let answer: PersonalityAnswer = [.neutral, .no, .yes][id % 3]
            precondition(deck.take(all[id-1], answer: answer))
            precondition(!deck.take(all[id-1], answer: answer))
        }
        precondition(deck.rows.isEmpty)
        deck.receive(all)
        precondition(deck.rows.isEmpty)
        print("Synthetic 2,000-card deck passed with all acknowledgements delayed")
        if let path = CommandLine.arguments.dropFirst().first {
            let data = try Data(contentsOf: URL(fileURLWithPath: path))
            let replay = try JSONDecoder().decode(Replay.self, from: data)
            let owner = "offline", id = UUID()
            var visit = PersonalityReviewSession(owner: owner, previousBloom: nil)
            var actual = PersonalityDeck()
            precondition(replay.deliveries.count == 1 && replay.deliveries[0].sealed)
            let snapshot = replay.deliveries[0]
            actual.receive(rows(snapshot.ids))
            visit.startIfReady(owner: owner, importID: id, playable: actual.rows.count)
            let opened = visit.isActive(owner: owner, importID: id) ? snapshot.seconds : nil
            precondition(opened == replay.first_visible_s)
            var last = snapshot.seconds
            for swipe in replay.swipes {
                precondition(visit.isActive(owner: owner, importID: id))
                if replay.passed { precondition(abs(swipe.seconds - last - 2) < 0.0001) }
                precondition(actual.rows.first?.id == String(swipe.id) && actual.take(actual.rows.first!, answer: .neutral))
                last = swipe.seconds
            }
            visit.finishIfReady(owner: owner, importID: id, playable: actual.rows.count, departing: false)
            precondition(visit.isClosed(owner: owner, importID: id))
            precondition(actual.rows.count == replay.deferred_cards)
            print("Replayed \(replay.swipes.count) unique swipes through the iPhone deck")
        }
    }
}
