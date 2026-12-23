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
                  item.evidenceScore.map({ (0...100).contains($0) }) ?? true,
                  ["interest", "experience", "other", "question"].contains(item.kind),
                  item.answer.map({ ["yes", "no", "neutral"].contains($0) }) ?? true
            else { throw ClaimReviewError.invalidResponse }
        }
        return page
    }

    func memoryLists(matching query: String) -> [MemoryList] {
        var groups: [String: [ReviewClaim]] = [:]
        for item in items where !item.hidden {
            for title in Set(item.listTitles) {
                groups[title, default: []].append(item)
            }
        }
        let term = query.trimmingCharacters(in: .whitespacesAndNewlines)
        return MemoryList.sectionOrder.compactMap { title -> MemoryList? in
            guard let members = groups[title] else { return nil }
            let sorted = members.sorted { lhs, rhs in
                if lhs.confidenceBand != rhs.confidenceBand { return lhs.confidenceBand > rhs.confidenceBand }
                if lhs.rankingScore != rhs.rankingScore { return (lhs.rankingScore ?? -1) > (rhs.rankingScore ?? -1) }
                let compared = lhs.displayLabel.localizedStandardCompare(rhs.displayLabel)
                return compared == .orderedSame ? lhs.id < rhs.id : compared == .orderedAscending
            }
            var rank = 0
            var previous: ReviewClaim?
            var rows: [MemoryRow] = []
            for item in sorted {
                if item.rankingScore != nil,
                   previous?.confidenceBand != item.confidenceBand || previous?.rankingScore != item.rankingScore {
                    rank += 1
                }
                previous = item
                if term.isEmpty || item.displayLabel.localizedStandardContains(term) {
                    rows.append(MemoryRow(claim: item, rank: item.rankingScore == nil ? nil : rank))
                }
            }
            return rows.isEmpty ? nil : MemoryList(title: title, rows: rows)
        }
    }
}

struct MemoryRow: Identifiable {
    let claim: ReviewClaim
    var rank: Int? = nil
    var id: String { claim.id }
}

struct MemoryList: Identifiable {
    let title: String
    let rows: [MemoryRow]
    var id: String { title }

    fileprivate static let subjects: [String] = {
        struct Section: Decodable { let title: String }
        var url = Bundle.main.url(forResource: "memory-sections", withExtension: "json")
        #if os(macOS)
        // The standalone Swift checks run without an application bundle.
        if url == nil {
            url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
                .appendingPathComponent("Resources/memory-sections.json")
        }
        #endif
        guard let url, let data = try? Data(contentsOf: url),
              let sections = try? JSONDecoder().decode([Section].self, from: data),
              !sections.isEmpty else { return ["Other experiences", "Other interests"] }
        return sections.map(\.title)
    }()
    fileprivate static let sectionOrder = subjects + ["Your confirmations and edits", "Your answers"]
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
    private let memoryLists: [String]?
    fileprivate let evidenceScore: Int?

    var kind: String { isQuestion ? "question" : claimKind }
    var displayLabel: String { correction ?? label }

    fileprivate var listTitles: [String] {
        if isQuestion { return ["Your answers"] }
        if added || correction != nil { return ["Your confirmations and edits"] }
        if answer == "no" || answer == "neutral" { return ["Your answers"] }
        let stored = memoryLists ?? []
        let titles = stored.map { $0 == "Works" || $0 == "Franchises" ? "Works & franchises" : $0 }
            .filter { MemoryList.subjects.contains($0) }
        if !titles.isEmpty { return titles }
        if stored.isEmpty && answer == "yes" { return ["Your confirmations and edits"] }
        return [kind == "experience" ? "Other experiences" : "Other interests"]
    }

    fileprivate var confidenceBand: Int {
        guard !isQuestion, !added, correction == nil else { return 0 }
        if answer == "yes" { return 3 }
        guard answer == nil else { return 0 }
        switch confidence {
        case "supported": return 2
        case "tentative": return 1
        default: return 0
        }
    }

    fileprivate var rankingScore: Int? {
        guard answer == nil, confidenceBand > 0,
              memoryLists?.contains(where: { !$0.isEmpty }) == true else { return nil }
        return evidenceScore
    }
    var reviewStatus: String {
        if correction != nil { return "Corrected" }
        if added { return "You added" }
        switch answer {
        case "yes": return "True"
        case "no": return "False"
        case "neutral": return "I don’t care"
        default:
            switch confidence {
            case "supported": return "Supported"
            case "tentative": return "Tentative"
            default: return "Unrated"
            }
        }
    }

    private enum CodingKeys: String, CodingKey {
        case id, label, reason, confidence, receipt, answer, correction, hidden, added, edited
        case evidenceCount = "evidence_count", isQuestion = "question", claimKind = "kind"
        case memoryLists = "memory_lists", evidenceScore = "evidence_score"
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
