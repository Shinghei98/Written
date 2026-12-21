// swiftc -D WRITTEN_INTERNAL_RECALL Written/Services/{ClaimReview,GardenIdentity}.swift tools/test_garden_identity.swift -o /tmp/garden-check && /tmp/garden-check
#if WRITTEN_INTERNAL_RECALL
import Foundation

@main enum GardenIdentityChecks {
    typealias Row = [String: Any]

    static func row(_ label: String, kind: String = "interest", answer: String? = nil,
                    count: Int = 1, confidence: String = "supported", hidden: Bool = false,
                    added: Bool = false, correction: String? = nil) -> Row {
        ["kind": kind, "label": label, "question": label.hasSuffix("?"),
         "reason": "Creative writing, photography and poetry", "confidence": confidence,
         "receipt": String(repeating: "a", count: 64), "evidence_count": count,
         "answer": answer as Any, "hidden": hidden, "added": added, "edited": correction != nil,
         "correction": correction as Any]
    }

    static func resolve(_ rows: [Row], ready: Bool = true, unavailable: Bool = false) throws -> GardenReading {
        let items = rows.enumerated().map { index, row in
            var item = row
            let prefix = row["question"] as? Bool == true ? "Q" : (row["added"] as? Bool == true ? "U" : "K")
            item["id"] = prefix + String(format: prefix == "Q" ? "%024x" : "%032x", index)
            return item
        }
        let page = try ClaimReviewPage.decode([["payload": ["items": items, "ready": ready,
                                                              "unavailable": unavailable]]])
        return GardenReading.resolve(page)
    }

    static func main() throws {
        let fallback = GardenReading(identity: .bloom, highlights: [])
        let yes = row("Do you enjoy ＰＯＴＴＥＲＹ?", answer: "yes", count: 0)
        let preview = try resolve([yes], ready: false)
        precondition(preview == GardenReading(identity: .magician, highlights: ["Pottery"]))
        let legacy = try resolve([yes, row("Hiking")], ready: false, unavailable: true)
        precondition(legacy == preview)
        let supported = try resolve([row("Storytelling", kind: "other"), row("Cooking"),
                                     row("Music", confidence: "Automatically verified"),
                                     row("Hiking", kind: "experience")])
        precondition(supported == fallback)
        let experience = try resolve([row("Have you ever tried hiking?", answer: "yes")])
        precondition(experience == GardenReading(identity: .world, highlights: ["Hiking"]))
        let pottery = ["Have you ever tried pottery?", "Are you interested in pottery?", "Do you enjoy pottery?"]
        for positive in pottery {
            for other in pottery {
                for answer in ["no", "neutral"] {
                    let reading = try resolve([row(positive, answer: "yes"), row(other, answer: answer)])
                    precondition(reading == (positive == other ? fallback : preview))
                }
                let hidden = try resolve([row(positive, answer: "yes"), row(other, hidden: true)])
                precondition(hidden == fallback)
            }
        }
        let sameAction = try resolve([row("Have you tried pottery?", answer: "no"),
                                      row("Have you ever tried pottery?", answer: "yes")])
        precondition(sameAction == fallback)
        let hiddenTopic = try resolve([row("ＰＯＴＴＥＲＹ", hidden: true),
                                       row("Have you ever taken a class in pottery?", answer: "yes"),
                                       row("Ceramics", answer: "yes")])
        precondition(hiddenTopic == GardenReading(identity: .magician, highlights: ["Ceramics"]))
        let visit = try resolve([row("Have you ever been to Oslo?", answer: "yes"),
                                 row("Have you ever been to Nantes?", answer: "no")])
        precondition(visit == GardenReading(identity: .world, highlights: ["Places you’ve visited"]))
        let lesson = try resolve([row("Have you ever taken a class in bookbinding?", answer: "yes")])
        precondition(lesson == GardenReading(identity: .magician, highlights: ["Taking a class"]))
        let personal = try resolve([row("Bringing people together", kind: "other", answer: "yes",
                                        confidence: "tentative")])
        precondition(personal.identity == .sun)

        let bulk = (0..<100).map { _ in row("Jazz", count: 1_000) }
        let repeated = try resolve(bulk + [row("Classical music"), row("Poetry"), row("Painting"), yes])
        precondition(repeated == preview)
        let unconfirmed = try resolve(bulk)
        precondition(unconfirmed == fallback)
        let mixed = bulk + [row("Music", answer: "yes"), row("Travel", answer: "yes"),
                            row("Hiking", answer: "yes"), row("Language learning", answer: "yes")]
        let diverse = try resolve(mixed)
        let reversed = try resolve(mixed.reversed())
        precondition(diverse == reversed && diverse.identity == .world && diverse.highlights.count == 2)
        let equal = [row("K-pop", answer: "yes"), row("Camping", answer: "yes")]
        let tie = try resolve(equal)
        let reordered = try resolve(equal.reversed())
        precondition(tie == reordered && tie.identity == .world)

        let edited = try resolve([row("Baking", confidence: "tentative", correction: "Karaoke"),
                                  row("Dinner parties", count: 0, added: true)])
        precondition(edited == GardenReading(identity: .sun, highlights: ["Dinner parties", "Karaoke"]))
        let blocked = try resolve([row("Do you like painting?", answer: "no"), row("Painting", answer: "yes"),
                                   row("Are you interested in music?", answer: "neutral"),
                                   row("Photography", hidden: true, added: true),
                                   row("Karaoke", count: 0), row("Travel", confidence: "tentative"),
                                   row("Have you ever bought pottery?", answer: "yes"),
                                   row("I avoid concerts", added: true), row("Cartography"),
                                   row("Email someone about creative writing")])
        precondition(blocked == fallback)
        let pending = try resolve([row("Drawing")], ready: false)
        let empty = try resolve([])
        precondition(pending == fallback && empty == fallback)
        print("Garden reading checks passed for direct answers, unconfirmed claims, edits, repetition and fallback.")
    }
}
#endif
