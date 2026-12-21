#if WRITTEN_INTERNAL_RECALL
import Foundation

enum ClaimReviewError: Error {
    case changed
    case invalidResponse
}

struct ClaimReviewPage: Decodable, Sendable {
    let ready: Bool
    let unavailable: Bool
    let items: [ReviewClaim]

    static func decode(_ rows: [[String: Any]]) throws -> Self {
        let page = try ClaimReviewWire.payload(Self.self, rows: rows)
        guard !(page.ready && page.unavailable) else { throw ClaimReviewError.invalidResponse }
        var seen: Set<String> = []
        for item in page.items {
            let prefix: Character = item.isQuestion ? "Q" : (item.added ? "U" : "K")
            guard item.id.first == prefix,
                  ClaimReviewWire.hex(item.id.dropFirst(), count: item.isQuestion ? 24 : 32),
                  seen.insert(item.id).inserted, !item.label.isEmpty,
                  ClaimReviewWire.hex(item.receipt, count: 64),
                  item.evidenceCount >= 0, !(item.added && item.isQuestion),
                  ["interest", "experience", "other", "question"].contains(item.kind),
                  item.answer.map({ ["yes", "no", "neutral"].contains($0) }) ?? true
            else { throw ClaimReviewError.invalidResponse }
        }
        return page
    }
}

struct ReviewClaim: Decodable, Hashable, Identifiable, Sendable {
    let id: String
    let label: String
    let reason: String
    let confidence: String
    let receipt: String
    let answer: String?
    let correction: String?
    let hidden: Bool
    let added: Bool
    let edited: Bool
    let evidenceCount: Int
    let isQuestion: Bool
    private let claimKind: String

    var kind: String { isQuestion ? "question" : claimKind }
    var displayLabel: String { correction ?? label }

    private enum CodingKeys: String, CodingKey {
        case id, label, reason, confidence, receipt, answer, correction, hidden, added, edited
        case evidenceCount = "evidence_count", isQuestion = "question", claimKind = "kind"
    }
}

struct ClaimEvidence: Decodable, Hashable, Identifiable, Sendable {
    let id: String
    let source: String
    let action: String
    let date: String
    let context: String

    private struct Result: Decodable { let evidence: [ClaimEvidence] }

    static func decode(_ rows: [[String: Any]], for claim: ReviewClaim) throws -> [Self] {
        let result = try ClaimReviewWire.payload(Result.self, rows: rows).evidence
        guard result.count == claim.evidenceCount,
              Set(result.map(\.id)).count == result.count,
              result.allSatisfy({ !$0.id.isEmpty && !$0.source.isEmpty && !$0.action.isEmpty })
        else { throw ClaimReviewError.invalidResponse }
        return result
    }
}

private enum ClaimReviewWire {
    static func hex(_ value: some StringProtocol, count: Int) -> Bool {
        value.utf8.count == count && value.allSatisfy { "0123456789abcdef".contains($0) }
    }

    static func payload<T: Decodable>(_ type: T.Type, rows: [[String: Any]]) throws -> T {
        guard rows.count == 1, let body = rows.first?["payload"] as? [String: Any]
        else { throw ClaimReviewError.changed }
        return try JSONDecoder().decode(type, from: JSONSerialization.data(withJSONObject: body))
    }
}

struct ClaimReviewEdit: Sendable {
    let id: String
    let receipt: String
    let operation: String
    let value: String
    let editID: UUID

    static func add(kind: String, label: String, editID: UUID) throws -> Self {
        let payload = try JSONSerialization.data(withJSONObject: ["kind": kind, "label": label],
                                                 options: .sortedKeys)
        let key = editID.uuidString.lowercased().replacingOccurrences(of: "-", with: "")
        return Self(id: "U" + key, receipt: "", operation: "add",
                    value: String(decoding: payload, as: UTF8.self), editID: editID)
    }

    func arguments(importID: UUID) -> [String: Any] {
        ["p_import_id": importID.uuidString.lowercased(), "p_id": id, "p_receipt": receipt,
         "p_operation": operation, "p_value": value, "p_edit_id": editID.uuidString.lowercased()]
    }
}
#endif
