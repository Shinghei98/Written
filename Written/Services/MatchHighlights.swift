import Foundation

/// Only names cleared for this surface may be supplied. An unclassified
/// interest still contributes to the whole profile, never to a displayed label.
enum MatchHighlights {
    typealias Kind = TermPolicy.Scope

    struct Keyword: Hashable, Codable {
        let label: String
        let kind: Kind
    }

    struct Signal: Codable {
        let id: String
        let weight: Double
        let keywords: [Keyword]
    }

    struct Share: Equatable, Codable {
        let label: String
        let kind: Kind
        let share: Double

        var percentage: String {
            if share < 0.001 { return "<0.1%" }
            return share.formatted(.percent.precision(.fractionLength(0...1)))
        }
    }

    #if DEBUG
    /// Only the synthetic -chat profile screen can opt into a private replay.
    /// Accept the three aggregates, never an evidence packet or an account ID.
    static func preview(_ json: String) -> [Share]? {
        guard json.utf8.count < 2048,
              let rows = try? JSONDecoder().decode([Share].self, from: Data(json.utf8)),
              rows.count <= 3, rows.allSatisfy({ (0...1).contains($0.share) && $0.share > 0 &&
                  !key($0.label).isEmpty && $0.label.count <= 64 && !$0.label.contains("\n") }),
              Set(rows.map { key($0.label) }).count == rows.count,
              rows.reduce(0, { $0 + $1.share }) <= 1.000001 else { return nil }
        return rows.filter { TermPolicy.allows($0.label, as: $0.kind) }
    }
    #endif

    private static func key(_ label: String) -> String {
        label.trimmingCharacters(in: .whitespacesAndNewlines)
            .precomposedStringWithCanonicalMapping.lowercased()
    }

    /// One weighted vote per identity. Repeated labels and duplicate records cannot
    /// increase its weight. An event supporting two topics splits its vote.
    static func rank(_ signals: [Signal], eligible: (Keyword) -> Bool = { _ in true }) -> [Share] {
        var weights: [String: Double] = [:]
        var tags: [String: Set<Keyword>] = [:]
        var names: [Keyword: String] = [:]
        for signal in signals where signal.weight.isFinite && signal.weight > 0 && !signal.id.isEmpty {
            weights[signal.id] = max(weights[signal.id] ?? 0, signal.weight)
            for keyword in signal.keywords {
                let label = keyword.label.trimmingCharacters(in: .whitespacesAndNewlines)
                let name = key(label)
                guard !name.isEmpty else { continue }
                let identity = Keyword(label: name, kind: keyword.kind)
                tags[signal.id, default: []].insert(identity)
                names[identity] = min(names[identity] ?? label, label)
            }
        }
        var total = 0.0
        var scores: [Keyword: Double] = [:]
        for id in weights.keys.sorted() {
            guard let weight = weights[id] else { continue }
            total += weight
            guard let topics = tags[id], !topics.isEmpty else { continue }
            for topic in topics { scores[topic, default: 0] += weight / Double(topics.count) }
        }
        guard total.isFinite, total > 0 else { return [] }
        // Presentation eligibility cannot change anyone else's share, even
        // when one observation supports both a hidden and a visible keyword.
        let ordered = scores.keys.sorted { a, b in
            let left = scores[a, default: 0], right = scores[b, default: 0]
            if left != right { return left > right }
            return (a.label, a.kind.rawValue) < (b.label, b.kind.rawValue)
        }
        var seen: Set<String> = []
        var results: [Share] = []
        for identity in ordered {
            guard let name = names[identity], let value = scores[identity],
                  TermPolicy.allows(name, as: identity.kind),
                  eligible(Keyword(label: name, kind: identity.kind)),
                  seen.insert(identity.label).inserted else { continue }
            results.append(Share(label: name, kind: identity.kind, share: value / total))
            if results.count == 3 { break }
        }
        return results
    }

    // The profile belongs to the match. The viewer's own assertion scores
    // affect the captions only. Neither a song title nor a performer's name
    // can become a keyword just by appearing in the feed.
    static func profile(_ terms: [DiscoveryService.BioTerm]) -> [Share] {
        var byBlock: [String: Set<Keyword>] = [:]
        let direct: [Keyword?] = terms.map { term in
            guard let type = term.keywordScope, term.canDescribeProfile else { return nil }
            let keyword = Keyword(label: term.label, kind: type)
            if let block = term.block, block.hasPrefix("genre:"), type != .concept,
               slug(String(block.dropFirst(6))) == slug(term.label) {
                byBlock[block, default: []].insert(keyword)
            }
            return keyword
        }
        let signals = zip(terms, direct).compactMap { term, keyword -> Signal? in
            let label = key(term.label)
            guard !label.isEmpty else { return nil }
            // A genre block can contribute only to its own explicitly
            // authorized genre. Never derive a visible label from a block ID.
            let parent = term.block.flatMap { byBlock[$0] }
            let tag = keyword ?? (parent?.count == 1 ? parent?.first : nil)
            return Signal(id: (term.kind ?? term.category.rawValue) + "|" + label,
                          weight: term.score, keywords: tag.map { [$0] } ?? [])
        }
        return rank(signals)
    }

    private static func slug(_ value: String) -> String {
        value.lowercased().filter { $0.isLetter || $0.isNumber }
    }
}
