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
        precondition((try? page([raw, raw])) == nil)
        precondition((try? page([], unavailable: true)) == nil)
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
