#if WRITTEN_INTERNAL_RECALL
import Foundation

enum GardenMusicSticker {
    struct Track {
        let artist: String
        var genres: Set<String>
    }

    // A genre share uses all eligible recordings, including the untagged ones.
    // With a sparse or evenly spread library, an empty slot is the right result.
    static func word(tracks: [Track], claims: [ReviewClaim], declaredGenre: String? = nil) -> String? {
        var support: [String: Int] = [:]
        var artists: [String: Set<String>] = [:]
        for track in tracks {
            for genre in Set(track.genres.compactMap(shorthand)) {
                support[genre, default: 0] += 1
                artists[genre, default: []].insert(track.artist)
            }
        }

        var favorites = Set([declaredGenre.flatMap(shorthand)].compactMap { $0 })
        var excluded = Set<String>()
        for claim in claims {
            let current = reviewedWord(claim.displayLabel)
            let original = reviewedWord(claim.termLabel ?? claim.label)
            if claim.correction != nil, original != current, let original {
                excluded.insert(original)
            }
            if claim.hidden || claim.answer == "no" || claim.answer == "neutral" {
                excluded.formUnion([original, current].compactMap { $0 })
            } else if claim.added || claim.correction != nil || claim.answer == "yes",
                      let favorite = favorite(in: normalize(claim.displayLabel)) {
                favorites.insert(favorite)
            }
        }

        let measured = support.keys.filter { genre in
            let count = support[genre, default: 0]
            return count >= 5 && count * 5 >= tracks.count * 2 && artists[genre, default: []].count >= 2
        }
        let declared = favorites.subtracting(excluded)
        let eligible = declared.isEmpty ? Set(measured).subtracting(excluded) : declared
        return eligible.sorted { left, right in
            let l = support[left, default: 0], r = support[right, default: 0]
            return l == r ? left < right : l > r
        }.first
    }

    private static func normalize(_ value: String) -> String {
        value.folding(options: [.diacriticInsensitive, .widthInsensitive], locale: Locale(identifier: "en_US_POSIX"))
            .lowercased().replacingOccurrences(of: "’", with: "'")
            .split(whereSeparator: \.isWhitespace).joined(separator: " ")
            .trimmingCharacters(in: CharacterSet(charactersIn: ".? "))
    }

    private static func favorite(in text: String) -> String? {
        for prefix in ["favorite music genre:", "my favorite music genre is ", "my favorite genre of music is "] where text.hasPrefix(prefix) {
            return shorthand(String(text.dropFirst(prefix.count)))
        }
        for suffix in [" is my favorite music genre", " is my favorite genre of music"] where text.hasSuffix(suffix) {
            return shorthand(String(text.dropLast(suffix.count)))
        }
        return nil
    }

    private static func reviewedWord(_ label: String) -> String? {
        let text = normalize(label)
        if let word = favorite(in: text) { return word }
        for prefix in ["do you like ", "do you enjoy ", "are you interested in ", "i like ", "i love "] where text.hasPrefix(prefix) {
            return shorthand(String(text.dropFirst(prefix.count)))
        }
        return shorthand(text)
    }

    private static let aliases = [
        "kpop": "KPOP", "koreanpop": "KPOP", "jpop": "JPOP", "japanesepop": "JPOP",
        "hiphop": "HIPHOP", "countrypop": "COUNTRYPOP", "synthpop": "SYNTHPOP",
        "classical": "CLASSIC", "westernclassical": "CLASSIC",
        "deathmetal": "DEATH", "heavymetal": "METAL", "blackmetal": "BLACK",
        "punkrock": "PUNK", "progressiverock": "PROG", "classicrock": "CLASSICROCK",
        "rhythmandblues": "R&B", "randb": "R&B", "drumandbass": "DNB", "drum&bass": "DNB",
        "electronicdancemusic": "EDM", "musicaltheatre": "MUSICAL", "musicaltheater": "MUSICAL"
    ]
    private static let broad: Set<String> = [
        "pop", "popular", "popularmusic", "mainstream", "mainstreampop", "top40", "chart", "charts",
        "music", "other", "unknown", "various", "general", "miscellaneous", "unclassified"
    ]

    private static func shorthand(_ value: String) -> String? {
        var name = normalize(value)
        if name.hasSuffix(" music") { name.removeLast(6) }
        guard !name.isEmpty, name.allSatisfy({ $0.isLetter || $0.isNumber || " -&".contains($0) }) else { return nil }
        let key = name.filter { $0 != " " && $0 != "-" }
        guard !broad.contains(key) else { return nil }
        if let alias = aliases[key] { return alias }
        guard !name.contains(" "), key.count <= 12, key.contains(where: \.isLetter) else { return nil }
        return key.uppercased()
    }
}
#endif
