#if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
import Foundation
import NaturalLanguage

/// A local reading of Sol's interest phrase for devices without a generative model.
/// The embedding estimates whether the subject is a pastime. The printed words
/// always come from the subject itself, never from a nearest-neighbour search.
struct HobbyVocabulary {
    private let english = NLEmbedding.wordEmbedding(for: .english)

    // Semantic classes for comparison, independent of the sticker vocabulary.
    private static let leisure = [
        "hobby", "pastime", "sports", "sport", "recreation", "leisure", "outdoors",
        "athletic", "fitness", "exercise", "craft", "handicraft", "artistic", "creative",
        "instrument", "performing", "games", "culinary", "literary", "artwork", "handmade", "artistry"
    ]
    private static let other = [
        "work", "career", "business", "education", "science", "research", "politics", "health",
        "travel", "shopping", "errands", "products", "clothing", "pets", "meal", "food", "cuisine",
        "artist", "musician", "author", "movie", "song", "news", "technology", "culture",
        "book", "novel", "fiction", "genre", "media", "finance", "chores", "job"
    ]

    // Inspect the complete phrase before extracting a noun. A purchase,
    // broadcast or duty cannot establish participation in what it concerns.
    private static let incidental: Set<String> = [
        "watching", "viewing", "following", "listening", "buying", "shopping", "purchasing",
        "studying", "attending", "visiting", "research", "school", "work", "academic", "homework",
        "business", "company", "errand", "meeting", "email", "article", "report", "textbook",
        "proposal", "document", "equipment", "gear", "shoe", "boot", "supplies", "tutorial",
        "show", "lesson", "class", "classes", "wedding", "concert", "fan", "fandom"
    ]
    static let auxiliaries = ["playing", "making", "creating", "doing", "practicing", "practising"]

    static func tokens(_ phrase: String) -> [String] {
        phrase.lowercased().split(whereSeparator: { $0.isWhitespace || $0 == "-" }).map(String.init)
    }

    static func isIncidental(_ phrase: String) -> Bool {
        let words = tokens(phrase)
        return words.last.map { singular($0) == "video" } == true ||
            words.contains { incidental.contains($0) || incidental.contains(singular($0)) }
    }

    private static func singular(_ word: String) -> String {
        if word.hasSuffix("ies"), word.count > 4 { return String(word.dropLast(3)) + "y" }
        guard word.count > 3, word.hasSuffix("s"),
              !["ss", "is", "us"].contains(where: word.hasSuffix) else { return word }
        return String(word.dropLast())
    }

    private static func bases(_ word: String) -> [String] {
        guard word.count >= 6, word.hasSuffix("ing") else { return [] }
        let stem = String(word.dropLast(3))
        var forms = [stem, stem + "e"]
        if stem.last == stem.dropLast().last { forms.append(String(stem.dropLast())) }
        return forms
    }

    /// Accept grammatical reductions of consecutive source words. A model
    /// cannot switch subjects, add an unsupported modifier or output a slogan.
    static func grounded(_ label: String, in phrase: String) -> Bool {
        let source = tokens(phrase), output = tokens(label)
        guard !output.isEmpty, output.count <= source.count,
              !auxiliaries.contains(output[0]) else { return false }
        return (0...(source.count - output.count)).contains { index in
            zip(source.dropFirst(index), output).allSatisfy { original, printed in
                original == printed || singular(original) == printed || bases(original).contains(printed)
            }
        }
    }

    private func likelyPastime(_ word: String, compound: Bool = false) -> Bool {
        guard let english, english.contains(word) else { return false }
        func nearest(_ categories: [String]) -> Double {
            categories.filter(english.contains).map {
                english.distance(between: word, and: $0, distanceType: .cosine)
            }.min() ?? .infinity
        }
        let action = word.hasSuffix("ing")
        let positive = nearest(action ? Self.leisure + ["musical"] : Self.leisure)
        let negative = nearest(Self.other)
        // An action is stronger evidence than a bare noun. Keep an independent
        // check for tasks that just happen to be expressed as gerunds.
        if action {
            return positive <= 1.20 && negative > 0.75 && positive - negative < 0.13
        }
        return positive <= 1.10 && positive + (compound ? 0 : 0.01) < negative
    }

    private func verb(_ word: String) -> String {
        guard let english, english.contains(word) else { return word }
        let forms = Self.bases(word).filter(english.contains)
        return forms.min { english.distance(between: word, and: $0) < english.distance(between: word, and: $1) } ?? word
    }

    func infer(_ phrase: String, explicit: Bool = false) -> String? {
        let words = Self.tokens(phrase)
        guard let first = words.first, !Self.isIncidental(phrase) else { return nil }
        let auxiliary = Self.auxiliaries.contains(first)
        let subject = words.dropFirst(auxiliary ? 1 : 0).drop(while: { $0 == "the" || $0 == "a" })
        guard let head = subject.first, let last = subject.last else { return nil }

        // A declaration or an active construction identifies the pursuit
        // even when the device's dictionary lacks its name.
        if (explicit || (auxiliary && first != "doing")), subject.count <= 2 {
            var label = Array(subject)
            if subject.count == 2, auxiliary {
                label[1] = Self.singular(last)
            }
            return label.joined(separator: " ").uppercased()
        }
        if head.hasSuffix("ing"), head.count >= 6 {
            // A long verb/object phrase needs the model to identify its
            // distinguishing object. A trailing location can be dropped.
            if subject.count > 2, !["at", "in", "on", "with", "for"].contains(subject.dropFirst().first) {
                return nil
            }
            guard likelyPastime(head) || explicit else { return nil }
            let action = verb(head)
            if subject.count == 2, action != head { return (action + " " + last).uppercased() }
            return action.uppercased()
        }
        guard subject.count <= 2, likelyPastime(last, compound: subject.count == 2) else { return nil }
        return subject.joined(separator: " ").uppercased()
    }
}
#endif
