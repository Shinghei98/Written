// Offline contract and exhaustive replay. Print only aggregate counts.
import Foundation

@main
enum PrivateSolDeckTests {
    private static let choices = ["yes", "no", "skip", "favourite"]
    typealias Object = [String: Any]
    enum Failure: Error { case assertion }

    private static func check(_ ok: Bool) throws {
        if !ok { throw Failure.assertion }
    }

    struct Counts: Codable {
        var decks = 0
        var empty = 0
        var paths = 0
        var taps = 0
    }

    // Independent reference traversal. Every displayed card, vote and terminal
    // must match the wire, including alternate histories reaching a shared node.
    private static func replay(_ object: Object, totals: inout Counts) throws {
        guard let source = object["source"] as? String,
              let revision = object["revision"] as? String,
              let ticket = object["ticket"] as? String,
              let root = object["root"] as? Int,
              let rows = object["nodes"] as? [Object] else { throw Failure.assertion }
        let data = try JSONSerialization.data(withJSONObject: object)
        let deck = try PrivateSolDeck.decode(data, source: source, revision: revision, ticket: ticket)
        var nodes = [Int: Object]()
        for node in rows {
            guard let id = node["id"] as? Int else { throw Failure.assertion }
            nodes[id] = node
        }
        totals.decks += 1
        if root == 0 {
            try check(deck.abstained && deck.current == nil && deck.answers.isEmpty)
            totals.empty += 1
            return
        }
        try check(!deck.abstained)
        func verify(_ cursor: PrivateSolDeck, _ id: Int, _ prefix: [String]) throws {
            try check(cursor.answers == prefix)
            if id == 0 {
                try check(cursor.current == nil)
                totals.paths += 1
                totals.taps += prefix.count
                return
            }
            guard let card = cursor.current, let node = nodes[id],
                  let edges = node["next"] as? [String: Int],
                  card.id == id, card.question == node["question"] as? String,
                  card.kind == node["kind"] as? String, card.why == node["why"] as? String
            else { throw Failure.assertion }
            for choice in choices {
                guard let next = edges[choice] else { throw Failure.assertion }
                var child = cursor
                try child.swipe(id: card.id, choice: choice)
                try verify(child, next, prefix + [choice])
                try check(cursor.current == card && cursor.answers == prefix)
            }
        }
        try verify(deck, root, [])
    }

    private static func node(_ id: Int, next: Int = 0, edges: [String: Int] = [:]) -> Object {
        let successors = Dictionary(uniqueKeysWithValues: choices.map { ($0, edges[$0] ?? next) })
        return ["id": id, "question": "Have you tried activity \(id)?", "why": "Clue: \"item \(id)\".",
                "kind": id == 1 ? "consolidation" : "extension", "next": successors]
    }

    private static func sample(_ cards: [Object], root: Int = 1, combined: Bool = false) -> Object {
        ["source": combined ? "combined" : "synthetic", "ticket": "ticket-1", "revision": "rev-1",
         "limit": combined ? 8 : 3, "root": root, "nodes": cards, "version": 1]
    }

    private static func decode(_ value: Object) throws -> PrivateSolDeck {
        try PrivateSolDeck.decode(JSONSerialization.data(withJSONObject: value),
                                  source: "synthetic", revision: "rev-1", ticket: "ticket-1")
    }

    private static func reject(_ value: Object) throws {
        do {
            _ = try decode(value)
            throw Failure.assertion
        } catch PrivateSolDeck.Failure.invalidDelivery {}
    }

    private static func rejectSwipe(_ deck: PrivateSolDeck, _ id: Int, _ choice: String) throws {
        var copy = deck
        do {
            try copy.swipe(id: id, choice: choice)
            throw Failure.assertion
        } catch PrivateSolDeck.Failure.invalidSwipe {}
        try check(copy.current == deck.current && copy.answers == deck.answers)
    }

    private static func runContracts() throws {
        let fanout = sample([node(1, edges: ["yes": 6, "no": 7, "favourite": 9]),
                             node(7, next: 9), node(6, next: 9), node(9)])
        var totals = Counts()
        try replay(fanout, totals: &totals)
        try check(totals.paths == 37 && totals.taps == 105)
        try replay(sample([], root: 0), totals: &totals)
        try check(totals.empty == 1)
        var cursor = try decode(fanout)
        try rejectSwipe(cursor, 91, "yes")
        try rejectSwipe(cursor, 1, "neutral")
        try cursor.swipe(id: 1, choice: "yes")
        try rejectSwipe(cursor, 1, "yes")
        try cursor.swipe(id: 6, choice: "skip")
        try cursor.swipe(id: 9, choice: "favourite")
        try rejectSwipe(cursor, 9, "no")
        try rejectSwipe(try decode(sample([], root: 0)), 0, "yes")

        var full = Counts()
        try replay(sample((1...8).map { node($0, next: $0 == 8 ? 0 : $0 + 1) }, combined: true),
                   totals: &full)
        try check(full.paths == 65_536 && full.taps == 524_288)

        try reject(sample([]))
        try reject(sample([node(1)], root: 0))
        try reject(sample([node(0)]))
        try reject(sample([node(1), node(1)]))
        try reject(sample([node(1), node(7)]))
        try reject(sample([node(1, edges: ["skip": -1])]))
        try reject(sample([node(1, edges: ["favourite": 4])]))
        try reject(sample([node(1, next: 2), node(2, edges: ["no": 1])]))
        // Same child at a legal and an illegal depth.
        try reject(sample([node(1, next: 3, edges: ["skip": 2]), node(2, next: 3),
                           node(3, next: 4), node(4)]))
        var repeated = node(2)
        repeated["question"] = "HAVE you tried   activity 1?"
        try reject(sample([node(1, next: 2), repeated]))

        let brokenFields: [(String, Any)] = [
            ("ticket", "ticket-2"), ("revision", "rev-2"), ("source", "other"),
            ("version", 2), ("version", true), ("limit", 8), ("limit", 1),
            ("root", 99), ("hidden", 1), ("revision", "")]
        for (field, value) in brokenFields {
            var delivery = fanout
            delivery[field] = value
            try reject(delivery)
        }
        let brokenCards: [(String, Any)] = [
            ("id", -1), ("kind", "unexpected"), ("question", "   "),
            ("question", "Unfinished"), ("question", "Did you? Have you?"),
            ("why", "missing\nline"), ("why", String(repeating: "x", count: 701)),
            ("next", ["yes": 0, "no": 0, "skip": 0]),
            ("next", ["yes": 0, "no": 0, "skip": 0, "favourite": 0, "other": 0]),
            ("next", ["yes": 0, "no": 0, "skip": 0, "favourite": NSNull()] as Object)]
        for (field, value) in brokenCards {
            var card = node(1)
            card[field] = value
            try reject(sample([card]))
        }
        let json = String(decoding: try JSONSerialization.data(withJSONObject: sample([node(1)])), as: UTF8.self)
        let duplicate = json.replacingOccurrences(of: "\"yes\":0", with: "\"yes\":0,\"yes\":0")
        try check(duplicate != json)
        for value in [Data(duplicate.utf8), Data(json.dropLast().utf8), Data(repeating: 0, count: 8_388_609)] {
            do {
                _ = try PrivateSolDeck.decode(value, source: "synthetic", revision: "rev-1", ticket: "ticket-1")
                throw Failure.assertion
            } catch PrivateSolDeck.Failure.invalidDelivery {}
        }
    }

    static func main() {
        do {
            try runContracts()
            let args = CommandLine.arguments.dropFirst()
            if args.isEmpty { print("Private Sol deck contracts passed, including 65,536 joint paths."); return }
            guard args.count == 1, let input = args.first else { throw Failure.assertion }
            let bytes = try input == "-" ? FileHandle.standardInput.readDataToEndOfFile()
                : Data(contentsOf: URL(fileURLWithPath: input))
            guard let deliveries = try JSONSerialization.jsonObject(with: bytes) as? [Object],
                  !deliveries.isEmpty else { throw Failure.assertion }
            var totals = Counts()
            for delivery in deliveries { try replay(delivery, totals: &totals) }
            print(String(decoding: try JSONEncoder().encode(totals), as: UTF8.self))
        } catch {
            // Never echo input strings or provider information on error.
            FileHandle.standardError.write(Data("Private Sol deck check failed.\n".utf8))
            exit(1)
        }
    }
}
