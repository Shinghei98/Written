import Foundation

// The model and request types are real. No account, uploads or transport.
enum AccountScope {
    static var current = UUID().uuidString.lowercased()
    static func key(_ name: String) -> String { "\(name).test.\(current)" }
}

#if !WRITTEN_CAMPUS_STUDENT
enum AppConfig {
    static let internalAPIReplayEnabled = true
    static let xReplayEnabled = true
}
#endif

enum PostgREST {
    static var calls = [String]()
    static var arguments = [String: Any]()
    static var reply = "absent"
    static var switchAccount = false
    static var loseResponse = false

    static func callFunction(_ name: String, arguments: [String: Any], expectedOwner: String?) async throws -> [[String: Any]] {
        precondition(expectedOwner == AccountScope.current)
        calls.append(name)
        self.arguments = arguments
        if loseResponse { throw URLError(.timedOut) }
        if switchAccount { AccountScope.current = UUID().uuidString.lowercased() }
        return [["state": reply]]
    }
}

@main enum CampusProfileChecks {
    static func main() async throws {
        let owner = AccountScope.current
        let id = UUID()
        let request = PersonalityImportWindow.Request(owner: owner, importID: id, revision: UUID())
        #if WRITTEN_CAMPUS_SQL
        if CommandLine.arguments.last == "--sql" {
            try await emitSyntheticImport(request)
            return
        }
        #endif
        #if WRITTEN_CAMPUS_STUDENT
        precondition(!AppConfig.internalAPIReplayEnabled && !AppConfig.xReplayEnabled)
        // With no prior connections, only the pasted text is submitted.
        let textOnly = CampusProfile.Scope(request: request, connections: ["user"])
        precondition(TreeState.empty.canOpen(.personality))
        precondition(textOnly.supported && textOnly.sources == ["chatgpt"])
        let complete = PersonalityAnalysis(importID: id, completed: true)
        precondition(complete.canReview(owner: owner, tree: .empty))
        precondition(!complete.canReview(owner: "local", tree: .empty))
        precondition(!AppConfig.semanticIngestionEnabled && AppConfig.semanticIngestionURL == nil)
        precondition(!Modality.lifestyle.sources.contains("health"))
        // Every analysis source needs a description. Only sources offered for a
        // new, ordinary connection may reach Connect and save.
        precondition(Set(CampusConnectionReview.details.keys) ==
                     CampusProfile.supported.subtracting(["health", "location"]))
        let reviewed = Set(Modality.allCases.filter { $0 != .personality }.flatMap { $0.sources })
            .subtracting(["petsmart", "photos"])
        precondition(reviewed.count == 14)
        for source in reviewed {
            let notice = CampusConnectionReview(source: source, owner: owner)!
            precondition(!notice.records.isEmpty)
            precondition(notice.canConnect(currentOwner: owner, available: [source]))
            precondition(!notice.canConnect(currentOwner: UUID().uuidString, available: [source]))
            precondition(!notice.canConnect(currentOwner: owner, available: []))
            precondition(notice.savesLogin ==
                         ["amazon", "prime_video", "crunchyroll", "chewy", "petco"].contains(source))
            precondition(CampusConnectionReview(source: source, owner: "local") == nil)
        }
        for source in ["health", "location", "music_library", "netflix", "petsmart", "twitter",
                       "chatgpt", "claude", "gemini", "photos", "user", "unknown"] {
            precondition(CampusConnectionReview(source: source, owner: owner) == nil)
        }
        for sensitive in ["health", "location"] {
            let restored = CampusProfile.Scope(request: request, connections: [sensitive, "photos"])
            precondition(!restored.supported && restored.sources.contains(sensitive))
        }
        let choices = (0..<CampusPhotos.limit).map { "sample-\($0)" }
        let generation = "selected-v1:" + UUID().uuidString
        precondition(CampusPhotos([]) == nil && CampusPhotos(["a", "a"]) == nil && CampusPhotos([""]) == nil)
        precondition(CampusPhotos(choices + ["extra"]) == nil)
        let selected = CampusPhotos(choices)!
        selected.save(owner: owner, generation: generation)
        precondition(CampusPhotos.load(owner: owner, generation: generation)?.identifiers == choices)
        precondition(CampusPhotos.load(owner: UUID().uuidString, generation: generation) == nil)
        precondition(CampusPhotos.load(owner: owner, generation: "visible-library-v1:legacy") == nil)
        precondition(CampusPhotos.load(owner: owner, generation: nil) == nil)
        let next = generation + "-next"
        CampusPhotos(["replacement"])!.save(owner: owner, generation: next)
        precondition(CampusPhotos.load(owner: owner, generation: generation) == nil)
        CampusPhotos.forget(owner: owner)
        precondition(CampusPhotos.load(owner: owner, generation: next) == nil)
        // Only a fresh, absent import on a routed account can start a transfer.
        for state in CampusProfile.State.allCases {
            PostgREST.reply = state.rawValue
            do {
                try await CampusEnrollment.requireActiveRoute(owner: owner)
                precondition(state == .absent)
            } catch CampusEnrollment.unavailable {
                precondition(state != .absent)
            }
            precondition(PostgREST.calls.last == "campus_profile_status")
            precondition(PostgREST.arguments.keys.sorted() == ["p_import_id"])
        }
        PostgREST.switchAccount = true
        PostgREST.reply = "absent"
        do {
            try await CampusEnrollment.requireActiveRoute(owner: owner)
            preconditionFailure("Wrong-account student preflight")
        } catch is CancellationError {}
        AccountScope.current = owner
        PostgREST.switchAccount = false
        PostgREST.loseResponse = true
        do {
            try await CampusEnrollment.requireActiveRoute(owner: owner)
            preconditionFailure("Student preflight accepted an unknown route")
        } catch let error as URLError { precondition(error.code == .timedOut) }
        PostgREST.loseResponse = false
        precondition(PostgREST.calls.allSatisfy { $0 == "campus_profile_status" })
        PostgREST.calls = []
        #endif
        let scope = CampusProfile.Scope(request: request, connections: ["photos", "user", "apple_music"])
        let names = ["apple_music", "chatgpt", "photos"]
        precondition(scope.supported && scope.sources == names)
        precondition(CampusProfile.supported.count == 22)
        let other = CampusProfile.Scope(request: .init(owner: owner, importID: UUID(), revision: UUID()),
                                        connections: ["photos", "chatgpt"])
        let unknown = CampusProfile.Scope(request: request, connections: ["unreviewed"])
        precondition(!unknown.supported)

        let solo = CampusProfile.Scope(request: request, connections: [])
        precondition(solo.sources == ["chatgpt"] && solo.supported)
        let doc = try ChatGPTImport.parse("""
        ## 1. What I’ve come to understand about you
        You play chess in a local club on Friday nights.
        You also take a folding chess set to the park every weekend.
        """)
        for provider in [PersonalityProvider.chatGPT, .claude, .gemini] {
            let row = ChatGPTDistiller.record(doc, id: id, provider: provider)
            precondition(row.source == "chatgpt" && row.dataType == "personality_v4" && row.itemID == "current")
            precondition(row.extraValue("format") == "ai_report_v1")
            precondition(row.extraValue("import_id") == id.uuidString.lowercased())
            precondition(row.extraValue("provider") == provider.rawValue)
        }

        // A valid story can predate admission. A pending, stale or different
        // account's report must never short-circuit the cloud consent flow.
        let pending = PersonalityAnalysis(importID: id, completed: false)
        let published = PersonalityAnalysis(importID: id, completed: true)
        let checkpoint = StoryCheckpoint(owner: owner, importID: id, revision: "current", phase: .consolidating)
        precondition(CampusProfile.published((published, checkpoint), state: .absent, for: request, pending: pending))
        precondition(!CampusProfile.published(nil, state: .absent, for: request, pending: pending))
        precondition(!CampusProfile.published((pending, checkpoint), state: .absent, for: request, pending: pending))
        precondition(!CampusProfile.published((published, checkpoint), state: .absent, for: other.request, pending: pending))
        let wrong = PersonalityAnalysis(importID: id, completed: true, provider: .claude)
        precondition(!CampusProfile.published((wrong, checkpoint), state: .absent, for: request, pending: pending))
        for invalid in [StoryCheckpoint(owner: UUID().uuidString, importID: id, revision: "current", phase: .reading),
                        StoryCheckpoint(owner: owner, importID: UUID(), revision: "current", phase: .reading),
                        StoryCheckpoint(owner: owner, importID: id, revision: "", phase: .reading)] {
            precondition(!CampusProfile.published((published, invalid), state: .absent, for: request, pending: pending))
        }

        for value in CampusProfile.State.allCases {
            let decoded = try CampusProfile.State.decode([["state": value.rawValue]])
            precondition(decoded == value)
            let opens = CampusProfile.published((published, checkpoint), state: value, for: request, pending: pending)
            precondition(opens == (value == .absent || value == .complete))
        }
        let invalid: [[[String: Any]]] = [[], [["state": "trusted"]], [["value": "queued"]],
                                          [["state": "queued"], ["state": "running"]], [["state": true]]]
        for rows in invalid { precondition((try? CampusProfile.State.decode(rows)) == nil) }

        var client = CampusProfile()
        let first = client.work(for: scope)
        precondition(!client.canStop(scope))
        for state in CampusProfile.State.allCases {
            var isolated = CampusProfile()
            isolated.show(.server(state), for: first)
            let eligible = [.queued, .running, .held].contains(state)
            precondition(isolated.canStop(scope) == eligible && !isolated.canStop(other))
            if !eligible {
                isolated.stop(scope)
                precondition(!scope.stopping && isolated.work(for: scope) == first)
            }
        }
        #if WRITTEN_CAMPUS_STUDENT
        // Restored, unenrolled accounts see only the familiar connected row.
        // Opening it to recheck access must never grant consent.
        var restored = CampusProfile()
        for passive in [CampusProfile.Progress.checking, .server(.denied), .server(.unavailable),
                        .server(.expired), .server(.revoked), .unknown] {
            restored.show(passive, for: first)
            precondition(!restored.personalityExpanded(scope, preference: nil))
            precondition(restored.personalityExpanded(scope, preference: true))
            precondition(restored.begin(first) == .status)
        }
        restored.refresh(scope)
        precondition(restored.begin(restored.work(for: scope)) == .status)
        restored.show(.server(.absent), for: restored.work(for: scope))
        precondition(restored.personalityExpanded(scope, preference: nil))
        precondition(!restored.personalityExpanded(scope, preference: false))
        restored.approve(scope)
        precondition(restored.personalityExpanded(scope, preference: false))
        for state in [CampusProfile.State.queued, .running, .held] {
            restored.show(.server(state), for: restored.work(for: scope))
            precondition(restored.personalityExpanded(scope, preference: false))
            precondition(!restored.personalityExpanded(other, preference: nil))
        }
        #endif
        var refused = CampusProfile()
        refused.show(.server(.absent), for: first)
        refused.approve(scope)
        let refusedWork = refused.work(for: scope)
        precondition(refused.begin(refusedWork) == .request)
        refused.show(.server(.denied), for: refusedWork)
        precondition(!refused.canStop(scope))
        #if WRITTEN_CAMPUS_STUDENT
        precondition(refused.personalityExpanded(scope, preference: true))
        precondition(!refused.personalityExpanded(scope, preference: nil))
        #endif
        var paused = CampusProfile()
        paused.show(.server(.running), for: first)
        paused.refresh(scope)
        for progress in [CampusProfile.Progress.checking, .unknown, .server(.denied)] {
            paused.show(progress, for: paused.work(for: scope))
            precondition(paused.canStop(scope) && !paused.canStop(other))
            #if WRITTEN_CAMPUS_STUDENT
            precondition(paused.personalityExpanded(scope, preference: false))
            #endif
        }
        paused.show(.server(.complete), for: paused.work(for: scope))
        precondition(!paused.canStop(scope))
        precondition(CampusProfile.pollDelay(queuedChecks: 0, jitter: 0) == 3)
        precondition(CampusProfile.pollDelay(queuedChecks: 2, jitter: 0.5) == 6.5)
        precondition(CampusProfile.pollDelay(queuedChecks: 1000, jitter: 1) == 16)
        client.approve(scope)
        precondition(client.begin(first) == .status) // no eligibility response
        let status = try await CampusProfile.call(.status, scope: scope)
        precondition(status == .absent && PostgREST.calls == ["campus_profile_status"])
        precondition(PostgREST.arguments.keys.sorted() == ["p_import_id"])
        client.show(.server(status), for: first)
        client.approve(scope)
        let approved = client.work(for: scope)
        precondition(first != approved && client.begin(approved) == .request)
        // An interrupted submission may only be checked, never automatically retried.
        precondition(client.begin(approved) == .status)
        let asset = PhotoObject(identifier: "synthetic", modified: nil, receipts: [:])
        let photos = PhotoManifest.ready([["file": asset.file, "kind": "captured", "favourite": true,
                                           "pixels": "3000x4000", "created": "2025-01-01T00:00:00Z"]])
        PostgREST.reply = "queued"
        let queued = try await CampusProfile.call(.request, scope: scope, manifest: photos)
        precondition(queued == .queued && PostgREST.calls.last == "request_campus_profile")
        let args = PostgREST.arguments
        precondition(args.keys.sorted() == ["p_import_id", "p_photo_manifest", "p_policy", "p_sources"])
        precondition(args["p_sources"] as? [String] == names)
        precondition(args["p_policy"] as? String == "campus-profile-us-v1")
        precondition(args["p_import_id"] as? String == id.uuidString.lowercased())
        precondition((args["p_photo_manifest"] as? PhotoManifest.Row)?["count"] as? Int == 1)

        for state in CampusProfile.State.allCases where state != .absent {
            client.show(.server(state), for: approved)
            client.approve(scope)
            precondition(client.begin(client.work(for: scope)) == .status)
        }
        for changed in [other, CampusProfile.Scope(request: request, connections: ["health"]),
                        CampusProfile.Scope(request: .init(owner: owner, importID: id, revision: UUID()),
                                            connections: ["photos", "apple_music"])] {
            client.show(.server(.absent), for: client.work(for: scope))
            client.approve(scope)
            precondition(client.begin(client.work(for: changed)) == .status)
        }

        // A timeout after sending must not reauthorize a new attempt.
        client.show(.server(.absent), for: client.work(for: scope))
        client.approve(scope)
        let previous = client.work(for: scope)
        PostgREST.loseResponse = true
        do {
            _ = try await CampusProfile.call(client.begin(previous), scope: scope, manifest: photos)
            preconditionFailure("Expected lost response")
        } catch let error as URLError { precondition(error.code == .timedOut) }
        PostgREST.loseResponse = false
        precondition(client.begin(previous) == .status)
        client.stop(scope)
        defer { scope.clearStop() }
        client.show(.server(.running), for: previous)
        precondition(client.progress(for: scope) == .stopping && !other.stopping)
        var reopened = CampusProfile()
        precondition(reopened.canStop(scope) && !reopened.canStop(other))
        #if WRITTEN_CAMPUS_STUDENT
        precondition(reopened.personalityExpanded(scope, preference: false))
        #endif
        precondition(reopened.begin(reopened.work(for: scope)) == .revoke)
        let count = PostgREST.calls.count
        for denied in [unknown, scope] {
            do {
                _ = try await CampusProfile.call(.request, scope: denied, manifest: photos)
                preconditionFailure("Unsupported or stopped admission")
            } catch is CancellationError {}
        }
        precondition(PostgREST.calls.count == count)
        PostgREST.reply = "revoked"
        let revoked = try await CampusProfile.call(.revoke, scope: scope)
        precondition(revoked == .revoked && PostgREST.calls.last == "revoke_campus_profile")
        precondition(PostgREST.arguments.keys.sorted() == ["p_import_id"])
        scope.clearStop()
        precondition(!scope.stopping)

        PostgREST.switchAccount = true
        do {
            _ = try await CampusProfile.call(.status, scope: scope)
            preconditionFailure("Accepted a late response after sign-out")
        } catch is CancellationError {}
        do {
            _ = try await CampusProfile.call(.request, scope: scope, manifest: photos)
            preconditionFailure("Requested for previous account")
        } catch is CancellationError {}
        precondition(PostgREST.calls == ["campus_profile_status", "request_campus_profile",
                                         "request_campus_profile", "revoke_campus_profile", "campus_profile_status"])
        print("PASS: campus source scope, one-time approval, status, account changes and persistent stop.")
    }
}
