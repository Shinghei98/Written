#if WRITTEN_INTERNAL_RECALL
import Foundation

enum GardenIdentity: String, CaseIterable, Sendable {
    case gunner, nomad
}

/// A private illustration choice, never a new assertion about the person.
/// Resolve a fresh owner/import-scoped review page. Keep no history here.
struct GardenReading: Equatable, Sendable {
    let identity: GardenIdentity
    let highlights: [String]

    static func resolve(_ page: ClaimReviewPage) -> GardenReading {
        var confirmed = Set<Cue>()
        var withheld = Set<Cue>()
        var hidden = Set<String>()
        for item in page.items {
            let cue = subject(item.displayLabel, kind: item.kind)
            if item.correction != nil, let old = subject(item.label, kind: item.kind), old != cue {
                withheld.insert(old)
                if item.hidden { hidden.insert(old.subject) }
            }
            guard let cue else { continue }
            // Hiding covers the subject. An answer applies only to what was asked.
            if item.hidden {
                hidden.insert(cue.subject)
                continue
            }
            if item.answer == "no" || item.answer == "neutral" {
                withheld.insert(cue)
                continue
            }
            // A sealed report, including a legacy "supported" row, cannot
            // confirm an unanswered suggestion on the person's behalf.
            if item.added || item.correction != nil || item.answer == "yes" {
                confirmed.insert(cue)
            }
        }

        let ranked = confirmed.subtracting(withheld)
            .filter { !hidden.contains($0.subject) && !hidden.contains($0.label.lowercased()) }
            .sorted { $0.label < $1.label }
        // With no matching confirmation, show a collection illustration without a rationale.
        var result = GardenReading(identity: .nomad, highlights: [])
        var best = 0
        for identity in GardenIdentity.allCases {
            var seen = Set<String>()
            let themes = ranked.filter {
                $0.identity == identity && seen.insert($0.theme).inserted
            }
            let score = themes.count
            let labels = themes.prefix(2).map(\.label)
            // Equal support follows the visible labels, independent of case
            // order, import order, opaque receipt IDs and randomized hashes.
            if score > best || (score == best && labels.lexicographicallyPrecedes(result.highlights)) {
                best = score
                result = Self(identity: identity, highlights: labels)
            }
        }
        return result
    }

    private struct Cue: Hashable {
        let identity: GardenIdentity
        let theme: String
        let label: String
        // Keep distinct questions distinct during conflict checks only.
        var relationship = "interest"
        var qualifier: String?
        var subject: String { qualifier ?? label.lowercased() }
    }

    // Only complete, familiar subjects and the review deck's positive question
    // forms. Never inspect reasons or display arbitrary private text on a card.
    private static func subject(_ label: String, kind: String) -> Cue? {
        let key = label.precomposedStringWithCompatibilityMapping.lowercased()
            .split(whereSeparator: \.isWhitespace).joined(separator: " ")
        guard kind == "question" else {
            var cue = vocabulary[key]
            cue?.relationship = kind
            return cue
        }
        guard key.last == "?" else { return nil }
        let text = key.dropLast()
        for stem in ["do you like ", "do you enjoy ", "are you interested in "] where text.hasPrefix(stem) {
            var cue = vocabulary[String(text.dropFirst(stem.count))]
            cue?.relationship = stem == "do you enjoy " ? "enjoyment" : "interest"
            return cue
        }
        guard text.hasPrefix("have you ") else { return nil }
        var action = text.dropFirst("have you ".count)
        if action.hasPrefix("ever ") { action = action.dropFirst("ever ".count) }
        // The deck's place_visit and learning templates convey an action even
        // for unfamiliar subjects. Keep names, precise destinations and class
        // details out of the illustration.
        for (stem, summary) in [("been to ", "Places you’ve visited"), ("hiked ", "Hiking"),
                                ("taken a class in ", "Taking a class"), ("learned to play ", "Learning a skill")]
        where action.hasPrefix(stem) {
            let detail = action.dropFirst(stem.count)
            guard detail.count <= 96, detail.contains(where: \.isLetter), !detail.contains("?") else { return nil }
            var cue = vocabulary[summary.lowercased()]
            cue?.relationship = stem
            cue?.qualifier = String(detail)
            return cue
        }
        for stem in ["tried ", "practiced ", "attended ", "made ", "studied ", "participated in "]
        where action.hasPrefix(stem) {
            var cue = vocabulary[String(action.dropFirst(stem.count))]
            cue?.relationship = stem
            return cue
        }
        return nil
    }

    // Related tastes share one theme even when several different labels appear.
    private static let vocabulary: [String: Cue] = {
        var entries = [String: Cue]()
        func theme(_ identity: GardenIdentity, _ labels: String...) {
            for label in labels {
                entries[label.lowercased()] = Cue(identity: identity, theme: labels[0], label: label)
            }
        }
        theme(.gunner, "Curiosity", "Learning", "Learning by doing", "Experimenting", "Problem solving",
              "Hands-on learning", "Learning a skill", "Taking a class")
        theme(.gunner, "Studying", "Exam preparation", "Test prep", "MCAT", "MCAT prep")
        theme(.gunner, "Research", "Science", "Biology", "Chemistry", "Physics")

        theme(.nomad, "Exploring", "Exploring new places", "Adventure", "Travel",
              "Travelling", "Traveling", "Road trips", "Backpacking", "Places you’ve visited")
        theme(.nomad, "Hiking", "Camping", "The outdoors", "Nature walks", "Trekking")
        theme(.nomad, "Other cultures", "Exploring new cuisines", "Street food")
        return entries
    }()
}
#endif
