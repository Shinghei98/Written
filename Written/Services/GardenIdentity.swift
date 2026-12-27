#if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
import Foundation
import ImageIO

enum GardenIdentity: String, CaseIterable, Codable, Sendable {
    case gunner, nomad

    var title: String {
        switch self {
        case .gunner: "Gunner"
        case .nomad: "Nomad"
        }
    }
}

/// RawRepresentable keeps older notebooks' single-string encoding. Every valid
/// label can have a stamp, including places without a bundled illustration.
struct GardenOriginStamp: RawRepresentable, Hashable, Codable, Sendable {
    static let version = 2
    let rawValue: String

    init?(rawValue: String) {
        let city = rawValue.precomposedStringWithCompatibilityMapping
        guard (1...64).contains(city.unicodeScalars.count),
              city.range(of: #"^\p{L}(?:[\p{L}\p{M} .’'\p{Pd}]*[\p{L}\p{M}])?\z"#,
                         options: .regularExpression) != nil else { return nil }
        let label = city.split(separator: " ").joined(separator: " ")
        guard !["city", "unknown", "unsure", "unclear", "none", "undetermined", "not sure", "not known", "not provided"]
            .contains(label.lowercased()) else { return nil }
        self.rawValue = label
    }

    // Preserve spelling for printing. Fold common variations only for matching
    // a veto, a repeated declaration or an available illustration.
    private var key: String {
        rawValue.folding(options: [.caseInsensitive, .diacriticInsensitive],
                         locale: Locale(identifier: "en_US_POSIX")).filter(\.isLetter)
    }

    struct Edition: Decodable {
        let city: String
        let country: String
        let asset: String

        static let bundled: [Self] = {
            var url = Bundle.main.url(forResource: "origin-art", withExtension: "json")
            #if os(macOS)
            // The standalone notebook test has no app bundle.
            if url == nil {
                url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
                    .appendingPathComponent("Resources/origin-art.json")
            }
            #endif
            guard let url, let data = try? Data(contentsOf: url) else { return [] }
            return (try? JSONDecoder().decode([Self].self, from: data)) ?? []
        }()
    }

    /// The catalog is an artwork cache only. Adding an edition never grants a stamp.
    func asset(in country: String?, catalog: [Edition] = Edition.bundled) -> String? {
        let matches = catalog.filter { entry in
            (country == nil || entry.country == country) && Self(rawValue: entry.city)?.key == key
        }
        // Legacy city-only declarations cannot disambiguate two countries.
        return matches.count == 1 ? matches.first?.asset : nil
    }

    /// A deliberate Biographics save supersedes older free-text answers and
    /// prepared artwork. A deletion stays empty even if a previous claim remains.
    static func confirmed(on page: ClaimReviewPage, declared: String? = nil) -> Self? {
        guard page.ready, !page.unavailable else { return nil }
        switch page.originSource {
        case .user:
            guard GardenOriginArtwork.validCountry(page.originCountry), let city = page.originCity else { return nil }
            return Self(rawValue: city)
        case .cleared:
            return nil
        case .empty, .inferred, nil:
            return resolve(page.items, declared: declared)
        }
    }

    /// The worker supplies an already matched city. It is only a fallback for
    /// this artwork and must never count as a positive answer in Memories.
    static func resolve(_ items: [ReviewClaim], declared: String? = nil, inferred: String? = nil) -> Self? {
        var confirmed: [String: Self] = [:]
        var withheld = Set<String>()
        for item in items {
            let origin = place(in: item.displayLabel)
            if item.correction != nil, let old = place(in: item.label), old.key != origin?.key {
                withheld.insert(old.key)
            }
            if item.hidden || item.answer == "no" || item.answer == "neutral" {
                if let origin { withheld.insert(origin.key) }
                // A rejected visit or a hidden place name may veto artwork,
                // but can never establish where someone grew up.
                for label in [item.termLabel, item.label, item.correction].compactMap({ $0 }) {
                    withheld.formUnion(vetoKeys(in: label))
                }
            } else if let origin, item.added || item.correction != nil || item.answer == "yes" {
                confirmed[origin.key] = origin
            }
        }
        if confirmed.isEmpty, let city = declared ?? inferred, let stamp = Self(rawValue: city) {
            confirmed[stamp.key] = stamp
        }
        let eligible = confirmed.filter { !withheld.contains($0.key) }
        return eligible.count == 1 ? eligible.values.first : nil
    }

    private static func vetoKeys(in label: String) -> [String] {
        let text = label.replacingOccurrences(of: #"(?i)^have you (?:ever been to|visited) "#,
                                             with: "", options: .regularExpression)
        // Bilingual visit questions carry the local spelling in parentheses.
        return text.components(separatedBy: "(").compactMap {
            Self(rawValue: $0.trimmingCharacters(in: CharacterSet(charactersIn: " ?.)")))?.key
        }
    }

    // The review page carries free-text additions and edits. Match the whole
    // declaration so a visit, a school address or a mention cannot pick a stamp.
    private static func place(in label: String) -> Self? {
        let text = label.precomposedStringWithCompatibilityMapping.split(separator: " ").joined(separator: " ")
        let normalized = text.lowercased().replacingOccurrences(of: "’", with: "'")
        let prefixes = text.hasSuffix("?") ? ["are you from ", "are you originally from ", "did you grow up in "]
            : ["hometown:", "my hometown is ", "i grew up in ", "grew up in ", "i am from ", "i'm from ",
               "i am originally from ", "i'm originally from "]
        guard let prefix = prefixes.first(where: normalized.hasPrefix) else { return nil }
        var city = text.dropFirst(prefix.count).trimmingCharacters(in: .whitespaces)
        if city.last == "." || city.last == "?" { city.removeLast() }
        guard city.lowercased().range(of: #"\b(and|but|or|now|until|currently|moved)\b| (university|college|school)$"#,
                                      options: .regularExpression) == nil else { return nil }
        return Self(rawValue: city)
    }
}

/// Artwork belongs to the current owner-checked review only. It may arrive after the
/// first reveal, and the same city name can describe places in different countries.
struct GardenOriginArtwork: Equatable, Sendable {
    let stamp: GardenOriginStamp
    let country: String
    let image: CGImage?

    var awaitingPrint: Bool { image == nil && stamp.asset(in: country) == nil }

    enum Update {
        case cleared, replaced, printed(GardenOriginArtwork)
    }

    /// A print can outlive the first reveal or an app suspension. Check immediately
    /// when the sticker page returns and follow just this city while it's visible.
    @MainActor func follow(
        fetch: () async throws -> (city: String, country: String, png: String?)?,
        wait: (Int) async throws -> Void = { try await Task.sleep(for: .seconds($0)) }
    ) async throws -> Update {
        var interval = 10
        var failures = 0
        while true {
            try Task.checkCancellation()
            let result: (city: String, country: String, png: String?)?
            do {
                result = try await fetch()
            } catch is CancellationError {
                throw CancellationError()
            } catch {
                try Task.checkCancellation()
                guard failures < 3 else { throw error }
                failures += 1
                try await wait(failures == 1 ? 2 : failures == 2 ? 10 : 30)
                continue
            }
            try Task.checkCancellation()
            guard let result else { return .cleared }
            guard matches(city: result.city, country: result.country) else { return .replaced }
            if let png = result.png {
                guard let art = filled(with: png) else { throw URLError(.badServerResponse) }
                return .printed(art)
            }
            failures = 0
            try await wait(interval)
            interval = min(interval + 10, 60)
        }
    }

    func matches(city: String, country: String) -> Bool {
        self.country == country && stamp.rawValue.caseInsensitiveCompare(city) == .orderedSame
    }

    func filled(with png: String) -> Self? {
        guard let image = GardenStickerPNG.decode(png, width: 384, height: 576)?.image else { return nil }
        return Self(stamp: stamp, country: country, image: image)
    }

    private init(stamp: GardenOriginStamp, country: String, image: CGImage) {
        self.stamp = stamp
        self.country = country
        self.image = image
    }

    static func validCountry(_ country: String?) -> Bool {
        guard let country, country.utf8.count == 2,
              country.utf8.allSatisfy({ (65...90).contains($0) }) else { return false }
        return Locale.Region.isoRegions.contains { $0.identifier == country }
    }

    init?(stamp: GardenOriginStamp, page: ClaimReviewPage) {
        guard page.ready, !page.unavailable, let city = page.originCity,
              let candidate = GardenOriginStamp(rawValue: city),
              candidate.rawValue.caseInsensitiveCompare(stamp.rawValue) == .orderedSame,
              let code = page.originCountry, Self.validCountry(code) else { return nil }
        self.stamp = stamp
        country = code
        image = page.originArt.flatMap { GardenStickerPNG.decode($0, width: 384, height: 576)?.image }
    }
}

enum GardenStickerPNG {
    static func decode(_ text: String, width: Int, height: Int) -> (image: CGImage, png: Data)? {
        // Bound bytes and pixels before asking ImageIO to decompress the print.
        let limit = 1_048_576
        guard text.utf8.count <= (limit + 2) / 3 * 4,
              let data = Data(base64Encoded: text), data.count <= limit,
              data.starts(with: [137, 80, 78, 71, 13, 10, 26, 10]),
              data.suffix(12).elementsEqual([0, 0, 0, 0, 73, 69, 78, 68, 174, 66, 96, 130]),
              let source = CGImageSourceCreateWithData(data as CFData, nil),
              CGImageSourceGetCount(source) == 1,
              let info = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
              info[kCGImagePropertyPixelWidth] as? Int == width,
              info[kCGImagePropertyPixelHeight] as? Int == height,
              let image = CGImageSourceCreateImageAtIndex(source, 0, [kCGImageSourceShouldCacheImmediately: true] as CFDictionary),
              CGImageSourceGetStatusAtIndex(source, 0) == .statusComplete,
              [.first, .last, .premultipliedFirst, .premultipliedLast].contains(image.alphaInfo)
        else { return nil }
        return (image, data)
    }
}

/// A private illustration choice, never a new assertion about the person.
struct GardenReading: Codable, Equatable, Sendable {
    let identity: GardenIdentity
    let highlights: [String]
    var originStamp: GardenOriginStamp? = nil
    var originVersion: Int? = nil
    // A matched guess belongs only to the active review. Never write it to a notebook.
    var inferredOrigin: GardenOriginStamp? = nil
    var originArtwork: GardenOriginArtwork? = nil
    var musicStickerWord: String? = nil
    var musicVersion: Int? = nil
    var hobbyWord: String? = nil
    // Older notebooks predate open-vocabulary selection and can be upgraded in place.
    var hobbyVersion: Int? = nil
    var petWatercolor: Data? = nil
    var nomadNote: String? = nil

    // Reauthorize generated watercolors for this import on each open.
    private enum CodingKeys: String, CodingKey {
        case identity, highlights, originStamp, originVersion, musicStickerWord, musicVersion, hobbyWord, hobbyVersion, nomadNote
    }

    var notebookParagraphs: [String] {
        var paragraphs: [String] = []
        switch identity {
        case .nomad:
            let prepared = nomadNote?.trimmingCharacters(in: .whitespacesAndNewlines)
            if let prepared, !prepared.isEmpty {
                paragraphs.append(prepared)
            } else {
                // Shared campus copy can stand alone until a destination list is prepared.
                paragraphs.append("Two hours after finals and you’re spotted at Lambert Airport again. The lack of direct flights never stops you from following your nomadic spirit.")
            }
        case .gunner:
            paragraphs.append("Gunner is the friend who puts in the hours and comes back tomorrow to try again.")
            if !highlights.isEmpty {
                let themes = highlights.map {
                    $0.prefix(2).allSatisfy(\.isUppercase) ? $0 : $0.lowercased()
                }.formatted(.list(type: .and))
                paragraphs.append("Your answers about \(themes) brought Gunner to mind.")
            }
        }
        return paragraphs + ["With love,\nWritten"]
    }

    static func resolve(_ page: ClaimReviewPage, keeping drawn: GardenIdentity? = nil) -> GardenReading {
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
        var result = GardenReading(identity: drawn ?? .nomad, highlights: [])
        var best = 0
        for identity in GardenIdentity.allCases where drawn == nil || drawn == identity {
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
        result.originStamp = GardenOriginStamp.confirmed(on: page)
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
