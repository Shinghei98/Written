#if WRITTEN_PRIVATE_SOL
import Foundation

/// A delivery is playable only after every path has been checked. The immutable
/// graph is shared across cursor copies. Only the chosen answers leave the deck.
struct PrivateSolDeck: Sendable {
    enum Failure: Error { case invalidDelivery, invalidSwipe }

    struct Card: Decodable, Identifiable, Equatable, Sendable {
        let id: Int
        let question: String
        let kind: String
        let why: String
        fileprivate let next: [String: Int]
    }

    private struct Delivery: Decodable {
        let version: Int
        let ticket: String
        let source: String
        let revision: String
        let limit: Int
        let root: Int
        let nodes: [Card]
    }

    let source: String
    let revision: String
    let ticket: String
    let limit: Int
    private let cards: [Int: Card]
    private var cursor: Int
    private(set) var answers: [String] = []
    var current: Card? { cards[cursor] }
    var abstained: Bool { cards.isEmpty }

    private static let choices: Set<String> = ["yes", "no", "skip", "favourite"]

    private static func validText(_ value: String, maximum: Int) -> Bool {
        !value.isEmpty && value.unicodeScalars.count <= maximum &&
        value.trimmingCharacters(in: .whitespacesAndNewlines) == value &&
        value.rangeOfCharacter(from: .controlCharacters.union(.newlines)) == nil
    }

    // JSONDecoder ignores unknown fields and collapses duplicate keys. After it
    // verifies the required types and fields, count only field separators outside
    // JSON strings to reject any extra or repeated field, including branch keys.
    private static func fieldCount(_ data: Data) -> Int {
        var quoted = false
        var escaped = false
        var count = 0
        for byte in data {
            if escaped {
                escaped = false
            } else if quoted && byte == 0x5C {
                escaped = true
            } else if byte == 0x22 {
                quoted.toggle()
            } else if byte == 0x3A && !quoted {
                count += 1
            }
        }
        return count
    }

    /// Pass the expected binding from the original request, never from the reply.
    /// An empty deck is an explicit abstention and cannot signal card readiness.
    static func decode(_ data: Data, source: String, revision: String, ticket: String) throws -> Self {
        guard data.count <= 8 * 1024 * 1024,
              [source, revision, ticket].allSatisfy({ validText($0, maximum: 512) }),
              let wire = try? JSONDecoder().decode(Delivery.self, from: data),
              wire.version == 1, wire.limit == (source == "combined" ? 8 : 3),
              wire.source.utf8.elementsEqual(source.utf8),
              wire.revision.utf8.elementsEqual(revision.utf8),
              wire.ticket.utf8.elementsEqual(ticket.utf8),
              (wire.root == 0) == wire.nodes.isEmpty,
              wire.nodes.count <= ((1 << (2 * wire.limit)) - 1) / 3,
              fieldCount(data) == 7 + wire.nodes.count * (5 + choices.count)
        else { throw Failure.invalidDelivery }

        var cards: [Int: Card] = [:]
        var identities: [Int: String] = [:]
        for card in wire.nodes {
            guard card.id > 0, cards[card.id] == nil,
                  card.kind == "consolidation" || card.kind == "extension",
                  validText(card.question, maximum: 200),
                  card.question.last == "?", !card.question.dropLast().contains("?"),
                  validText(card.why, maximum: 700),
                  Set(card.next.keys) == choices
            else { throw Failure.invalidDelivery }
            let identity = card.question.precomposedStringWithCompatibilityMapping
                .folding(options: .caseInsensitive, locale: Locale(identifier: "en_US_POSIX"))
                .components(separatedBy: CharacterSet.alphanumerics.inverted)
                .filter { !$0.isEmpty }.joined(separator: " ")
            guard !identity.isEmpty else { throw Failure.invalidDelivery }
            cards[card.id] = card
            identities[card.id] = identity
        }

        var reached = Set<Int>()
        var path = Set<String>()
        func visit(_ id: Int) throws {
            if id == 0 { return }
            guard path.count < wire.limit, let card = cards[id],
                  let identity = identities[id], path.insert(identity).inserted
            else { throw Failure.invalidDelivery }
            reached.insert(id)
            // A shared child must be legal on each incoming path. Never use
            // 'reached' to short-circuit a cycle, duplicate or depth check.
            for child in Set(card.next.values) { try visit(child) }
            path.remove(identity)
        }
        try visit(wire.root)
        guard reached.count == cards.count else { throw Failure.invalidDelivery }
        return Self(source: source, revision: revision, ticket: ticket, limit: wire.limit,
                    cards: cards, cursor: wire.root)
    }

    /// A gesture must refer to the visible card. The owning session also checks
    /// the ticket if a gesture can outlive the delivery that presented the card.
    mutating func swipe(id: Int, choice: String) throws {
        guard let card = current, card.id == id, let next = card.next[choice],
              answers.count < limit else { throw Failure.invalidSwipe }
        answers.append(choice)
        cursor = next
    }
}
#endif
