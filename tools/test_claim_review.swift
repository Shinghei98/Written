// swiftc -D WRITTEN_INTERNAL_RECALL Written/Services/{TermPolicy,ReviewedTerms,ClaimReview}.swift tools/test_claim_review.swift -o /tmp/claim-check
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
            (["answer": "yes", "hidden": false, "favourite": true], "Favourite"),
            (["answer": "neutral"], "I don’t care"),
            (["correction": "Pottery", "answer": "yes"], "Corrected"),
            (["id": "U" + String(repeating: "4", count: 32), "added": true], "You added")
        ]
        for (attributes, expected) in cases {
            let actual = try status(attributes)
            precondition(actual == expected)
        }
        precondition((try? page([raw, raw])) == nil)
        precondition((try? page([swipe.merging(["favourite": true]) { _, new in new }])) == nil)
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
        let legacyGenres = try page([ranked(100, "Pop", ["Concepts"], 100),
                                     ranked(101, "Soundtrack", ["Concepts"], 80),
                                     ranked(102, "K-pop", ["Concepts"], 35),
                                     ranked(103, "Pop", ["Works & franchises"], 75)])
        precondition(legacyGenres.items.count == 4)
        precondition(Set(legacyGenres.memoryLists(matching: "").flatMap { $0.rows.map(\.label) }) == ["K-pop", "Pop"])
        precondition(legacyGenres.memoryLists(matching: "soundtrack").isEmpty)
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
        precondition(groups[1].rows.map(\.label) == ["Zebra", "Ash", "Bee", "Cedar", "Elm", "Dove"])
        precondition(groups[1].rows.map(\.rank) == [nil, 1, 1, 2, nil, 3])
        precondition(groups[0].rows[0].lead.reviewStatus == "True")
        precondition(groups[0].rows.map(\.lead) == Array(groups[1].rows.prefix(2)).map(\.lead))
        precondition(groups[0].rows.map(\.rank) == [nil, 1])
        precondition(groups[2].rows[0].lead.displayLabel == "Other name" && groups[2].rows[0].rank == nil)
        precondition(groups[3].rows[0].lead.reviewStatus == "False" && groups[3].rows[0].rank == nil)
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
        precondition(historical[1].rows.map(\.label) == ["A saga", "A series", "A film", "A title"])
        precondition(historical[1].rows.map(\.rank) == [1, 2, 3, 4])
        precondition(historicalPage.memoryLists(matching: "film").first?.rows.first?.rank == 3)
        precondition(historical[2].rows.map(\.label) == ["Visited a city"])
        precondition(historical[3].rows.map(\.label) == ["Lived in a city"])
        precondition(historical[5].rows.map(\.label) == ["Another interest", "Presenter"])
        precondition(historical[5].rows.map(\.rank) == [1, 2])
        let works = ["Works & franchises"]
        func work(_ n: Int, _ wording: String, _ term: String, _ score: Int, action: String? = nil) -> [String: Any] {
            var entry = ranked(n, wording, works, score)
            entry["term_id"] = String(repeating: term == "Aster" ? "a" : "b", count: 64)
            entry["term_label"] = term
            entry["receipt"] = String(format: "%064x", n)
            if let action {
                entry["kind"] = "experience"
                entry["term_action"] = action
            }
            return entry
        }
        let watched = work(30, "Aster", "Aster", 82, action: "watched")
        let read = work(31, "Read the translation", "Aster", 63, action: "read")
        var affinity = work(32, "Likes the series", "Aster", 92)
        affinity["confidence"] = "tentative"
        let separate = work(33, "Aster Heights", "Aster Heights", 70)
        var homonym = work(34, "Aster", "Aster", 58)
        homonym["term_id"] = String(repeating: "c", count: 64)
        var concealed = work(35, "Secret screening", "Aster", 100, action: "watched")
        concealed["hidden"] = true
        var changed = work(36, "Aster", "Aster", 100)
        changed["correction"] = "Owner's correction"
        var disagreed = work(37, "Aster", "Aster", 100)
        disagreed["answer"] = "no"
        let termPage = try page([watched, read, affinity, separate, homonym, concealed, changed, disagreed])
        let worksList = termPage.memoryLists(matching: "")[0]
        precondition(worksList.rows.map(\.label) == ["Aster", "Aster Heights", "Aster"])
        precondition(worksList.rows.map(\.rank) == [1, 2, 3])
        let group = worksList.rows[0]
        precondition(group.claims.map(\.relationshipLabel) == ["Watched", "Read", "Interest", "Interest"])
        precondition(group.claims.map(\.reviewStatus) == ["Supported", "Supported", "Tentative", "False"])
        precondition(group.claims.map(\.displayLabel) == ["Aster", "Read the translation", "Likes the series", "Aster"])
        precondition(group.claims.map(\.receipt) == [watched, read, affinity, disagreed].map { $0["receipt"] as! String })
        precondition(group.claims.map(\.id) == [watched, read, affinity, disagreed].map { $0["id"] as! String })
        precondition(termPage.memoryLists(matching: "watched").first?.rows.first?.claims == group.claims)
        precondition(termPage.memoryLists(matching: "translation").first?.rows.first?.rank == 1)
        precondition(termPage.memoryLists(matching: "secret").isEmpty)
        let editedLists = termPage.memoryLists(matching: "")
        precondition(editedLists[1].rows[0].label == "Owner's correction")
        precondition(editedLists.map(\.title) == ["Works & franchises", "Your confirmations and edits"])

        var neutral = read
        neutral["answer"] = "neutral"
        let negatives = try page([disagreed, neutral, concealed]).memoryLists(matching: "works")
        precondition(negatives.map(\.title) == ["Your answers"])
        let negativeTerm = negatives[0].rows[0]
        precondition(negatives[0].rows.count == 1 && negativeTerm.rank == nil)
        precondition(negativeTerm.otherSections == ["Works & franchises"])
        precondition(negativeTerm.claims.map(\.reviewStatus) == ["I don’t care", "False"])
        precondition(negativeTerm.claims.map(\.receipt) == [neutral, disagreed].map { $0["receipt"] as! String })


        let season = work(38, "Aster in Winter", "Aster", 80, action: "watched")
        let scoped = try page([watched, season]).memoryLists(matching: "Winter")[0].rows[0]
        precondition(scoped.claims.map(\.displayLabel) == ["Aster", "Aster in Winter"])
        precondition(scoped.claims.map(\.relationshipLabel) == ["Watched", "Watched"])
        // Opening a child passes that exact claim and token to its evidence and edit sheet.
        precondition(scoped.claims.map(\.id) == [watched, season].map { $0["id"] as! String })
        precondition(scoped.claims.map(\.receipt) == [watched, season].map { $0["receipt"] as! String })

        var yes = watched
        yes["answer"] = "yes"
        let confirmedTerm = try page([affinity, yes]).memoryLists(matching: "")[0].rows[0]
        precondition(confirmedTerm.rank == nil && confirmedTerm.claims.map(\.reviewStatus) == ["True", "Tentative"])

        // One term has one placement. Other verified roles remain visible and searchable.
        var composing = ranked(40, "Follows the score", ["Composers"], 85)
        var performing = ranked(41, "Seeks out performances", ["Performers"], 60)
        for key in ["term_id", "term_label"] {
            composing[key] = key == "term_id" ? String(repeating: "d", count: 64) : "Ash"
            performing[key] = composing[key]
        }
        let music = try page([composing, performing])
        for query in ["", "score", "Composer", "Performer"] {
            let lists = music.memoryLists(matching: query)
            precondition(lists.map(\.title) == ["Composers"] && lists[0].rows.count == 1)
            precondition(lists[0].rows[0].claims.count == 2 && lists[0].rows[0].otherSections == ["Performers"])
        }
        // A tie for best evidence breaks on the section order, independently of input or claim ID.
        var tied = composing
        tied["evidence_score"] = performing["evidence_score"]
        tied["id"] = "K" + String(repeating: "f", count: 32)
        let tiedLists = try page([performing, tied]).memoryLists(matching: "")
        precondition(tiedLists.map(\.title) == ["Composers"] && tiedLists[0].rows[0].otherSections == ["Performers"])
        var dual = composing
        dual["memory_lists"] = ["Performers", "Composers", "Performers"]
        let singleton = try page([dual]).memoryLists(matching: "performers")
        precondition(singleton.map(\.title) == ["Composers"] && singleton[0].rows[0].otherSections == ["Performers"])

        var pursuit = watched
        pursuit["memory_lists"] = ["Other experiences"]
        var pursuitInterest = affinity
        pursuitInterest["memory_lists"] = ["Other interests"]
        let pursuitLists = try page([pursuitInterest, pursuit]).memoryLists(matching: "Other interests")
        precondition(pursuitLists.map(\.title) == ["Other experiences"])
        precondition(pursuitLists[0].rows[0].otherSections == ["Other interests"])
        var hiddenRole = composing
        hiddenRole["hidden"] = true
        let hiddenCategory = try page([hiddenRole, performing])
        precondition(hiddenCategory.memoryLists(matching: "Composer").isEmpty)
        precondition(hiddenCategory.memoryLists(matching: "")[0].rows[0].otherSections.isEmpty)

        // Even identical labels within a typed historical section may be homonyms.
        var oldExperience = ranked(42, "Aster", ["Works"], 55)
        oldExperience["kind"] = "experience"
        let oldInterest = ranked(43, "Aster", ["Franchises"], 51)
        let archive = try page([oldExperience, oldInterest, ranked(44, "Aster", ["Concepts"], 59),
                                ranked(45, "アスター", works, 50), ranked(46, "Aster Heights", works, 50),
                                ranked(47, "Aster", ["Other interests"], 52),
                                ranked(48, "Aster", ["Other interests"], 54)]).memoryLists(matching: "")
        precondition(archive[0].rows.count == 4 && archive[0].rows.allSatisfy { $0.claims.count == 1 })
        precondition(archive[1].rows[0].claims.count == 1 && archive[2].rows.count == 2)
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
        print("Term grouping, claim review, private edits, stale evidence and retry checks passed")
    }
}
