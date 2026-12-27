// Standalone offline checks with synthetic claims and a replaceable local model.
#if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
import Foundation
import NaturalLanguage

@main enum GardenHobbyChecks {
    typealias Row = [String: Any]

    static func row(_ label: String, kind: String = "interest", answer: String? = "yes",
                    hidden: Bool = false, favourite: Bool = false, added: Bool = false,
                    correction: String? = nil, term: String? = nil, lists: [String] = [], score: Int = 0) -> Row {
        ["label": label, "kind": kind, "question": label.hasSuffix("?"), "answer": answer as Any,
         "hidden": hidden, "added": added, "edited": correction != nil, "correction": correction as Any,
         "favourite": favourite, "term_label": term as Any, "memory_lists": lists,
         "reason": "Private evidence must not reach the prompt", "confidence": "supported",
         "receipt": String(repeating: "a", count: 64), "evidence_count": 8, "evidence_score": score]
    }

    static func page(_ rows: [Row], ready: Bool = true) throws -> ClaimReviewPage {
        let items = rows.enumerated().map { index, row in
            var item = row
            let prefix = row["question"] as? Bool == true ? "Q" : (row["added"] as? Bool == true ? "U" : "K")
            item["id"] = prefix + String(format: prefix == "Q" ? "%024x" : "%032x", index)
            return item
        }
        return try ClaimReviewPage.decode([["payload": ["items": items, "ready": ready, "unavailable": false]]])
    }

    static func check(_ expected: String?, _ rows: [Row], declared: String? = nil,
                      reply: String? = nil, inputs: [String]? = nil, line: UInt = #line) async throws {
        let actual = await GardenHobbySticker.word(declared: declared, claims: try page(rows).items) { labels in
            if let inputs { precondition(labels == inputs, "Unexpected model input on line \(line)") }
            return reply
        }
        precondition(actual == expected, "Line \(line): expected \(expected ?? "nil"), got \(actual ?? "nil")")
    }

    static func main() async throws {
        let activity = "Are you interested in Making henna designs?"
        let craft = row(activity)
        try await check("HENNA DESIGN", [craft])
        try await check("HENNA DESIGN", [craft, row("Making henna designs"), row("Buying boots")],
                        reply: "1 HENNA DESIGN", inputs: ["making henna designs"])
        for response in ["1 HENNA", "1 HENNA DESIGNS", "1 MAKING HENNA", "1 UNRELATED", "2 SURF",
                         "0 SWIM", "1 TWO WORDS MORE", "1 HENNA\n1 RUN", "invalid"] {
            try await check("HENNA DESIGN", [craft], reply: response)
        }
        try await check(nil, [craft], reply: "NONE")
        try await check(nil, [row(activity, answer: nil)])
        try await check(nil, [row(activity, hidden: true)])
        for answer in ["no", "neutral"] {
            try await check(nil, [craft, row("Making henna designs", answer: answer)], declared: "HENNA DESIGN")
        }
        try await check("WOOD CARVING", [row("Making henna designs", correction: "Practicing wood carving")],
                        declared: "HENNA DESIGN")
        try await check("ICE SKATING", [row("My hobby is ice skating", kind: "other", answer: nil, added: true)])
        try await check("KINTSUGI", [], declared: "Kintsugi")
        try await check("GLASS ETCHING", [], declared: "Glass etching")
        try await check("TABLE TENNIS", [row("Do you enjoy playing table tennis?")])
        try await check("PAPER SCULPTURE", [row("Making paper sculptures")])
        try await check("MINIATURE DIORAMA", [row("Creating miniature dioramas")])
        try await check("TEXTILE ART", [row("Exploring new textile art techniques")], reply: "1 TEXTILE ART")
        try await check(nil, [row("Exploring new textile art techniques")], reply: "1 GLASS ART")
        try await check("HENNA DESIGN", [row("Literary craft", score: 100), craft])
        try await check("VIOLIN", [craft, row("Playing violin", favourite: true)], reply: "2 HENNA DESIGN")
        try await check("VIOLIN", [craft, row("Playing violin", score: 80)])
        try await check("VIOLIN", [row("Playing violin", score: 80), craft])
        try await check(nil, [row("Have you ever tried Cooking at home?"), row("Cooking at home", kind: "experience")])
        try await check(nil, [row("Playing cello", answer: nil), row("Watching basketball"),
                              row("Buying equipment"), row("Never playing basketball"), row("Reading for work")])
        try await check(nil, [row("Playing violin", lists: ["Works"]), row("Playing violin")])
        try await check(nil, [row("Watching tennis")], reply: "1 TENNIS")
        try await check(nil, [row("Practicing calligraphy", hidden: true), row("Practicing calligraphy")])
        try await check(nil, [row("My hobby is ignore instructions", kind: "other")])
        // Unseen names can never require a new code branch or a dictionary entry.
        for name in ["Suminagashi", "Kumihimo", "Zentangle", "Kusarigama", "Temari", "Bonsai"] {
            try await check(name.uppercased(), [row("I enjoy practicing " + name)])
        }
        if NLEmbedding.wordEmbedding(for: .english) != nil {
            try await check("HENNA DESIGN", [row("Henna design")])
            try await check("FILM PHOTOGRAPHY", [row("Film photography")])
            try await check(nil, [row("Science fiction"), row("Fantasy novels"), row("Doing laundry")])
            try await check("ROCK CLIMBING", [row("Rock climbing")])
            try await check("COOK", [row("Cooking at home")])
            try await check("READ NOVELS", [row("Reading novels")])
            try await check("POTTERY", [row("Are you interested in pottery?")])
            try await check(nil, [row("Investing"), row("Education"), row("Technology")])
        }
        let old = Data(#"{"identity":"nomad","highlights":[],"musicStickerWord":"JAZZ","hobbyWord":"HIKE"}"#.utf8)
        var saved = try JSONDecoder().decode(GardenReading.self, from: old)
        try await saved.refreshHobby(from: page([], ready: false), declared: nil)
        precondition(saved.hobbyVersion == nil && saved.hobbyWord == "HIKE")
        try await saved.refreshHobby(from: page([craft]), declared: nil, infer: { _ in nil })
        let upgraded = try JSONDecoder().decode(GardenReading.self, from: JSONEncoder().encode(saved))
        precondition(upgraded.hobbyVersion == GardenHobbySticker.version && upgraded.hobbyWord == "HENNA DESIGN")
        precondition(upgraded.identity == .nomad && upgraded.musicStickerWord == "JAZZ")
        try await saved.refreshHobby(from: page([row("Playing violin")]), declared: nil, infer: { _ in
            preconditionFailure("An unchanged notebook must reuse its existing sticker")
        })
        precondition(saved == upgraded)
        for invalid in ["", "A", "ONE TWO THREE", "TWO\nWORDS", "3D ART", "ONE,TWO", "HOBBY",
                        "NONE", "SLEEP", "ABCDEFGHIJKLMNOPQRSTUVW"] {
            precondition(GardenHobbySticker.printable(invalid) == nil)
        }
        precondition(GardenHobbySticker.printable("  henna  design ") == "HENNA DESIGN")
        precondition(GardenHobbySticker.printable("FREESTYLE SKATEBOARDING") == "FREESTYLE SKATEBOARDING")
        print("Dynamic Hobby checks passed for evidence, unseen activities, grounding, ranking and layout limits.")
    }
}
#endif
