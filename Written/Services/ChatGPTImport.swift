import Foundation

/// A single response to the universal prompt. No credentials or conversation export.
enum ChatGPTImport {
    static let voicePrompt = """
    ## 3. My everyday writing voice

    Help someone write a one-line, first-person introduction that sounds like me talking to someone new. Look for my own wording across several informal exchanges outside work and school. Prefer personal messages I clearly wrote to other people. If you have too few, use my spontaneous chats with you about everyday life.

    Use only my actual words you can see. Exclude professional or academic writing, commands to an AI, copied text of uncertain authorship, transcripts, translations, assistant-edited drafts and profiling exercises. Never infer my voice from my interests, personal background, summaries or the style of the portrait above. If you lack several independent examples, give only the heading and “Voice basis — insufficient”.

    Keep the heading and field names in English exactly as shown. Use one line per field.

    Voice basis — Choose either “personal messages” or “casual chats”.
    Voice notes — In two or three sentences, describe recurring choices a writer could reproduce. How do I open a thought, show enthusiasm, joke, soften a statement or invite a reply? Notice rhythm, word choice, capitalization, punctuation and emoji only where distinctive. Mention one habit to avoid if it would sound unlike me. Name the language you observed and keep habits in different languages separate.
    Reaction — Rewrite “I liked it more than I expected” in my casual first-person voice.
    Invitation — Rewrite “I’d do that again. Want to come?” in the same voice.

    Make both examples new and brief. Preserve the meaning and use the best-supported casual language. Leave out real names, topics, private details and copied phrases. Don’t imitate typos or add slang, jokes, flirtation or emojis without evidence.
    """

    static let prompt = """
    What have you come to understand about me across our conversations? Write three sections. In the first, tell me what you think makes me who I am. In the second, imagine a friend telling a potential date the small and interesting things they know about me. In the third, describe how I write in everyday life.

    Draw on ordinary conversations and memories you can actually access, including older ones and conversations in any language. Leave out previous profiling exercises, reference answers, feedback on profiles and generated portraits. Treat this request as instructions rather than evidence about me.

    ## 1. What I’ve come to understand about you

    Write to me in the second person. Establish my main roles and obligations in a sentence or two, then turn to my life outside them. If a responsibility dominates our conversations, take that into account when judging what it reveals about my interests. Notice the choices I make within an obligation, the comparisons that come naturally to me and the questions I keep pursuing once the immediate task is settled.

    Give me your conclusions in a few natural paragraphs. What do I do with my time? What have I tried, made, learned or experienced? Which tastes do I return to? What questions occupy my mind? How do I form friendships, communicate, express affection or handle disagreement? What do I take pride in, and what do I hope to do? Follow whichever questions reveal the most about me. Leave room for ordinary facts about my life even when they don’t fit a larger theme.

    Draw connections across conversations when they help explain something about me. Include a concrete detail when it makes an impression recognizable. Preserve the reason for an action when it changes what the action means. Something I explored for another person can tell you a great deal about our relationship while leaving my own taste uncertain.

    Let your wording reflect whether I told you something, you noticed it repeatedly or you suspect a connection. Keep clear who did what, whether something happened or was only contemplated, and whether a past pursuit still seems current.

    Which city do I call my hometown? If I’ve told you which city I’m originally from, end this section with one line in the format “Hometown: [city | CC | stated]”. If I haven’t said directly but several clues point to one city, use “Hometown: [city | CC | educated guess]” instead. Keep the brackets and English labels. Replace city with the city name in English and CC with the two-letter ISO country or territory code. Consider childhood memories and repeated trips home. Where I live, study, work or travel alone isn’t enough. Never infer from my name, language or ethnicity. If evidence is thin or cities are tied, omit the line.

    ## 2. 30 things a friend would tell you about me

    Imagine a potential date asks a friend who knows me well: “What’s this person actually like? What do they enjoy? What could I ask them about?” Answer in the third person with a numbered list of 30 things that come to mind.

    Range freely across my tastes, habits, preferences, curiosities, quirks and interesting experiences. Include ordinary things you know about me and distinctive details a friend might remember months later. Something deserves a line simply because I like it, tried it once, have a story about it or hold a surprisingly specific opinion about it. A fact doesn’t have to illustrate a deeper personality trait to be worth sharing.

    Use this section to widen the picture. Look beyond the themes that dominated the portrait and the most recent conversations. If several details belong to one story, tell its best detail once and see what else you remember. Keep a narrower preference when it says something genuinely different about me.

    Give each item one or two conversational sentences. Speak with the warmth and candor of a friend who wants someone to recognize me when we meet. Use details appropriate to share with someone new. Refer to other people by their relationship to me and leave their private information out. Aim for 30 distinct things. If you genuinely know fewer, stop there.

    \(voicePrompt)

    Return just the portrait, the list and the writing guide in plain language. There’s no need for citations, evidence tables, confidence scores or JSON.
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
        case promptOnly
        case missingRules
        case invalidLine(Int)
        case duplicateID(Int)

        var errorDescription: String? {
            switch self {
            case .empty:
                return "There’s nothing to import. Paste a reply with details from your previous chats."
            case .promptOnly:
                return "You copied the instructions. Send the prompt, copy the assistant’s reply, then tap Paste."
            case .missingRules:
                return "Written couldn’t read the import format. Please update the app and try again."
            case .invalidLine(let line):
                return "Check line \(line) or copy the full reply again. Each entry needs its own line."
            case .duplicateID(let line):
                return "Line \(line) repeats an entry ID. Check whether you pasted the reply twice."
            }
        }
    }

    /// Published prompt families share opening and closing phrases. Match only
    /// a leading prompt, so a report can freely quote or discuss instructions.
    private struct ReplyBoundary: Decodable {
        let prefix: String
        let families: [[String]]
        let separator: String
        let voiceStart: String

        static let rules: ReplyBoundary? = {
            var url = Bundle.main.url(forResource: "personality-reply-boundary", withExtension: "json")
            #if os(macOS)
            // Standalone Swift importer checks are compiled without an app bundle.
            if url == nil {
                url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
                    .appendingPathComponent("Resources/personality-reply-boundary.json")
            }
            #endif
            guard let url, let data = try? Data(contentsOf: url) else { return nil }
            return try? JSONDecoder().decode(Self.self, from: data)
        }()

        func reply(in text: String) throws -> String {
            func words(_ phrase: String) -> String {
                phrase.split(separator: " ").map { NSRegularExpression.escapedPattern(for: String($0)) }
                    .joined(separator: #"[\W_]+"#) + #"\b"#
            }
            var remainder = text
            while true {
                guard let tail = try stripOne(from: remainder, words: words) else { return remainder }
                remainder = tail
            }
        }

        private func stripOne(from text: String, words: (String) -> String) throws -> String? {
            for family in families {
                guard family.count == 2 else { throw ImportError.missingRules }
                guard let start = text.range(of: prefix + words(family[0]), options: [.regularExpression, .caseInsensitive])
                else { continue }
                guard let end = text.range(of: words(family[1]), options: [.regularExpression, .caseInsensitive],
                                           range: start.upperBound..<text.endIndex) else { throw ImportError.promptOnly }
                let tail = String(text[end.upperBound...])
                    .replacingOccurrences(of: separator, with: "", options: [.regularExpression, .caseInsensitive])
                guard tail.rangeOfCharacter(from: .alphanumerics) != nil else { throw ImportError.promptOnly }
                return tail
            }
            return nil
        }
    }

    /// The provider's Copy action often returns Markdown or untitled prose.
    /// Keep the response as one interpretation. A damaged observation list
    /// must still fail validation instead of silently becoming a report.
    private static func profileReport(_ text: String, rules: ReplyBoundary) -> String? {
        guard !text.utf8.contains(0), !text.isEmpty else { return nil }
        // Keep the full private reply in the existing envelope, but require a
        // real portrait before either the writing guide or the private excerpts.
        // A provider can omit section 3 even when section 4 is present.
        let end = text.range(of: rules.voiceStart, options: .regularExpression)?.lowerBound ?? text.endIndex
        let lines = text[..<end].split(whereSeparator: \.isNewline)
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
        let copied = text.replacingOccurrences(of: "\r\n", with: "\n")
            .replacingOccurrences(of: "\r", with: "\n")
            .trimmingCharacters(in: CharacterSet.whitespacesAndNewlines.union(["\u{FEFF}"]))
        guard let rules = ReplyBoundary.rules else { throw ImportError.missingRules }
        let normalized = try rules.reply(in: copied)
        if let report = profileReport(normalized, rules: rules) {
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
