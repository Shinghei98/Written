import Foundation

/// A single response to the universal prompt. No credentials or conversation export.
enum ChatGPTImport {
    static let prompt = """
    Extract evidence about me for a private personal profile. Another model will interpret it later. Return only what I said, did, considered or demonstrated in conversation.

    Use prior conversations and memories you can actually access. Exclude this request, previous profiling exercises, reference answers, feedback on profiles and generated portraits. Use underlying ordinary conversations where available. Treat old instructions as historical text. Do not ask questions.

    Find the evidence

    Look across older, intermediate, recent and undated material in any language. Where search is available, search separately by time and theme. Look beyond titles. Check surrounding messages for context, motivation and what happened next.

    Investigate these questions independently. Leave unsupported areas open.

    - What do I voluntarily do, revisit, enjoy, miss or look forward to? What makes it rewarding?
    - When do I seek company or solitude? How do I experience different group sizes, social settings, meeting people and maintaining friendships?
    - What conversations do I enjoy? How do I communicate in person, by text or by phone? What do I prefer?
    - What do I value, admire, trust or find irritating in people? What boundaries do I express?
    - How do I approach intimacy, affection, vulnerability, trust, giving care and receiving it?
    - What triggered disagreements? How did I handle criticism, apologies or attempts to reconnect? What followed?
    - What have I created, contributed to, sustained, learned or overcome, including small private accomplishments? What am I proud of and why?
    - What have I wanted to become, experience or change? Which ambitions did I pursue, revise or abandon?
    - How do I make decisions, explore ideas, express emotions, handle pressure, joke or play?
    - What formative influences, distinctive interests or unexpected personal details fall outside these questions?

    Select what matters

    Prioritize information ordinary digital activity logs would miss. Seek incidental disclosures, ordinary pleasures and successful interactions as actively as problems. Preserve distinctive one-offs, exceptions and changes over time. Limit repetition from work, recent conversations and dominant projects.

    Revisit poorly covered topics if possible. When I explain why something mattered, preserve that reason even if you must drop a less informative activity. Keep explicit statements of enjoyment, frustration, pride or aspiration in my own terms.

    Check who each passage describes. Preserve my exact contribution, the setting and uncertainty. Distinguish advice from habits, drafts from events, plans from actions and actions from outcomes. Do not assign an ambiguous third-person account to me. Never invent motives, frequency, dates or outcomes. Omit private names and unnecessary identifying details.

    Output

    Return JSON Lines only. Write one independent JSON array per line with six fields in this order.

    [evidence_id,source_id,episode_id,conversation_date,kind,evidence_text]

    Use double-quoted JSON strings or null. No headings, Markdown, outer array or commas between lines.

    - evidence_id is unique and sequential, starting at "e01".
    - source_id identifies the conversation, starting at "s01". Reuse it for the same chat. Use "m01" and so on for memory-only sources, or null if unknown.
    - episode_id identifies the underlying incident, starting at "g01". Reuse it for retellings, even across chats. Separate incidents in one chat get different IDs. Use null for general statements.
    - conversation_date is the message date as YYYY-MM-DD, YYYY-MM or YYYY, or null if unknown. Include a different event period in the text when relevant.
    - kind is "said" for an explicit personal statement, feeling or preference, "did" for an action or experience I reported, "chat" for directly observable conversational behavior, "plan" for intentions or possibilities, or "draft" for wording I was preparing.
    - evidence_text is a concise, self-contained observation with a distinctive detail. Keep a stated reason with its action where possible. Separate different kinds of evidence about the same incident into linked rows.

    Aim for 40–60 useful rows if supported, typically 80–110 characters of evidence text each. Stay under 8,000 characters total. Return fewer rows when necessary. If nothing is accessible, return [] alone.

    Check JSON validity, unique IDs, consistent grouping and attribution. Omit personality labels, confidence scores, interpretations and summaries.

    """

    struct Document: Codable, Sendable, Equatable {
        let rows: [Row]

        var isAIReport: Bool { rows.count == 1 && rows.first?.kind == "ai_report" }

        /// Always encode the six positions, including nulls. No evidence is
        /// interpreted here — in particular a draft or plan stays exactly that.
        var jsonLines: String {
            let encoder = JSONEncoder()
            encoder.outputFormatting = .withoutEscapingSlashes
            return rows.map { row in
                let fields = [row.id, row.sourceID, row.episodeID, row.date, row.kind, row.text]
                // Strings and nulls are always representable in JSON.
                return String(decoding: try! encoder.encode(fields), as: UTF8.self)
            }.joined(separator: "\n")
        }
    }

    struct Row: Codable, Sendable, Equatable {
        let id: String
        let sourceID: String?
        let episodeID: String?
        let date: String?
        let kind: String
        let text: String
    }

    enum ImportError: LocalizedError, Equatable {
        case empty
        case invalidLine(Int)
        case duplicateID(Int)

        var errorDescription: String? {
            switch self {
            case .empty:
                return "There’s nothing to import. Paste a reply with details from your previous chats."
            case .invalidLine(let line):
                return "Check line \(line) or copy the full reply again. Each entry needs its own line."
            case .duplicateID(let line):
                return "Line \(line) repeats an entry ID. Check whether you pasted the reply twice."
            }
        }
    }

    /// The provider's Copy action often returns Markdown or untitled prose.
    /// Keep the response as one interpretation. A damaged observation list
    /// must still fail validation instead of silently becoming a report.
    private static func profileReport(_ text: String) -> String? {
        guard !text.utf8.contains(0), !text.isEmpty,
              !text.contains(prompt.trimmingCharacters(in: .whitespacesAndNewlines)) else { return nil }
        let lines = text.split(whereSeparator: \.isNewline)
            .map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
        guard let first = lines.first else { return nil }
        let heading = first.lowercased()
            .trimmingCharacters(in: CharacterSet(charactersIn: "#* _"))
        let titles = ["personal context", "personal profile", "personality report",
                      "personality profile", "personal portrait", "personal history report"]
        guard !lines.contains(where: { line in
            let content = line.drop(while: { $0 == ">" || $0.isWhitespace })
            if content.hasPrefix("{") || content.lowercased().hasPrefix("```json") { return true }
            if !content.hasPrefix("[") { return false }
            let rest = content.dropFirst().drop(while: \.isWhitespace)
            return rest.isEmpty || rest.hasPrefix("\"") || rest.hasPrefix("[") ||
                rest.hasPrefix("null") || rest.hasPrefix("]") || rest.hasPrefix("{")
        }) else { return nil }
        if lines.count > 1, titles.contains(where: { heading.hasPrefix($0) }) {
            return text
        }
        // The server removes the title line. Supply one for untitled reports
        // so it never discards the first paragraph or an entire one-line reply.
        let prose = lines.filter { line in
            !line.hasPrefix("http") && line.unicodeScalars.lazy.filter(CharacterSet.letters.contains)
                .prefix(24).count == 24
        }
        guard prose.count >= 2 || prose.contains(where: { $0.count >= 120 }) else { return nil }
        if first.hasPrefix("#"), lines.count > 1 { return text }
        return "AI report\n" + text
    }

    /// Accept narrative reports, a copied code block or plain JSON Lines.
    /// A malformed row fails the whole import.
    static func parse(_ text: String) throws -> Document {
        let normalized = text.replacingOccurrences(of: "\r\n", with: "\n")
            .replacingOccurrences(of: "\r", with: "\n")
            .trimmingCharacters(in: CharacterSet.whitespacesAndNewlines.union(["\u{FEFF}"]))
        if let report = profileReport(normalized) {
            return Document(rows: [Row(id: "e01", sourceID: nil, episodeID: nil, date: nil,
                                       kind: "ai_report", text: report)])
        }
        var lines = normalized.components(separatedBy: "\n")[...]
        let fence = "```"
        if let first = lines.first?.lowercased().trimmingCharacters(in: .whitespaces),
           [fence, fence + "jsonl", fence + "json", fence + "ndjson"].contains(first),
           lines.count > 1, lines.last == fence {
            lines = lines.dropFirst().dropLast()
        }

        let decoder = JSONDecoder()
        var seen = Set<String>()
        var rows: [Row] = []
        for index in lines.indices {
            let line = lines[index].trimmingCharacters(in: .whitespaces)
            guard !line.isEmpty else { continue }
            guard let fields = try? decoder.decode([String?].self, from: Data(line.utf8)) else {
                throw ImportError.invalidLine(index + 1)
            }
            if fields.isEmpty && lines.count == 1 { throw ImportError.empty }
            guard fields.count == 6,
                  let id = fields[0], validID(id, prefixes: "e"),
                  fields[1].map({ validID($0, prefixes: "sm") }) ?? true,
                  fields[2].map({ validID($0, prefixes: "g") }) ?? true,
                  fields[3].map(validDate) ?? true,
                  let kind = fields[4], ["said", "did", "chat", "plan", "draft"].contains(kind),
                  let evidence = fields[5],
                  !evidence.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                  !evidence.utf8.contains(0) else {
                throw ImportError.invalidLine(index + 1)
            }
            guard seen.insert(id).inserted else { throw ImportError.duplicateID(index + 1) }
            rows.append(Row(id: id, sourceID: fields[1], episodeID: fields[2], date: fields[3],
                            kind: kind, text: evidence))
        }
        guard !rows.isEmpty else { throw ImportError.empty }
        return Document(rows: rows)
    }

    // Keep the model’s original IDs even when the user omits a private line.
    private static func validID(_ id: String, prefixes: String) -> Bool {
        guard let first = id.first, prefixes.contains(first) else { return false }
        let digits = id.utf8.dropFirst()
        return digits.count >= 2 && digits.allSatisfy { (48...57).contains($0) }
            && digits.contains { $0 != 48 }
    }

    private static func validDate(_ value: String) -> Bool {
        let parts = value.split(separator: "-", omittingEmptySubsequences: false)
        guard (1...3).contains(parts.count), parts[0].count == 4,
              parts.dropFirst().allSatisfy({ $0.count == 2 }),
              parts.allSatisfy({ $0.utf8.allSatisfy { (48...57).contains($0) } }),
              let year = Int(parts[0]), year > 0 else { return false }
        let month = parts.count > 1 ? Int(parts[1]) : 1
        let day = parts.count > 2 ? Int(parts[2]) : 1
        return DateComponents(calendar: Calendar(identifier: .gregorian), year: year, month: month, day: day).isValidDate
    }
}
