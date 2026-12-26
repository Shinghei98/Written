import Foundation

// swiftc -D WRITTEN_INTERNAL_RECALL Written/Models/{BanList,Modality,TreeState,DistilledRecord}.swift Written/Services/{ChatGPTImport,ChatGPTDistiller,PendingPersonalityAnswers,PersonalityDeck}.swift tools/test_personality_analysis.swift -o /tmp/rose-check && /tmp/rose-check
enum AccountScope {
    static var owner = UUID().uuidString
    static var current: String { owner }
    static func key(_ name: String) -> String { name + ".test." + owner }
}

enum AppConfig {
    static let internalAPIReplayEnabled = true
    static let xReplayEnabled = true
}

@main enum PersonalityChecks {
    @MainActor
    static func main() async throws {
        var tree = TreeState.empty
        for stage in [Modality.plans, .media, .lifestyle, .music] {
            precondition(tree.nextModality == stage && !tree.canOpen(.personality))
            tree.branches[stage] = ModalityMetrics.none
        }
        precondition(!tree.canOpen(.personality) && tree.nextModality == nil)
        for option in [Modality.games, .pets] {
            var candidate = tree
            candidate.branches[option] = ModalityMetrics.none
            precondition(candidate.canOpen(.personality) && candidate.nextModality == .personality)
            let plant = candidate
            candidate.branches[.personality] = ModalityMetrics.none
            precondition(candidate.nextModality == nil && candidate.plant == plant)
        }
        tree.branches[.games] = ModalityMetrics.none
        tree.branches[.pets] = ModalityMetrics.none
        precondition(tree.nextModality == .personality)
        tree.branches.removeValue(forKey: .lifestyle)
        precondition(!tree.canOpen(.personality) && tree.nextModality == .lifestyle)
        precondition(Modality.personality.sources == ["chatgpt", "claude", "gemini"])
        precondition(Modality.personality.sourceLabels == ["ChatGPT", "Claude", "Gemini"])

        let routes: [(PersonalityProvider, String, String)] = [
            (.chatGPT, "https://chatgpt.com/", "q"),
            (.claude, "https://claude.ai/new", "q"),
            (.gemini, "https://gemini.google.com/app", "prompt")
        ]
        for (provider, base, parameter) in routes {
            precondition(provider.newChatURL.absoluteString == base)
            var link = URLComponents(string: provider.draftURL.absoluteString)!
            precondition(link.queryItems == [URLQueryItem(name: parameter, value: ChatGPTImport.prompt)])
            link.query = nil
            precondition(link.url == provider.newChatURL)
        }

        let id = UUID()
        let key = id.uuidString.lowercased()
        let input = #"["e01","s01","g01","2024","did","I repaired a clock; gear = brass."]"#
        let document = try ChatGPTImport.parse(input)
        let record = ChatGPTDistiller.record(document, id: id, provider: .chatGPT)
        precondition(record.detail == input && record.extraValue("import_id") == key)
        precondition(record.extraValue("format") == nil)
        let report = try ChatGPTImport.parse("Personal Profile Report\n\nAn interpretation of a preference for quiet spaces.")
        let imported = ChatGPTDistiller.record(report, id: id, provider: .chatGPT)
        precondition(imported.extraValue("format") == "ai_report_v1")
        precondition(imported.detail == report.jsonLines && imported.extraValue("provider") == "chatgpt")
        precondition(PersonalityAnalysis.resolve([imported]) == PersonalityAnalysis(importID: id, completed: false))
        let digest = String(repeating: "0a", count: 32)
        func receipt(_ resultID: String, _ hash: String, provider: String? = nil) -> DistilledRecord {
            DistilledRecord(source: "chatgpt", dataType: "personality_result", itemID: "current",
                            name: "", creator: "", detail: "",
                            extra: "import_id=\(resultID);prediction_sha256=\(hash)" + (provider.map { ";provider=\($0)" } ?? ""),
                            collectedAt: Date())
        }
        let matching = receipt(key, digest)
        let pending = PersonalityAnalysis(importID: id, completed: false)
        let finished = PersonalityAnalysis(importID: id, completed: true)
        let last = StoryCheckpoint(owner: AccountScope.current, importID: id, revision: "one", phase: .understanding)
        precondition(!StoryCheckpoint(owner: last.owner, importID: id, revision: "one", phase: .reading).advances(last))
        precondition(StoryCheckpoint(owner: last.owner, importID: id, revision: "one", phase: .consolidating).advances(last))
        precondition(StoryCheckpoint(owner: last.owner, importID: id, revision: "two", phase: .gathering).advances(last))
        StoryCheckpoint.cache(last)
        precondition(StoryCheckpoint.cached() == last)
        StoryCheckpoint.cache(nil)
        #if WRITTEN_INTERNAL_RECALL
        var window = PersonalityImportWindow()
        let owner = AccountScope.owner
        // No questions or review page before this exact report completes.
        var eligible = tree
        eligible.branches[.lifestyle] = ModalityMetrics.none
        var uploading = PersonalityImportWindow()
        precondition(!uploading.hasUploads)
        uploading.connected()
        let photos = uploading.beginUpload(source: "photos")
        precondition(uploading.hasUploads)
        precondition(uploading.request(owner: owner, report: pending, busy: false) == nil)
        precondition(!pending.canReview(owner: owner, tree: eligible))
        precondition(finished.canReview(owner: owner, tree: eligible))
        precondition(!finished.canReview(owner: owner, tree: tree))
        precondition(!finished.canReview(owner: "local", tree: eligible))
        try await checkResume(owner: owner, importID: id)
        precondition(uploading.finishUpload(photos, source: "photos"))
        precondition(!uploading.hasUploads)
        precondition(uploading.request(owner: owner, report: pending, busy: false) != nil)
        precondition(window.request(owner: owner, report: nil, busy: false) == nil)
        precondition(window.request(owner: owner, report: finished, busy: false) == nil)
        let restored = finished.restored
        precondition(restored == pending && !restored.canReview(owner: owner, tree: eligible))
        let pastBloom = PersonalityReviewSession(owner: owner, previousBloom: finished.importID)
        precondition(restored.hasOpenedFlower(owner: owner, review: pastBloom))
        precondition(finished.hasOpenedFlower(owner: owner, review: pastBloom))
        precondition(!restored.hasOpenedFlower(owner: UUID().uuidString, review: pastBloom))
        let nextImport = PersonalityAnalysis(importID: UUID(), completed: false)
        precondition(!nextImport.hasOpenedFlower(owner: owner, review: pastBloom))
        let untouched = PersonalityReviewSession(owner: owner, previousBloom: nil)
        precondition(!finished.hasOpenedFlower(owner: owner, review: untouched))
        precondition(window.request(owner: owner, report: restored, busy: false) != nil)
        PersonalityImportWindow.unstagedSources.insert("steam")
        AccountScope.owner = UUID().uuidString
        precondition(PersonalityImportWindow.unstagedSources.isEmpty)
        AccountScope.owner = owner
        precondition(PersonalityImportWindow.unstagedSources == ["steam"])
        PersonalityImportWindow.unstagedSources = []
        precondition(window.request(owner: owner, report: pending, busy: true) == nil)
        let firstRequest = window.request(owner: owner, report: pending, busy: false)
        precondition(firstRequest != nil)
        window.connected()
        let firstUpload = window.beginUpload(source: "steam")
        let secondUpload = window.beginUpload(source: "steam")
        precondition(window.finishUpload(secondUpload, source: "steam"))
        precondition(window.request(owner: owner, report: pending, busy: false) == nil)
        window.connected()
        precondition(window.request(owner: owner, report: pending, busy: false) == nil)
        // A stale upload must not be retried over the more recent response.
        precondition(!window.finishUpload(firstUpload, source: "steam"))
        let ready = window.request(owner: owner, report: pending, busy: false)
        precondition(ready != nil && ready != firstRequest)
        precondition(ready != window.request(owner: UUID().uuidString, report: pending, busy: false))
        precondition(ready != window.request(owner: owner,
            report: PersonalityAnalysis(importID: UUID(), completed: false), busy: false))
        #endif
        precondition(PersonalityAnalysis.resolve([matching]) == nil)
        precondition(PersonalityAnalysis.resolve([record]) == pending)
        precondition(PersonalityAnalysis.resolve([record, receipt(UUID().uuidString, digest)]) == pending)
        precondition(PersonalityAnalysis.resolve([record, receipt(key, "incomplete")]) == pending)
        precondition(PersonalityAnalysis.resolve([record, receipt(key, String(repeating: "z", count: 64))]) == pending)
        precondition(PersonalityAnalysis.resolve([record, receipt(key, digest + ";removed_by_user=true")]) == pending)
        precondition(PersonalityAnalysis.resolve([record, matching, matching]) == pending)
        precondition(PersonalityAnalysis.resolve([matching, record]) == finished)
        let legacy = DistilledRecord(source: "chatgpt", dataType: "personality_v4", itemID: "current",
                                    name: "ChatGPT", creator: "", detail: input, extra: "import_id=\(key)",
                                    collectedAt: Date())
        precondition(PersonalityAnalysis.resolve([legacy, matching]) == finished)
        let oldCache = Data(#"{"importID":"\#(key)","completed":true}"#.utf8)
        let decoded = try JSONDecoder().decode(PersonalityAnalysis.self, from: oldCache)
        precondition(decoded == finished)
        for provider in PersonalityProvider.allCases {
            precondition(Modality.owning(source: provider.rawValue) == .personality)
            let row = ChatGPTDistiller.record(document, id: id, provider: provider)
            precondition(row.name == provider.name && row.extraValue("provider") == provider.rawValue)
            precondition(row.detail == input && row.source == record.source && row.itemID == record.itemID)
            let done = PersonalityAnalysis(importID: id, completed: true, provider: provider)
            let correct = receipt(key, digest, provider: provider.rawValue)
            precondition(PersonalityAnalysis.resolve([row, correct]) == done)
            precondition(PersonalityAnalysis.resolve([row, matching])?.completed == (provider == .chatGPT))
            let wrong = receipt(key, digest, provider: provider == .gemini ? "claude" : "gemini")
            precondition(PersonalityAnalysis.resolve([row, wrong])?.completed == false)
            PersonalityAnalysis.cache(done)
            precondition(PersonalityAnalysis.cached() == done)
        }
        let first = AccountScope.owner
        PersonalityAnalysis.cache(finished)
        #if WRITTEN_INTERNAL_RECALL
        PersonalityAnalysis.openedImportID = finished.importID
        PersonalityAnalysis.bloomedImportID = finished.importID
        PersonalityAnalysis.cache(finished)
        #endif
        AccountScope.owner = UUID().uuidString
        precondition(PersonalityAnalysis.cached() == nil)
        #if WRITTEN_INTERNAL_RECALL
        precondition(PersonalityAnalysis.openedImportID == nil)
        precondition(PersonalityAnalysis.bloomedImportID == nil)
        #endif
        AccountScope.owner = first
        precondition(PersonalityAnalysis.cached() == finished)
        #if WRITTEN_INTERNAL_RECALL
        precondition(PersonalityAnalysis.openedImportID == finished.importID)
        precondition(PersonalityAnalysis.bloomedImportID == finished.importID)
        PersonalityAnalysis.cache(PersonalityAnalysis(importID: UUID(), completed: false))
        precondition(PersonalityAnalysis.openedImportID == nil)
        precondition(PersonalityAnalysis.bloomedImportID == nil)
        #endif
        PersonalityAnalysis.cache(nil)
        precondition(PersonalityAnalysis.cached() == nil)
        print("Personality unlocks, receipt matching and account isolation passed.")
    }

    #if WRITTEN_INTERNAL_RECALL
    @MainActor
    static func checkResume(owner: String, importID: UUID) async throws {
        func question(_ id: String) -> PersonalityQuestion { .init(id: id, text: "?", position: 1) }
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: root) }
        let store = PendingPersonalityAnswers(owner: owner, importID: importID, root: root)
        // Start with an actual pre-update outbox. One new swipe can occur
        // before the older answers have reached the server.
        let folder = root.appendingPathComponent("written-answers-v1", isDirectory: true)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let file = folder.appendingPathComponent(owner + "-" + importID.uuidString + ".plist")
        try PropertyListEncoder().encode(["oldYes": true, "oldNo": false]).write(to: file)
        let legacy = try store.load()
        precondition(legacy == ["oldYes": .yes, "oldNo": .no])
        try store.stage("new", value: .neutral)
        var replay = [String: PersonalityAnswer]()
        try await store.flush { id, value in
            replay[id] = value
            return true
        } refused: { _ in preconditionFailure() }
        precondition(replay == ["oldYes": .yes, "oldNo": .no, "new": .neutral])

        // The previous three-way swipe outbox also survives this change.
        let old = ["a": PersonalityAnswer.neutral, "b": .no, "c": .yes]
        try PropertyListEncoder().encode(old).write(to: file)
        var migrated = [String: PersonalityAnswer]()
        try await store.flush { id, value in
            migrated[id] = value
            return true
        } refused: { _ in preconditionFailure() }
        precondition(migrated == old)
        // Queue a parent and child offline. Their confirmation order must
        // survive a relaunch and a failed first transmission.
        try store.stage("parent", value: .yes)
        try store.stage("child", value: .no)
        do {
            try await store.flush { id, _ in
                precondition(id == "parent")
                throw URLError(.networkConnectionLost)
            } refused: { _ in preconditionFailure() }
            preconditionFailure("Expected a lost acknowledgement")
        } catch is URLError {}
        let relaunched = PendingPersonalityAnswers(owner: owner, importID: importID, root: root)
        var order: [String] = []
        try await relaunched.flush { id, _ in
            order.append(id)
            return true
        } refused: { _ in preconditionFailure() }
        precondition(order == ["parent", "child"])
        let preview = [question("one"), question("two")]
        var deck = PersonalityDeck()
        deck.receive(preview)
        for row in preview {
            let answer: PersonalityAnswer = row.id == "two" ? .yes : .no
            try store.stage(row.id, value: answer)
            precondition(deck.take(row, answer: answer))
        }
        precondition(deck.rows.isEmpty)

        // Terminate before receiving either acknowledgement, then remount
        // against a stale list that also contains a newly verified card.
        let returning = PendingPersonalityAnswers(owner: owner, importID: importID, root: root)
        let pending = try returning.load()
        precondition(pending == ["one": .no, "two": .yes])
        let other = try PendingPersonalityAnswers(owner: UUID().uuidString, importID: importID, root: root).load()
        let replacement = try PendingPersonalityAnswers(owner: owner, importID: UUID(), root: root).load()
        precondition(other.isEmpty && replacement.isEmpty)
        var recorded = [String: PersonalityAnswer]()
        do {
            try await store.flush { id, value in
                recorded[id] = value
                throw URLError(.networkConnectionLost)
            } refused: { _ in preconditionFailure() }
            preconditionFailure("Transport failure was hidden")
        } catch let error as URLError {
            precondition(error.code == .networkConnectionLost)
        }
        var resumed = PersonalityDeck()
        resumed.restorePending(try returning.load())
        try await returning.flush { id, value in
            // A lost acknowledgement must retry the same decision.
            if let existing = recorded[id] { precondition(existing == value) }
            recorded[id] = value
            return true
        } refused: { _ in preconditionFailure() }
        precondition(recorded == pending)
        let saved = try store.load()
        precondition(saved.isEmpty)
        resumed.receive(preview + [question("three")])
        precondition(resumed.rows.map(\.id) == ["three"])
        try returning.stage("three", value: .neutral)
        precondition(resumed.take(question("three"), answer: .neutral))
        do {
            try await returning.flush { id, value in
                precondition(id == "three" && value == .neutral)
                throw URLError(.timedOut)
            } refused: { _ in preconditionFailure() }
            preconditionFailure("Neutral submission could not have succeeded")
        } catch let error as URLError {
            precondition(error.code == .timedOut)
        }
        let interrupted = try store.load()
        precondition(interrupted == ["three": .neutral])
        resumed.restorePending(try returning.load())
        try await returning.flush { id, value in
            precondition(id == "three" && value == .neutral)
            return false
        } refused: { id in
            resumed.retryOnNextRead(id)
        }
        let afterRefusal = try store.load()
        precondition(afterRefusal.isEmpty)
        resumed.receive([question("four")])
        precondition(resumed.rows.map(\.id) == ["four"])
        precondition(resumed.failed == ["three"])
        try returning.stage("four", value: .neutral)
        store.clear()
        let cleared = try returning.load()
        precondition(cleared.isEmpty)
        print("Legacy answers, neutral retries, interrupted submissions and resume passed.")
    }
    #endif
}
