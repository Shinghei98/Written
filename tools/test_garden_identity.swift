// swiftc -D WRITTEN_INTERNAL_RECALL Written/Services/{ClaimReview,GardenIdentity,GardenMusicSticker}.swift tools/test_garden_identity.swift -o /tmp/garden-check && /tmp/garden-check
#if WRITTEN_INTERNAL_RECALL
import Foundation

@main enum GardenIdentityChecks {
    typealias Row = [String: Any]

    static func row(_ label: String, kind: String = "interest", answer: String? = nil,
                    count: Int = 1, confidence: String = "supported", hidden: Bool = false,
                    added: Bool = false, correction: String? = nil) -> Row {
        ["kind": kind, "label": label, "question": label.hasSuffix("?"),
         "reason": "Studying, travel and chemistry", "confidence": confidence,
         "receipt": String(repeating: "a", count: 64), "evidence_count": count,
         "answer": answer as Any, "hidden": hidden, "added": added, "edited": correction != nil,
         "correction": correction as Any]
    }

    static func page(_ rows: [Row], ready: Bool = true, unavailable: Bool = false) throws -> ClaimReviewPage {
        let items = rows.enumerated().map { index, row in
            var item = row
            let prefix = row["question"] as? Bool == true ? "Q" : (row["added"] as? Bool == true ? "U" : "K")
            item["id"] = prefix + String(format: prefix == "Q" ? "%024x" : "%032x", index)
            return item
        }
        return try ClaimReviewPage.decode([["payload": ["items": items, "ready": ready,
                                                        "unavailable": unavailable]]])
    }

    static func resolve(_ rows: [Row], ready: Bool = true, unavailable: Bool = false) throws -> GardenReading {
        GardenReading.resolve(try page(rows, ready: ready, unavailable: unavailable))
    }

    static func checkMusicSticker() throws {
        func check(_ expected: String?, _ tags: [[String]], claims: [Row] = [], artistCount: Int = 2) throws {
            let tracks = tags.enumerated().map { index, genres in
                GardenMusicSticker.Track(artist: "artist \(index % artistCount)", genres: Set(genres))
            }
            let result = GardenMusicSticker.word(tracks: tracks, claims: try page(claims).items)
            precondition(result == expected, "Expected \(String(describing: expected)), got \(String(describing: result))")
        }

        let kpop = Array(repeating: ["Pop", "K-pop", "Korean Pop"], count: 5)
        try check("KPOP", kpop + Array(repeating: [], count: 7))
        try check(nil, kpop + Array(repeating: [], count: 8))
        try check(nil, Array(kpop.prefix(4)))
        try check(nil, kpop, artistCount: 1)
        try check(nil, Array(repeating: ["Pop music", "Top 40"], count: 15))
        try check("CLASSIC", Array(repeating: ["Classical music"], count: 5))
        try check("DEATH", Array(repeating: ["Death metal"], count: 5))
        try check("JAZZ", kpop + Array(repeating: ["Jazz"], count: 6))
        try check("JAZZ", kpop, claims: [row("Favorite music genre: Jazz", added: true)])
        try check("JAZZ", [], claims: [row("My favorite music genre is Jazz", answer: "yes")])
        try check(nil, [], claims: [row("Do you like K-pop?", answer: "yes")])
        try check(nil, [], claims: [row("Favorite music genre: K-pop")])
        try check(nil, kpop, claims: [row("K-pop", hidden: true)])
        try check(nil, kpop, claims: [row("Do you like K-pop?", answer: "no")])
        try check(nil, kpop, claims: [row("K-pop", answer: "neutral")])
        try check("JAZZ", kpop, claims: [row("Favorite music genre: K-pop", correction: "Favorite music genre: Jazz")])
        print("Music sticker checks passed for genre concentration, labels, favorites and review decisions.")
    }

    static func main() throws {
        try checkMusicSticker()
        precondition(Set(GardenIdentity.allCases) == [.gunner, .nomad])
        let fallback = GardenReading(identity: .nomad, highlights: [])
        var nomad = GardenReading(identity: .nomad, highlights: ["Exploring"])
        let note = "Two hours after finals and you’re spotted at Lambert Airport again. The lack of direct flights never stops you from following your nomadic spirit."
        let preparedBody = note + " Oslo, Kyoto… do you ever unpack?"
        nomad.nomadNote = preparedBody
        precondition(nomad.notebookParagraphs == [preparedBody, "With love,\nWritten"])
        precondition(fallback.notebookParagraphs == [note, "With love,\nWritten"])
        let hongKong = row("Hometown: Hong Kong", kind: "other", added: true)
        let texas = row("Are you from Texas?", answer: "yes")
        let stamp = try resolve([hongKong, row("Chemistry", answer: "yes")])
        precondition(stamp.originStamp == .hongKong && stamp.identity == .gunner)
        let stateOnly = try resolve([texas])
        precondition(stateOnly.originStamp == .texas && stateOnly.identity == .nomad)
        let visitOnly = try resolve([row("Have you ever been to Hong Kong?", answer: "yes"),
                                     row("Studying in Texas", added: true)])
        precondition(visitOnly.originStamp == nil)
        for rows in [[hongKong, texas], [texas, row("I grew up in Texas", hidden: true)],
                     [row("Are you from Texas?")], [row("I grew up in Paris", added: true)]] {
            let reading = try resolve(rows)
            precondition(reading.originStamp == nil)
        }
        let corrected = try resolve([hongKong, row("Hometown: Hong Kong", correction: "Hometown: Texas")])
        precondition(corrected.originStamp == .texas)
        let yes = row("Do you enjoy ＣＨＥＭＩＳＴＲＹ?", answer: "yes", count: 0)
        let preview = try resolve([yes], ready: false)
        precondition(preview == GardenReading(identity: .gunner, highlights: ["Chemistry"]))
        let legacy = try resolve([yes, row("Hiking")], ready: false, unavailable: true)
        precondition(legacy == preview)
        let supported = try resolve([row("Curiosity", kind: "other"), row("Research"),
                                     row("MCAT", confidence: "Automatically verified"),
                                     row("Hiking", kind: "experience")])
        precondition(supported == fallback)
        let experience = try resolve([row("Have you ever tried hiking?", answer: "yes")])
        precondition(experience == GardenReading(identity: .nomad, highlights: ["Hiking"]))
        let chemistry = ["Have you ever studied chemistry?", "Are you interested in chemistry?", "Do you enjoy chemistry?"]
        for positive in chemistry {
            for other in chemistry {
                for answer in ["no", "neutral"] {
                    let reading = try resolve([row(positive, answer: "yes"), row(other, answer: answer)])
                    precondition(reading == (positive == other ? fallback : preview))
                }
                let hidden = try resolve([row(positive, answer: "yes"), row(other, hidden: true)])
                precondition(hidden == fallback)
            }
        }
        let sameAction = try resolve([row("Have you studied chemistry?", answer: "no"),
                                      row("Have you ever studied chemistry?", answer: "yes")])
        precondition(sameAction == fallback)
        let hiddenTopic = try resolve([row("ＣＨＥＭＩＳＴＲＹ", hidden: true),
                                       row("Have you ever taken a class in chemistry?", answer: "yes"),
                                       row("Biology", answer: "yes")])
        precondition(hiddenTopic == GardenReading(identity: .gunner, highlights: ["Biology"]))
        let visit = try resolve([row("Have you ever been to Oslo?", answer: "yes"),
                                 row("Have you ever been to Nantes?", answer: "no")])
        precondition(visit == GardenReading(identity: .nomad, highlights: ["Places you’ve visited"]))
        let lesson = try resolve([row("Have you ever taken a class in bookbinding?", answer: "yes")])
        precondition(lesson == GardenReading(identity: .gunner, highlights: ["Taking a class"]))
        let personal = try resolve([row("MCAT prep", kind: "other", answer: "yes",
                                        confidence: "tentative")])
        precondition(personal == GardenReading(identity: .gunner, highlights: ["MCAT prep"]))

        let bulk = (0..<100).map { _ in row("Travel", count: 1_000) }
        let repeated = try resolve(bulk + [row("Camping"), row("Road trips"), yes])
        precondition(repeated == preview)
        let unconfirmed = try resolve(bulk)
        precondition(unconfirmed == fallback)
        let mixed = bulk + [row("Chemistry", answer: "yes"), row("Studying", answer: "yes"),
                            row("Travel", answer: "yes"), row("Hiking", answer: "yes"),
                            row("Other cultures", answer: "yes")]
        let diverse = try resolve(mixed)
        let reversed = try resolve(mixed.reversed())
        precondition(diverse == reversed && diverse.identity == .nomad && diverse.highlights.count == 2)
        let equal = [row("Chemistry", answer: "yes"), row("Camping", answer: "yes")]
        let tie = try resolve(equal)
        let reordered = try resolve(equal.reversed())
        precondition(tie == reordered && tie.identity == .nomad)
        let aliases = try resolve(equal + [row("Physics", answer: "yes"), row("Biology", answer: "yes"),
                                           row("Travel", answer: "yes")])
        precondition(aliases == GardenReading(identity: .nomad, highlights: ["Camping", "Travel"]))

        let edited = try resolve([row("Travel", confidence: "tentative", correction: "MCAT"),
                                  row("Travel", answer: "yes"), row("Learning", count: 0, added: true)])
        precondition(edited == GardenReading(identity: .gunner, highlights: ["Learning", "MCAT"]))
        let blocked = try resolve([row("Do you like studying?", answer: "no"), row("Studying", answer: "yes"),
                                   row("Are you interested in learning?", answer: "neutral"),
                                   row("Chemistry", hidden: true, added: true),
                                   row("Travel", confidence: "tentative"),
                                   row("Have you ever bought chemistry?", answer: "yes"),
                                   row("I avoid concerts", added: true), row("Cartography"),
                                   row("Email someone about studying", added: true)])
        precondition(blocked == fallback)
        let pending = try resolve([row("MCAT")], ready: false)
        let empty = try resolve([])
        precondition(pending == fallback && empty == fallback)
        let revised = try page([row("Travel", answer: "yes"), row("Chemistry", hidden: true)])
        let reopened = GardenReading.resolve(revised, keeping: .gunner)
        precondition(reopened == GardenReading(identity: .gunner, highlights: []))
        let mixedPage = try page(mixed)
        let revisited = GardenReading.resolve(mixedPage, keeping: .nomad)
        precondition(revisited == diverse)
        print("Gunner and Nomad checks passed for confirmed answers, edits, hidden topics, repetition, ties and fallback.")
    }
}
#endif
