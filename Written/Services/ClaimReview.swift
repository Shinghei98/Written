#if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
import Foundation

enum ClaimReviewError: Error {
    case changed
    case invalidResponse
}

struct ClaimReviewPage: Decodable, Sendable {
    enum OriginSource: String, Decodable, Sendable {
        case empty, inferred, user, cleared
    }

    let ready: Bool
    let unavailable: Bool
    let items: [ReviewClaim]
    // Optional display metadata on the private report, never an answered claim.
    var originCity: String? = nil
    var originCountry: String? = nil
    var originArt: String? = nil
    var originSource: OriginSource? = nil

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
                  item.answer.map({ ["yes", "no", "neutral"].contains($0) }) ?? true,
                  !item.isFavourite || (item.answer == "yes" && !item.hidden && item.correction == nil && !item.added)
            else { throw ClaimReviewError.invalidResponse }
        }
        return page
    }

    func memoryLists(matching query: String) -> [MemoryList] {
        let visible = items.filter { !$0.hidden && $0.eligibleMemory }.sorted(by: ReviewClaim.rankedBefore)
        let groups = Dictionary(grouping: visible, by: \.memoryKey)
        var sections: [String: [MemoryRow]] = [:]
        // The first child establishes the rank. Extra relationships never add points.
        var seen: Set<String> = []
        for lead in visible where seen.insert(lead.memoryKey).inserted {
            guard let claims = groups[lead.memoryKey] else { continue }
            var entry = MemoryRow(lead: lead, claims: claims)
            if lead.subjectLabel != nil {
                let top = claims.prefix { $0.confidenceBand == lead.confidenceBand && $0.rankingScore == lead.rankingScore }
                let choices = Set(top.flatMap(\.listTitles))
                guard let primary = MemoryList.sectionOrder.first(where: choices.contains) else { continue }
                let memberships = Set(claims.flatMap(\.subjectLists))
                entry.otherSections = MemoryList.subjects.filter { $0 != primary && memberships.contains($0) }
                sections[primary, default: []].append(entry)
            } else {
                // An unbound legacy claim keeps its original list placement.
                for title in Set(lead.listTitles) {
                    sections[title, default: []].append(entry)
                }
            }
        }
        let term = query.trimmingCharacters(in: .whitespacesAndNewlines)
        return MemoryList.sectionOrder.compactMap { title -> MemoryList? in
            guard let entries = sections[title] else { return nil }
            var rank = 0
            var previous: ReviewClaim?
            var rows: [MemoryRow] = []
            for var entry in entries {
                let item = entry.lead
                if item.rankingScore != nil,
                   previous?.confidenceBand != item.confidenceBand || previous?.rankingScore != item.rankingScore {
                    rank += 1
                }
                previous = item
                if entry.matches(term, in: title) {
                    entry.rank = item.rankingScore == nil ? nil : rank
                    rows.append(entry)
                }
            }
            return rows.isEmpty ? nil : MemoryList(title: title, rows: rows)
        }
    }
}

struct MemoryRow: Identifiable {
    let lead: ReviewClaim
    let claims: [ReviewClaim]
    var rank: Int?
    fileprivate(set) var otherSections: [String] = []
    var id: String { lead.memoryKey }
    var label: String { lead.subjectLabel ?? lead.displayLabel }

    fileprivate func matches(_ term: String, in section: String) -> Bool {
        term.isEmpty || label.localizedStandardContains(term) || section.localizedStandardContains(term)
            || otherSections.contains(where: { $0.localizedStandardContains(term) }) || claims.contains {
            $0.displayLabel.localizedStandardContains(term) || $0.relationshipLabel.localizedStandardContains(term)
        }
    }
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
    private let favourite: Bool?
    var isFavourite: Bool { favourite == true }
    let correction: String?
    let hidden: Bool
    let added: Bool
    let edited: Bool
    let evidenceCount: Int
    let isQuestion: Bool
    private let claimKind: String
    private let memoryLists: [String]?
    let evidenceScore: Int?
    private let termID: String?
    let termLabel: String?
    private let termAction: String?

    var kind: String { isQuestion ? "question" : claimKind }
    var displayLabel: String { correction ?? label }

    var isNamedMediaOrTravel: Bool {
        let excluded: Set<String> = ["Composers", "Performers", "Influencers", "Works", "Franchises",
                                     "Works & franchises", "Travel experiences"]
        return !excluded.isDisjoint(with: memoryLists ?? [])
    }

    // Older reports sent only the Concepts list, without a separate genre
    // field. Preserve explicit answers, edits, works and named people.
    fileprivate var eligibleMemory: Bool {
        guard !added, !isQuestion, answer == nil, correction == nil,
              memoryLists?.contains("Concepts") == true else { return true }
        let heading = subjectLabel ?? label
        return TermPolicy.allows(heading, as: .concept) && TermPolicy.allows(heading, as: .musicGenre)
    }

    fileprivate var subjectLabel: String? {
        guard let termID, ClaimReviewWire.hex(termID, count: 64), let termLabel, !termLabel.isEmpty,
              !hidden, !added, correction == nil else { return nil }
        return termLabel
    }

    fileprivate var memoryKey: String {
        // Historical display labels cannot resolve homonyms, even within the same list.
        if subjectLabel != nil, let termID { return termID }
        return id
    }

    var relationshipLabel: String {
        if kind == "experience", let action = termAction, !action.isEmpty {
            let words = action.replacingOccurrences(of: "_", with: " ")
            return words.prefix(1).uppercased() + words.dropFirst()
        }
        switch kind {
        case "interest": return "Interest"
        case "experience": return "Experience"
        case "question": return "Your answer"
        default: return "Claim"
        }
    }

    fileprivate static func rankedBefore(_ lhs: Self, _ rhs: Self) -> Bool {
        if lhs.confidenceBand != rhs.confidenceBand { return lhs.confidenceBand > rhs.confidenceBand }
        if lhs.rankingScore != rhs.rankingScore { return (lhs.rankingScore ?? -1) > (rhs.rankingScore ?? -1) }
        let compared = (lhs.subjectLabel ?? lhs.displayLabel).localizedStandardCompare(rhs.subjectLabel ?? rhs.displayLabel)
        return compared == .orderedSame ? lhs.id < rhs.id : compared == .orderedAscending
    }

    fileprivate var subjectLists: [String] {
        let titles = (memoryLists ?? []).map { $0 == "Works" || $0 == "Franchises" ? "Works & franchises" : $0 }
            .filter { MemoryList.subjects.contains($0) }
        if !titles.isEmpty || isQuestion { return titles }
        return [kind == "experience" ? "Other experiences" : "Other interests"]
    }

    fileprivate var listTitles: [String] {
        if isQuestion { return ["Your answers"] }
        if added || correction != nil { return ["Your confirmations and edits"] }
        if answer == "no" || answer == "neutral" { return ["Your answers"] }
        if (memoryLists ?? []).isEmpty, answer == "yes", subjectLabel == nil { return ["Your confirmations and edits"] }
        return subjectLists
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
        case "yes": return isFavourite ? "Favourite" : "True"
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
        case id, label, reason, confidence, receipt, answer, favourite, correction, hidden, added, edited
        case evidenceCount = "evidence_count", isQuestion = "question", claimKind = "kind"
        case memoryLists = "memory_lists", evidenceScore = "evidence_score"
        case termID = "term_id", termLabel = "term_label", termAction = "term_action"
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

// A missing or malformed optional stamp must not block the rest of Memories.
// Keep base64 encoded until a visible origin is selected for the notebook.
extension ClaimReviewPage {
    private enum CodingKeys: String, CodingKey {
        case ready, unavailable, items, originCity, originCountry, originArt, originSource
    }

    init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        ready = try values.decode(Bool.self, forKey: .ready)
        unavailable = try values.decode(Bool.self, forKey: .unavailable)
        items = try values.decode([ReviewClaim].self, forKey: .items)
        guard ready, !unavailable else { return }
        // Older reports omit this field. An unrecognized decision must not
        // accidentally resurrect a withdrawn city from a previous notebook.
        if values.contains(.originSource) {
            originSource = (try? values.decode(OriginSource.self, forKey: .originSource)) ?? .cleared
        }
        guard originSource != .cleared, originSource != .empty else { return }
        originCity = try? values.decode(String.self, forKey: .originCity)
        originCountry = try? values.decode(String.self, forKey: .originCountry)
        originArt = try? values.decode(String.self, forKey: .originArt)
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
