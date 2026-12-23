// swiftc -D WRITTEN_INTERNAL_RECALL Written/Services/ClaimReview.swift tools/test_claim_review.swift -o /tmp/claim-check
import Foundation

@main enum ClaimReviewChecks {
    static func main() throws {
        let receipt = String(repeating: "a", count: 64)
        let raw: [String: Any] = [
            "id": "K" + String(repeating: "1", count: 32), "kind": "interest",
            "reason": "Saved a tutorial.", "label": "Ceramics", "confidence": "tentative",
            "receipt": receipt, "evidence_count": 1, "answer": NSNull(),
            "hidden": true, "added": false, "question": false, "edited": true, "correction": "Pottery"
        ]
        func page(_ items: [[String: Any]], ready: Bool = true, unavailable: Bool = false) throws -> ClaimReviewPage {
            try ClaimReviewPage.decode([["payload": ["ready": ready, "unavailable": unavailable, "items": items]]])
        }
        var swipe = raw
        swipe["id"] = "Q" + String(repeating: "3", count: 24)
        swipe["answer"] = "neutral"
        swipe["question"] = true
        swipe["kind"] = "other"
        swipe["correction"] = NSNull()
        let pending = try page([swipe], ready: false)
        precondition(!pending.ready && pending.items.first?.kind == "question")
        precondition(pending.items.first?.answer == "neutral")
        let legacy = try page([swipe], ready: false, unavailable: true)
        precondition(legacy.unavailable)
        let claim = try page([raw]).items[0]
        precondition(claim.hidden && claim.label == "Ceramics" && claim.displayLabel == "Pottery")
        var supported = raw
        supported["correction"] = NSNull()
        supported["confidence"] = "supported"
        func status(_ attributes: [String: Any]) throws -> String {
            try page([supported.merging(attributes) { _, new in new }]).items[0].reviewStatus
        }
        let cases: [([String: Any], String)] = [
            ([:], "Supported"), (["confidence": "tentative"], "Tentative"),
            (["answer": "yes"], "True"), (["answer": "no"], "False"),
            (["answer": "neutral"], "I don’t care"),
            (["correction": "Pottery", "answer": "yes"], "Corrected"),
            (["id": "U" + String(repeating: "4", count: 32), "added": true], "You added")
        ]
        for (attributes, expected) in cases {
            let actual = try status(attributes)
            precondition(actual == expected)
        }
        precondition((try? page([raw, raw])) == nil)
        precondition((try? page([], unavailable: true)) == nil)
        func ranked(_ n: Int, _ label: String, _ lists: [String], _ score: Int?) -> [String: Any] {
            var row = supported
            row["id"] = "K" + String(format: "%032x", n)
            row["label"] = label
            row["hidden"] = false
            row["memory_lists"] = lists
            row["evidence_score"] = score
            return row
        }
        let both = ranked(1, "Ash", ["Performers", "Composers"], 72)
        let performer = ranked(2, "Bee", ["Performers", "Performers"], 72)
        let lower = ranked(3, "Cedar", ["Performers"], 33)
        var tentative = ranked(4, "Dove", ["Performers"], 99)
        tentative["confidence"] = "tentative"
        let noScore = ranked(5, "Elm", ["Performers"], nil)
        var corrected = ranked(6, "Finch", ["Performers"], 100)
        corrected["correction"] = "Other name"
        var hidden = ranked(7, "Secret", ["Performers"], 100)
        hidden["hidden"] = true
        var rejected = ranked(8, "Pear", ["Performers"], 100)
        rejected["answer"] = "no"
        var confirmed = ranked(10, "Zebra", ["Performers", "Composers"], 1)
        confirmed["answer"] = "yes"
        let listPage = try page([tentative, noScore, lower, performer, hidden, both, corrected, rejected, confirmed])
        let groups = listPage.memoryLists(matching: "")
        precondition(groups.map(\.title) == ["Composers", "Performers", "Your confirmations and edits", "Your answers"])
        precondition(groups[1].rows.map(\.claim.displayLabel) == ["Zebra", "Ash", "Bee", "Cedar", "Elm", "Dove"])
        precondition(groups[1].rows.map(\.rank) == [nil, 1, 1, 2, nil, 3])
        precondition(groups[0].rows[0].claim.reviewStatus == "True")
        precondition(groups[0].rows.map(\.claim) == Array(groups[1].rows.prefix(2)).map(\.claim))
        precondition(groups[0].rows.map(\.rank) == [nil, 1])
        precondition(groups[2].rows[0].claim.displayLabel == "Other name" && groups[2].rows[0].rank == nil)
        precondition(groups[3].rows[0].claim.reviewStatus == "False" && groups[3].rows[0].rank == nil)
        precondition(listPage.memoryLists(matching: "cedar").first?.rows.first?.rank == 2)
        precondition(listPage.memoryLists(matching: "secret").isEmpty)
        var old = ranked(9, "Older claim", [], nil)
        old.removeValue(forKey: "memory_lists")
        let oldPage = try page([old])
        precondition(oldPage.memoryLists(matching: "").first?.title == "Other interests")
        precondition(oldPage.memoryLists(matching: "").first?.rows.first?.rank == nil)
        // Archived place and public-person entries carry no visit action or creator role.
        var resident = ranked(11, "Lived in a city", ["Places"], 49)
        resident["kind"] = "experience"
        var vacation = ranked(12, "Visited a city", ["Travel experiences"], 52)
        vacation["kind"] = "experience"
        let historicalPage = try page([
            resident, vacation, ranked(13, "Presenter", ["People"], 60),
            ranked(14, "A title", ["Works & franchises"], 45),
            ranked(15, "A series", ["Franchises"], 47),
            ranked(16, "Creator", ["Influencers"], 70),
            ranked(17, "Learning", ["Concepts"], 70),
            ranked(18, "Another interest", ["An invented category"], 80),
            ranked(19, "A film", ["Works"], 46),
            ranked(20, "A saga", ["Works", "Franchises", "Works & franchises"], 48)
        ])
        let historical = historicalPage.memoryLists(matching: "")
        precondition(historical.map(\.title) == ["Influencers", "Works & franchises", "Travel experiences",
                                               "Other experiences", "Concepts", "Other interests"])
        precondition(historical[1].rows.map(\.claim.displayLabel) == ["A saga", "A series", "A film", "A title"])
        precondition(historical[1].rows.map(\.rank) == [1, 2, 3, 4])
        precondition(historicalPage.memoryLists(matching: "film").first?.rows.first?.rank == 3)
        precondition(historical[2].rows.map(\.claim.displayLabel) == ["Visited a city"])
        precondition(historical[3].rows.map(\.claim.displayLabel) == ["Lived in a city"])
        precondition(historical[5].rows.map(\.claim.displayLabel) == ["Another interest", "Presenter"])
        precondition(historical[5].rows.map(\.rank) == [1, 2])
        precondition((try? page([ranked(9, "Finch", ["Creators"], 150)])) == nil)
        for (field, value) in ["answer": "unknown", "id": "Kbad", "receipt": "bad"] {
            var bad = raw
            bad[field] = value
            precondition((try? page([bad])) == nil)
        }
        let row = ["id": "E" + receipt, "source": "video", "action": "saved", "date": "", "context": "陶芸"]
        let evidence = try ClaimEvidence.decode([["payload": ["evidence": [row]]]], for: claim)
        precondition(evidence.first?.context == "陶芸")
        precondition((try? ClaimEvidence.decode([["payload": ["evidence": [row, row]]]], for: claim)) == nil)
        do {
            _ = try ClaimEvidence.decode([], for: claim)
            preconditionFailure("A stale claim must refresh")
        } catch ClaimReviewError.changed {}
        let edit = UUID(), batch = UUID()
        let add = try ClaimReviewEdit.add(kind: "experience", label: "陶芸", editID: edit)
        let retry = try ClaimReviewEdit.add(kind: "experience", label: "陶芸", editID: edit)
        precondition(add.id == retry.id && add.value == retry.value && add.receipt.isEmpty)
        let request = add.arguments(importID: batch)
        precondition(request["p_edit_id"] as? String == edit.uuidString.lowercased())
        precondition(request["p_import_id"] as? String == batch.uuidString.lowercased())
        precondition(add.id == "U" + edit.uuidString.lowercased().replacingOccurrences(of: "-", with: ""))
        print("Claim review, private edits, stale evidence and retry checks passed")
    }
}
