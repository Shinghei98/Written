#if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
import Foundation

enum GardenMusicSticker {
    static let version = 1

    struct Track {
        let artist: String
        var genres: Set<String>
    }

    private struct Genre {
        let name: String   // The source words, before any printed abbreviation.
        let label: String
        let key: String

        init(name: String, label: String) {
            self.name = name
            self.label = label
            key = label.replacingOccurrences(of: " ", with: "")
        }
    }

    private struct Tally {
        var votes = 0.0
        var artists = Set<String>()
    }

    /// Every input is one distinct recording. A multi-tagged song has one
    /// vote in total, even if it came from several services or carried aliases.
    static func word(tracks: [Track], claims: [ReviewClaim], declaredGenre: String? = nil) -> String? {
        var library = Library(tracks)
        var favorites = Set<String>()
        var excluded = Set<String>()
        if let declaredGenre, let genre = library.resolve(declaredGenre) { favorites.insert(genre.key) }
        for claim in claims {
            let rejected = claim.hidden || claim.answer == "no" || claim.answer == "neutral"
            let isFavorite = (claim.added || claim.correction != nil || claim.answer == "yes")
                && favorite(in: normalize(claim.displayLabel)) != nil
            guard rejected || isFavorite || claim.correction != nil else { continue }
            let current = library.resolve(subject(claim.displayLabel))?.key
            let original = library.resolve(subject(claim.termLabel ?? claim.label))?.key
            if claim.correction != nil, original != current, let original {
                excluded.insert(original)
            }
            if rejected {
                excluded.formUnion([original, current].compactMap { $0 })
            } else if isFavorite, let current {
                favorites.insert(current)
            }
        }

        var scores = [String: Tally]()
        for track in tracks {
            let keys = library.keys(for: track).subtracting(excluded)
            guard !keys.isEmpty else { continue }
            let credit = 1.0 / Double(keys.count)
            let artist = normalize(track.artist)
            for key in keys {
                scores[key, default: Tally()].votes += credit
                if !artist.isEmpty { scores[key, default: Tally()].artists.insert(artist) }
            }
        }

        // An explicit favorite is independent of library size. When there are
        // several, choose by observed support with a stable display tie-break.
        let declared = favorites.subtracting(excluded)
        let candidates = declared.isEmpty ? Set(scores.keys) : declared
        let ranked = candidates.sorted { left, right in
            let l = scores[left]?.votes ?? 0, r = scores[right]?.votes ?? 0
            return l == r ? left < right : l > r
        }
        guard let winner = ranked.first, let label = library.labels[winner] else { return nil }
        if !declared.isEmpty { return label }
        guard let top = scores[winner], top.artists.count >= 2 else { return nil }
        let runner = ranked.dropFirst().first.flatMap { scores[$0]?.votes } ?? 0
        return dominates(top.votes, over: runner, total: tracks.count) ? label : nil
    }

    /// Product heuristics, not confidence intervals. The evidence floor grows
    /// slower than the library, so a well-supported niche can still win.
    /// Untagged and excluded recordings remain in the library size. Require a
    /// clear gap in both small samples and very large, almost tied libraries.
    private static func dominates(_ top: Double, over runner: Double, total: Int) -> Bool {
        let minimum = max(5, sqrt(2 * Double(total)))
        let lead = max(sqrt(top + runner), runner * 0.20)
        return top + 1e-9 >= minimum && top - runner + 1e-9 >= lead
    }

    /// Infer a collection-specific reading of compound tags. A slash label
    /// contributes once to the part best corroborated by standalone tags.
    /// Without independent evidence, preserve the provider's first label.
    private struct Library {
        private var parts = [String: [Genre]]()
        private var standalone = [String: Int]()
        private(set) var labels = [String: String]()

        init(_ tracks: [Track]) {
            for track in tracks {
                var seen = Set<String>()
                for raw in track.genres {
                    let tags = parse(raw)
                    if tags.count == 1, let tag = tags.first { seen.insert(tag.key) }
                }
                for key in seen { standalone[key, default: 0] += 1 }
            }
        }

        private mutating func parse(_ raw: String) -> [Genre] {
            if let cached = parts[raw] { return cached }
            let tags = components(raw)
            for tag in tags {
                let key = tag.key, label = tag.label
                // Retain real word boundaries when imports differ only in
                // hyphenation/spacing. Never guess a break inside a word.
                if let old = labels[key] {
                    if label.count > old.count || (label.count == old.count && label < old) { labels[key] = label }
                } else {
                    labels[key] = label
                }
            }
            parts[raw] = tags
            return tags
        }

        mutating func resolve(_ raw: String) -> Genre? {
            let tags = parse(raw)
            return tags.max { standalone[$0.key, default: 0] < standalone[$1.key, default: 0] }
        }

        mutating func keys(for track: Track) -> Set<String> {
            let tags = track.genres.compactMap { resolve($0) }
            // A co-tagged parent and subgenre describe the same recording.
            // Prefer the more specific spelling only when the source supplied
            // both. Never infer a child from a parent on another recording.
            let specific = tags.filter { tag in
                !tags.contains { $0.key != tag.key && $0.name.hasSuffix(" " + tag.name) }
            }
            return Set(specific.map(\.key))
        }
    }

    private static func normalize(_ value: String) -> String {
        value.folding(options: [.diacriticInsensitive, .widthInsensitive], locale: Locale(identifier: "en_US_POSIX"))
            .lowercased().replacingOccurrences(of: "’", with: "'")
            .split(whereSeparator: \.isWhitespace).joined(separator: " ")
            .trimmingCharacters(in: CharacterSet(charactersIn: ".? "))
    }

    private static func favorite(in text: String) -> String? {
        let name = text.replacingOccurrences(of: "favourite", with: "favorite")
        for prefix in ["favorite music genre:", "my favorite music genre is ", "my favorite genre of music is "] where name.hasPrefix(prefix) {
            return String(name.dropFirst(prefix.count))
        }
        for suffix in [" is my favorite music genre", " is my favorite genre of music"] where name.hasSuffix(suffix) {
            return String(name.dropLast(suffix.count))
        }
        return nil
    }

    private static func subject(_ label: String) -> String {
        let text = normalize(label)
        if let word = favorite(in: text) { return word }
        for prefix in ["do you like ", "do you enjoy ", "are you interested in ", "i like ", "i love "] where text.hasPrefix(prefix) {
            return String(text.dropFirst(prefix.count))
        }
        return text
    }

    // Preserve established sticker abbreviations. An unseen style always
    // has its own route through the same spelling and eligibility checks.
    private static let abbreviations = [
        "kpop": "KPOP", "koreanpop": "KPOP", "jpop": "JPOP", "japanesepop": "JPOP",
        "classical": "CLASSIC", "westernclassical": "CLASSIC",
        "deathmetal": "DEATH", "heavymetal": "METAL", "blackmetal": "BLACK",
        "punkrock": "PUNK", "progressiverock": "PROG",
        "rhythmandblues": "R&B", "randb": "R&B", "drumandbass": "DNB", "drum&bass": "DNB",
        "electronicdancemusic": "EDM", "musicaltheatre": "MUSICAL", "musicaltheater": "MUSICAL"
    ]
    private static let legacyCompounds = ["HIPHOP": "HIP HOP", "COUNTRYPOP": "COUNTRY POP",
                                          "SYNTHPOP": "SYNTH POP", "CLASSICROCK": "CLASSIC ROCK"]
    private static let broad: Set<String> = [
        "popular", "popularmusic", "mainstream", "mainstreampop", "top40", "chart", "charts",
        "music", "other", "unknown", "various", "general", "miscellaneous", "unclassified"
    ]

    private static func components(_ raw: String) -> [Genre] {
        guard raw.count <= 120 else { return [] }
        let source = normalize(raw)
        guard source != "n/a" else { return [] }
        return source.split(whereSeparator: { $0 == "/" || $0 == "⁄" }).compactMap { component in
            var name = component.split(whereSeparator: { $0.isWhitespace || "-‐‑‒–—―".contains($0) || $0 == "_" })
                .joined(separator: " ").replacingOccurrences(of: ".", with: "")
                .replacingOccurrences(of: " & ", with: " and ")
            let fullKey = name.replacingOccurrences(of: " ", with: "")
            guard TermPolicy.allows(name, as: .musicGenre) else { return nil }
            if name.hasSuffix(" music") { name.removeLast(6) }
            let key = name.replacingOccurrences(of: " ", with: "")
            guard key.count <= 36, key.contains(where: \.isLetter), !broad.contains(key),
                  key.allSatisfy({ $0.isLetter || $0.isNumber || $0 == "&" || $0 == "'" }),
                  TermPolicy.allows(name, as: .musicGenre), TermPolicy.allows(key, as: .musicGenre)
            else { return nil }
            let compact = key.uppercased()
            let label = abbreviations[fullKey] ?? abbreviations[key]
                ?? (legacyCompounds[compact] == nil ? name.uppercased() : compact)
            return TermPolicy.allows(label, as: .musicGenre) ? Genre(name: name, label: label) : nil
        }
    }

    /// Recheck cached labels against the current policy at display time.
    static func printable(_ raw: String?) -> String? {
        guard let raw else { return nil }
        return components(raw).first?.label
    }

    static func lines(for word: String) -> [String] {
        let label = legacyCompounds[word] ?? word
        let parts = label.split(separator: " ")
        guard label.count >= 6, parts.count > 1 else { return [label] }
        // Balance long names at an observed boundary, without dropping words.
        return (1..<parts.count).map { split in
            [parts.prefix(split).joined(separator: " "), parts.dropFirst(split).joined(separator: " ")]
        }.min { max($0[0].count, $0[1].count) < max($1[0].count, $1[1].count) } ?? [label]
    }
}
#endif
