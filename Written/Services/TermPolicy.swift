import Foundation

/// Scope describes the subject. Never run this test on a sentence, a credit,
/// a work title or the source evidence itself.
enum TermPolicy {
    enum Scope: String, Codable, CaseIterable {
        case concept, musicGenre, workGenre
    }

    static func allows(_ label: String, as scope: Scope) -> Bool {
        let name = label.precomposedStringWithCompatibilityMapping.lowercased()
            .split(whereSeparator: \.isWhitespace).joined(separator: " ")
        return !ReviewedTerms.excluded.contains(scope.rawValue + ":" + name)
    }

    // A withheld parent cannot turn two unrelated artists into a shared taste.
    // The artists themselves are still eligible, even if named like the genre.
    static func allowsBlock(_ block: String) -> Bool {
        guard block.hasPrefix("genre:") else { return true }
        return allows(String(block.dropFirst(6)), as: .musicGenre)
    }

    static func allowsTheme(_ label: String, kind: String) -> Bool {
        kind != "music_genre" || allows(label, as: .musicGenre)
    }
}
