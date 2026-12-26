import Foundation

// From the project root, run
// swiftc Written/Services/ChatGPTImport.swift tools/test_chatgpt_import.swift -o /tmp/chatgpt-import && /tmp/chatgpt-import
@main
struct ChatGPTImportChecks {
    static func main() throws {
        if CommandLine.arguments.dropFirst().first == "--prompt" {
            print(ChatGPTImport.prompt)
            return
        }
        precondition(ChatGPTImport.prompt.contains("Write three sections."))
        let portraitPrompt = ChatGPTImport.prompt.components(separatedBy: "## 2.").first!
        precondition(portraitPrompt.contains("Hometown: [city | CC | stated]"))
        precondition(portraitPrompt.contains("Hometown: [city | CC | educated guess]") && portraitPrompt.contains("omit the line"))
        precondition(ChatGPTImport.prompt.contains(ChatGPTImport.voicePrompt))
        precondition(ChatGPTImport.voicePrompt.contains("Voice basis — insufficient"))
        precondition(ChatGPTImport.voicePrompt.contains("first-person introduction"))
        let rows = [
            #"["e01","s01","g01","2024-02-29","said","I like the colors of the tide pools."]"#,
            #"["e02","s01","g01","2024-02","did","Visited the tidal pools twice."]"#,
            #"["e04","m01",null,"2025","plan","想學陶藝。"]"#,
            #"["e05",null,null,null,"draft","An invitation with a \"bring/swim\" note.\nTwo lines."]"#,
            #"["e06","s02","g01",null,"chat","Asked how to say ‘sea glass’ in Portuguese."]"#
        ]
        let plain = rows.joined(separator: "\n")
        let document = try ChatGPTImport.parse(plain)
        precondition(document.rows.count == 5 && document.jsonLines == plain)
        precondition(document.rows[0].episodeID == document.rows[4].episodeID)
        precondition(document.rows[2].sourceID == "m01" && document.rows[2].episodeID == nil)
        precondition(document.rows[3].date == nil && document.rows[3].text.contains("\n"))
        let saved = try JSONEncoder().encode(document)
        let restored = try JSONDecoder().decode(ChatGPTImport.Document.self, from: saved)
        precondition(document == restored)
        let fence = "```"
        for variant in [
            "\u{FEFF}  " + rows.joined(separator: " \r\n\r\n") + "\n ",
            fence + "jsonl\n" + plain + "\n" + fence,
            fence + "JSON\r" + plain + "\r" + fence,
            restored.jsonLines
        ] {
            let parsed = try ChatGPTImport.parse(variant)
            precondition(parsed == document)
        }

        let prose = "# Personal Context Report — Sample\n\n" +
            String(repeating: "There may be a preference for quiet spaces. This is an interpretation.\n\n", count: 360) +
            "The last paragraph mentions “静かな場所”."
        let report = try ChatGPTImport.parse(prose)
        precondition(report.isAIReport && !document.isAIReport && report.rows[0].text == prose)
        let fields = try JSONDecoder().decode([String?].self, from: Data(report.jsonLines.utf8))
        precondition(fields == ["e01", nil, nil, nil, "ai_report", prose])
        precondition(!report.jsonLines.contains("\n"))

        let untitled = "You regularly return to the same quiet path when you need to think.\n\n" +
            "You often describe walking with friends as a way to stay connected."
        for copy in [untitled, untitled.replacingOccurrences(of: "\n", with: " "),
                     "# A portrait in words\n\n" + untitled, "**An overview**\n\n" + untitled,
                     "### 観察したこと\n\n" + untitled + "\n\n[1](https://example.org)"] {
            let reply = try ChatGPTImport.parse(copy)
            precondition(reply.isAIReport && reply.rows.count == 1)
            precondition(reply.rows[0].text.hasSuffix(copy))
            let body = reply.rows[0].text.split(separator: "\n").dropFirst().joined(separator: "\n")
            precondition(body.contains("You regularly") && body.contains("walking with friends"))
        }

        let legacy = "Extract evidence about me for a private personal profile.\n" +
            "Synthetic instructions. Omit personality labels, confidence scores, interpretations and summaries."
        let rewrapped = "> You said:\r\n\r\n" + ChatGPTImport.prompt.uppercased()
            .replacingOccurrences(of: " OUR ", with: "\n> OUR ")
        for copy in [rewrapped, legacy, legacy + "\n\n" + rewrapped,
                     "AI report\n**" + legacy + "**", String(legacy.prefix(90)),
                     "Prompt:\n" + ChatGPTImport.prompt + "\nClaude said:"] {
            do {
                _ = try ChatGPTImport.parse(copy)
                preconditionFailure("Imported an extractor prompt")
            } catch ChatGPTImport.ImportError.promptOnly { }
        }
        let expected = try ChatGPTImport.parse(untitled)
        let guide = """
        ## 3. My everyday writing voice
        Voice basis — casual chats
        Voice notes — Short questions, very little punctuation.
        Reaction — that was surprisingly good
        Invitation — I'd do that again, wanna come?
        """
        let withGuide = untitled + "\n\n" + guide
        let combined = try ChatGPTImport.parse(ChatGPTImport.prompt + "\nChatGPT said:\n" + withGuide)
        precondition(combined.isAIReport && combined.rows[0].text == "AI report\n" + withGuide)
        let hometown = "Hometown: [São João del-Rei | BR | educated guess]"
        let portrait = "## 1. Portrait\n" + untitled + "\n" + hometown + "\n\n" + guide
        let pasted = try ChatGPTImport.parse(ChatGPTImport.prompt + "\nClaude said:\n" + portrait)
        precondition(pasted.isAIReport && pasted.rows[0].text == portrait)
        let fieldsWithGuide = try JSONDecoder().decode([String?].self, from: Data(combined.jsonLines.utf8))
        precondition(fieldsWithGuide.count == 6 && fieldsWithGuide.last! == combined.rows[0].text)
        try reject(guide)
        try reject(guide.replacingOccurrences(of: "\n", with: " "))
        try reject("## 1. Portrait\n" + guide)
        try reject("**Voice basis:** casual chats\n" + guide)
        let excerpt = """
        ## 4. In my own words
        Moment 1 — funny
        Original words — Is the lighthouse supposed to have legs
        Original words — I may have drawn a flamingo
        Setup — My first sketch
        Private context — A drawing exercise in a chat.
        """
        for suffix in [excerpt, guide + "\n" + excerpt, excerpt.replacingOccurrences(of: "\n", with: " "),
                       "Original words — " + String(repeating: "A private string. ", count: 10)] {
            try reject(suffix)
            try reject("## 1. Portrait\n" + suffix)
            let full = try ChatGPTImport.parse(untitled + "\n\n" + suffix)
            precondition(full.isAIReport && full.rows[0].text.hasSuffix(suffix.trimmingCharacters(in: .whitespacesAndNewlines)))
        }
        let echoed = try ChatGPTImport.parse(legacy + "\n" + rewrapped + "\nChatGPT said:\n" + untitled)
        precondition(echoed == expected)
        for copy in [plain, fence + "\n" + plain + "\n" + fence, fence + "jsonl\n" + plain + "\n" + fence] {
            let structured = try ChatGPTImport.parse(legacy + "\n\n" + copy)
            precondition(structured == document)
        }
        let quotation = try ChatGPTImport.parse(untitled + "\n\nYou once used the question “" + legacy + "”")
        precondition(quotation.isAIReport && quotation.rows[0].text.contains(legacy))

        let malformed = [
            "", "\n  ", "[]", " [ ] ", ChatGPTImport.prompt, "Summary", "{}",
            "Personal profile report\n\n", "Meeting notes\n\nA long paragraph.",
            "Personality report\n\n" + rows[0] + "\n[", "Personal context report\n\u{0}broken",
            report.jsonLines,
            "[\(rows[0])]", rows[0] + "\n" + rows[0], rows[0] + "\n" + rows[1].dropLast(),
            #"["e01","s01",null,"2022","said"]"#,
            #"["e01","s01",null,"2022","said","hello",null]"#,
            #"["e01","s01",null,"2022","said",null]"#,
            #"["e01","s01",null,"2022","said",false]"#,
            #"["e01","s01",null,"2022","said"," \t"]"#,
            #"["e01","s01",null,"2022","said","hello\u0000"]"#,
            #"["e01","s01",null,"2022","predicted","hello"]"#,
            #"["e01",null,"s01","2022","said","hello"]"#,
            #"["e01","x01","g01","2022","said","hello"]"#,
            #"["e01","s00",null,"2022","said","hello"]"#,
            #"["e01","s01","g1","2022","said","hello"]"#,
            #"["s01",null,null,null,"did","hello"]"#,
            #"["e00",null,null,null,"did","hello"]"#,
            #"[null,null,null,null,"did","hello"]"#
        ]
        for bad in malformed {
            try reject(bad)
        }
        for date in ["", "0000", "2025-02-29", "2024-02-30", "2024-04-31", "2024-13", "2024-00",
                     "2023-1-12", "2023-01-00", "2023-01-01T00:00", "2023-01-01-", "none"] {
            try reject(rows[0].replacingOccurrences(of: "2024-02-29", with: date))
        }
        do {
            _ = try ChatGPTImport.parse(rows[0] + "\n\n" + rows[0])
            preconditionFailure("Accepted duplicate evidence")
        } catch ChatGPTImport.ImportError.duplicateID(3) { }
        do {
            _ = try ChatGPTImport.parse(rows[0] + "\n{")
            preconditionFailure("Accepted truncated response")
        } catch ChatGPTImport.ImportError.invalidLine(2) { }

        print("ChatGPT v4 import passed Unicode, JSONL, grouped evidence, dates, malformed replies and round trips.")
    }

    private static func reject(_ text: String) throws {
        do {
            _ = try ChatGPTImport.parse(text)
            preconditionFailure("Accepted malformed response")
        } catch is ChatGPTImport.ImportError { }
    }
}
