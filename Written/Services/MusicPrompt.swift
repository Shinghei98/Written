#if DEBUG
import Foundation

/// A private preview. Keep credits attached to the track they came from.
struct MusicPrompt: Equatable {
    enum Heading: String, CaseIterable {
        case iPod = "My iPod playlist"
        case walkman = "My Walkman playlist"
        case box = "My music box"
        case karaoke = "My carpool-karaoke go-to"
    }

    enum Format: CaseIterable {
        case paragraph, artists, songs, pairs
    }

    /// Credit can be the performing artist or the credited composer.
    struct Track: Decodable, Hashable {
        let credit: String
        let title: String

        // Keep the separator with the adjoining words at phone widths.
        var pair: String { "\(credit)\u{00a0}-\u{00a0}\(title)" }
    }

    let heading: Heading
    let format: Format
    let tracks: [Track]

    var lines: [String] {
        switch format {
        case .paragraph, .pairs: return tracks.map(\.pair)
        case .artists: return tracks.map(\.credit)
        case .songs: return tracks.map(\.title)
        }
    }

    struct Sampler {
        private let artists: [[Track]]

        init(tracks: [Track]) {
            // Sample credits uniformly. An artist with 40 tracks still gets one ticket.
            func clean(_ s: String) -> String {
                s.split(whereSeparator: \.isWhitespace).joined(separator: " ")
            }
            var grouped = [String: [Track]]()
            var seen = Set<Track>()
            for track in tracks {
                let credit = clean(track.credit), title = clean(track.title)
                guard !credit.isEmpty, !title.isEmpty else { continue }
                let key = credit.precomposedStringWithCompatibilityMapping.lowercased()
                if seen.insert(Track(credit: key, title: title.lowercased())).inserted {
                    grouped[key, default: []].append(Track(credit: credit, title: title))
                }
            }
            artists = grouped.keys.sorted().compactMap { grouped[$0] }
        }

        func shuffle() -> [MusicPrompt] {
            var rng = SystemRandomNumberGenerator()
            return shuffle(using: &rng)
        }

        /// Sample without replacement across the four examples, so each position
        /// gets a random heading, size and layout while the set shows the full range.
        func shuffle(using rng: inout some RandomNumberGenerator) -> [MusicPrompt] {
            guard !artists.isEmpty else { return [] }
            let sizes = Array(1...min(4, artists.count)).shuffled(using: &rng)
            let lists = [Format.artists, .songs, .pairs].shuffled(using: &rng)
            let formats = [Format.paragraph, .paragraph, lists[0], lists[1]].shuffled(using: &rng)
            let pool = artists.shuffled(using: &rng)
            var next = 0
            return Heading.allCases.shuffled(using: &rng).enumerated().map { index, heading in
                let tracks = (0..<sizes[index % sizes.count]).map { _ in
                    defer { next += 1 }
                    // Each group contains at least one complete credit/title pair.
                    return pool[next % pool.count].randomElement(using: &rng)!
                }
                return MusicPrompt(heading: heading, format: formats[index], tracks: tracks)
            }
        }
    }
}
#endif
