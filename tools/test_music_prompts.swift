// swiftc -D DEBUG Written/Services/MusicPrompt.swift tools/test_music_prompts.swift -o /tmp/test-music-prompts
import Foundation

@main
enum TestMusicPrompts {
    typealias Track = MusicPrompt.Track

    struct Seeded: RandomNumberGenerator {
        var state: UInt64 = 42
        mutating func next() -> UInt64 {
            state = state &* 6364136223846793005 &+ 1442695040888963407
            return state
        }
    }

    static func main() {
        var rng = Seeded()
        let invalid = [Track(credit: "", title: "Song"), Track(credit: "Artist", title: " \n ")]
        precondition(MusicPrompt.Sampler(tracks: invalid).shuffle(using: &rng).isEmpty)
        let tracks = (0..<12).flatMap { i in
            [Track(credit: "Artist \(i)", title: "Song \(i)"),
             Track(credit: "Artist \(i)", title: "Encore \(i)")]
        }
        for count in 1...3 {
            let subset = Array(tracks.prefix(2 * count))
            let small = MusicPrompt.Sampler(tracks: subset + invalid + [
                Track(credit: " aRTist   0 ", title: " song 0 ")
            ])
            for _ in 0..<40 {
                let batch = small.shuffle(using: &rng)
                precondition(batch.map(\.tracks.count).max() == count)
                for p in batch {
                    precondition(p.tracks.allSatisfy(subset.contains))
                    precondition(Set(p.tracks.map(\.credit)).count == p.tracks.count)
                }
            }
        }

        let sampler = MusicPrompt.Sampler(tracks: tracks)
        var variants = Set<String>()
        var selected = Set<Track>()
        for _ in 0..<1_000 {
            let batch = sampler.shuffle(using: &rng)
            precondition(Set(batch.map(\.heading)) == Set(MusicPrompt.Heading.allCases))
            precondition(batch.map(\.tracks.count).sorted() == [1, 2, 3, 4])
            precondition(batch.filter { $0.format == .paragraph }.count == 2)
            precondition(Set(batch.map(\.format)).count == 3)
            precondition(Set(batch.flatMap(\.tracks).map(\.credit)).count == 10)
            for p in batch {
                selected.formUnion(p.tracks)
                variants.insert("\(p.heading.rawValue)|\(p.format)|\(p.tracks.count)")
                let lines = p.lines.map { $0.replacingOccurrences(of: "\u{00a0}", with: " ") }
                switch p.format {
                case .paragraph, .pairs:
                    precondition(lines == p.tracks.map { "\($0.credit) - \($0.title)" })
                case .artists: precondition(lines == p.tracks.map(\.credit))
                case .songs: precondition(lines == p.tracks.map(\.title))
                }
            }
        }
        precondition(variants.count == 64 && selected == Set(tracks))
        print("Passed 1,000 shuffles, 64 heading/format/count combinations and small-library checks.")
    }
}
