// Stand-ins for authentication and transport. The profile service, caption
// composer, assertions reader and percentage code are compiled from the app.
import Foundation

enum AppConfig { static let semanticSurfacesEnabled = true }
enum Ontology {
    enum Domain: String { case general
        var sharedLine: String { "General" }
    }
    struct Weight: Equatable { let domain: Domain; let share: Double }
}
struct DistilledRecord {
    let name: String
    let genres: String
    let creator = "Singer", source = "apple_music", dataType = "library_song", itemID = "song"
    let isRemovedByUser = false
    func extraValue(_ key: String) -> String? { key == "genres" ? genres : nil }
}
enum Modality {
    case music
    var recordSources: Set<String> { ["apple_music"] }
}
actor SupabaseAuth {
    static let shared = SupabaseAuth()
    func currentUserID() -> String? { "reader" }
}

enum PostgREST {
    enum Failure: Error { case notSignedIn, server(Int, String?, String) }
    actor Requests {
        var hits: [String] = []
        func record(_ name: String) { hits.append(name) }
        func count(_ name: String) -> Int { hits.filter { $0 == name }.count }
    }
    static let requests = Requests()
    static let sample = [["label": "Jazz", "kind": "genre", "category": "genre", "hub": "hub:music"]]
    static func insert(_ path: String, body: [String: String], prefer: String) async throws -> [[String: Any]] {
        let id = body["target"]!
        let rpc = path.components(separatedBy: "/").last!
        await requests.record(rpc)
        switch rpc {
        case "match_card":
            if id == "denied" { return [] }
            var card: [String: Any] = ["photo_paths":["one", "two"], "display_name":"  Match  "]
            if id == "hit" { card["terms"] = sample }
            if id == "empty" { card["terms"] = [] as [[String:Any]] }
            return [card]
        case "match_profile": return [["school": " Fictional University "]]
        case "match_caption_terms":
            if id == "revoked" { return [] }
            return [["terms":sample]]
        default: fatalError("Unexpected RPC")
        }
    }
    static func callFunction(_ name: String) async throws -> [[String: Any]] {
        await requests.record(name)
        return []
    }
}

@main struct MatchChecks {
    typealias H = MatchHighlights
    static func main() async throws {
        if CommandLine.arguments.dropFirst().first == "--rank" {
            let signals = try JSONDecoder().decode([H.Signal].self, from: FileHandle.standardInput.readDataToEndOfFile())
            let withheld = Set(CommandLine.arguments.dropFirst(2).map { $0.lowercased() })
            let top = H.rank(signals) { !withheld.contains($0.kind.rawValue.lowercased() + "=" + $0.label.lowercased()) }
            FileHandle.standardOutput.write(try JSONEncoder().encode(top))
            return
        }
        let service = MatchProfileService.shared
        let noCard = try await service.profile(for: "denied")
        precondition(noCard == nil)
        for key in ["empty", "hit", "miss", "revoked"] {
            let profile = try await service.profile(for: key)!
            precondition(profile.photoPaths == ["one", "two"] && profile.name == "Match")
            precondition(profile.captions.isEmpty)
            let reads = await PostgREST.requests.count("list_assertions")
            let fills = await PostgREST.requests.count("match_caption_terms")
            precondition(reads == (key == "revoked" ? 2 : key == "miss" ? 1 : 0))
            precondition(fills == (key == "revoked" ? 1 : 0))
            let terms = try await service.captionTerms(for: profile)
            if key == "revoked" { precondition(terms == nil); continue }
            let lines = await service.composedCaptions(terms: terms!, count: 2)
            if key == "empty" { precondition(lines == nil) }
            else { precondition(lines?.count == 2 && lines![0]!.contains("Jazz") && lines![1] == nil) }
        }
        let facts = await service.details(for: "hit")
        precondition(facts?.school == "Fictional University" && facts?.bio == nil)

        let jazz = H.Keyword(label:"Jazz",kind:.musicGenre)
        let cats = H.Keyword(label:"Cats",kind:.concept)
        let fiction = H.Keyword(label:"Science fiction",kind:.workGenre)
        let signals: [H.Signal] = [
            .init(id:"a", weight:2, keywords:[jazz,cats,jazz]),
            .init(id:"b", weight:1, keywords:[fiction]),
            .init(id:"b", weight:1, keywords:[fiction]),
            .init(id:"c", weight:2, keywords:[]),
            .init(id:"d", weight:2, keywords:[jazz]),
            .init(id:"e", weight:1, keywords:[.init(label:"Zoology",kind:.concept)]),
            .init(id:"f", weight:.nan, keywords:[cats])
        ]
        let top = H.rank(signals)
        precondition(top.map(\.label) == ["Jazz","Cats","Science fiction"])
        precondition(top.map(\.share) == [0.375,0.125,0.125])
        precondition(top == H.rank(signals.reversed()))
        let after = H.rank(signals) { $0 != jazz }
        precondition(after.map(\.label) == ["Cats", "Science fiction", "Zoology"])
        precondition(after.map(\.share) == [0.125, 0.125, 0.125])
        let sameName: [H.Signal] = [
            .init(id: "one", weight: 3, keywords: [.init(label:"Pop",kind:.musicGenre)]),
            .init(id: "two", weight: 2, keywords: [.init(label:"K-pop",kind:.musicGenre)]),
            .init(id: "three", weight: 1, keywords: [.init(label:"Pop",kind:.concept)])
        ]
        let filtered = H.rank(sameName) { _ in true }
        precondition(filtered.first?.share == 2.0 / 6)
        for text in ["Pop", "  POP  ", "Ｐｏｐ", "Pop   music", "Soundtrack", "soundtracks", "OST", "原聲配樂"] {
            precondition(!TermPolicy.allowsTheme(text, kind: "music_genre"))
            precondition(TermPolicy.allowsTheme(text, kind: "artist"))
            precondition(BioTemplates.line(.genre, label: text) == nil)
            precondition(BioTemplates.line(.movie, label: text) != nil)
        }
        for text in ["K-pop", "J-Pop", "Mandopop", "Indie pop", "Anime soundtracks", "Pop/Rock"] {
            precondition(TermPolicy.allows(text, as: .musicGenre))
        }
        let generic = DistilledRecord(name: "Track one", genres: "Pop|Soundtrack")
        let specific = DistilledRecord(name: "Track two", genres: "Jazz|Pop")
        let bar = MusicHighlights.genreShare(in: [generic, specific, specific])
        precondition(bar.map(\.name) == ["Jazz", "Other"] && bar.map(\.fraction) == [0.25, 0.75])
        precondition(MusicHighlights.genreShare(in: [generic]).isEmpty)
        let broad = H.Keyword(label: "Soundtrack", kind: .musicGenre)
        let shared = H.rank([.init(id: "split", weight: 4, keywords: [broad, jazz]),
                             .init(id: "single", weight: 4, keywords: [broad])])
        precondition(shared == [.init(label: "Jazz", kind: .musicGenre, share: 0.25)])
        precondition(filtered.map(\.label) == ["K-pop", "Pop"] && filtered.last?.kind == .concept)
        precondition(H.rank([]).isEmpty)
        let topics = [
            DiscoveryService.BioTerm(label:"Fiction",kind:"genre",score:1,category:.other,hub:"hub:film_video",block:nil),
            DiscoveryService.BioTerm(label:"Botany",kind:"topic",score:3,category:.subject,hub:"hub:ideas_learning",block:nil)
        ]
        precondition(H.profile(topics).map(\.kind) == [.concept, .workGenre])
        precondition(H.profile(topics).map(\.share) == [0.75, 0.25])
        let heard = DiscoveryService.BioTerm(label:"Artist",kind:"creator",score:2,category:.performer,
                                               hub:"hub:music",block:"genre:jazz")
        let unknown = DiscoveryService.BioTerm(label:"Title",kind:"work",score:1,category:.movie,
                                                hub:"hub:film_video",block:"genre:hidden")
        let genre = DiscoveryService.BioTerm(label:"Jazz",kind:"genre",score:1,category:.genre,
                                              hub:"hub:music",block:"genre:jazz")
        precondition(H.profile([heard,unknown]).isEmpty)
        let cached = DiscoveryService.BioTerm(label:"Pop",kind:"genre",score:3,category:.genre,
                                               hub:"hub:music",block:"genre:pop")
        let context = DiscoveryService.BioTerm(label:"Other",kind:"context_only",score:3,category:.other,
                                                hub:nil,block:nil)
        let legacy = H.profile([cached, genre, cached])
        precondition(legacy == H.profile([context,genre]) && legacy.first?.share == 0.25)
        precondition(BioComposer.compose(viewer:nil, terms:[cached,genre]) ==
                     BioComposer.compose(viewer:nil, terms:[context,genre]))
        precondition(BioComposer.compose(viewer:nil, terms:[cached]).isEmpty)
        precondition(H.profile([heard,genre,heard,unknown]) == [.init(label:"Jazz",kind:.musicGenre,share:0.75)])
        print("PASS: card first, cache misses, revocation, empty deck, captions and profile shares")
    }
}
