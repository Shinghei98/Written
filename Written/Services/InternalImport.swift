#if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
import Foundation

/// Private import provenance. Campus builds share the server's historical
/// marker format, but only a separate per-import decision can admit a job.
actor InternalImport {
    static let shared = InternalImport()

    private var savedOwner: String?
    private var pending: [String: Task<Bool, Never>] = [:]
    private var erasing: Set<String> = []
    private var acceptedRequest: PersonalityImportWindow.Request?

    func record(owner: String) async -> Bool {
        #if WRITTEN_CAMPUS_STUDENT
        // Never treat a cached marker, a photo selection or an earlier
        // connection as continued enrollment after a pause or expiry.
        do { try await CampusEnrollment.requireActiveRoute(owner: owner) }
        catch { return false }
        #endif
        guard !Task.isCancelled, !erasing.contains(owner), !SyncService.hasPendingDisconnect(owner: owner),
              UUID(uuidString: owner) != nil, AccountScope.current == owner else { return false }
        if savedOwner == owner { return true }
        if let task = pending[owner] { return await task.value }

        let task = Task { await Self.upload(owner: owner) }
        pending[owner] = task
        let success = await task.value
        guard !task.isCancelled else { return false }
        pending[owner] = nil
        guard success, !erasing.contains(owner),
              AccountScope.current == owner else { return false }
        savedOwner = owner
        return true
    }

    func beginErasure(owner: String) {
        erasing.insert(owner)
        if acceptedRequest?.owner == owner { acceptedRequest = nil }
        if savedOwner == owner { savedOwner = nil }
        pending.removeValue(forKey: owner)?.cancel()
    }

    func finishErasure(owner: String) { erasing.remove(owner) }

    private func photoManifest(_ request: PersonalityImportWindow.Request, photosConnected: Bool) async throws -> PhotoManifest.Row {
        guard photosConnected else { return PhotoManifest.ready([]) }
        let owner = request.owner
        return try await LibraryPhotoUploader.readyManifest(owner: owner) { snapshotID, page, photos in
            try await self.checkOwner(owner)
            let result = try await PostgREST.callFunction("stage_personality_photo_page", arguments: [
                "p_import_id": request.importID.uuidString.lowercased(),
                "p_snapshot_id": snapshotID.uuidString.lowercased(),
                "p_page": page, "p_photos": photos
            ], expectedOwner: owner)
            guard result.first?["value"] as? Bool == true else { throw URLError(.badServerResponse) }
        }
    }

    #if WRITTEN_CAMPUS_PROFILE
    func campusManifest(_ scope: CampusProfile.Scope) async throws -> PhotoManifest.Row {
        try await checkOwner(scope.request.owner)
        let manifest = try await photoManifest(scope.request, photosConnected: scope.sources.contains("photos"))
        try await checkOwner(scope.request.owner)
        return manifest
    }
    #else
    /// The server binds the first accepted photo subset to this investigation.
    /// On renewal, null asks the server to reuse it. An empty list on the
    /// first request means the run should proceed with zero photos.
    func requestAnalysis(_ request: PersonalityImportWindow.Request, photosConnected: Bool) async -> Bool {
        let owner = request.owner
        guard await SupabaseAuth.shared.currentUserID() == owner, !Task.isCancelled,
              !erasing.contains(owner), AccountScope.current == owner else { return false }
        var arguments: [String: Any] = ["p_import_id": request.importID.uuidString.lowercased(),
                                        "p_photo_manifest": NSNull()]
        if acceptedRequest != request {
            guard let manifest = try? await photoManifest(request, photosConnected: photosConnected) else { return false }
            arguments["p_photo_manifest"] = manifest
        }
        guard !Task.isCancelled, AccountScope.current == owner else { return false }
        let reply = try? await PostgREST.callFunction("request_personality_analysis", arguments: arguments)
        guard !Task.isCancelled, !erasing.contains(owner), AccountScope.current == owner else { return false }
        guard reply?.first?["value"] as? Bool == true else {
            if acceptedRequest == request { acceptedRequest = nil }
            return false
        }
        acceptedRequest = request
        return true
    }
    #endif

    private func checkOwner(_ owner: String) async throws {
        guard await SupabaseAuth.shared.currentUserID() == owner,
              !erasing.contains(owner), AccountScope.current == owner else { throw CancellationError() }
        try Task.checkCancellation()
    }

    func storyStatus(owner: String, report: PersonalityAnalysis) async throws -> (PersonalityAnalysis, StoryCheckpoint)? {
        try await checkOwner(owner)
        let rows = try await PostgREST.callFunction("personality_story_status", arguments: [
            "p_import_id": report.importID.uuidString.lowercased()
        ], expectedOwner: owner)
        try await checkOwner(owner)
        guard rows.count == 1, let row = rows.first,
              let key = row["import_id"] as? String, UUID(uuidString: key) == report.importID,
              row["provider"] as? String == report.provider.rawValue,
              let revision = row["revision"] as? String, !revision.isEmpty,
              let number = row["phase"] as? Int, let phase = StoryPhase(rawValue: number),
              let completed = row["completed"] as? Bool else { return nil }
        return (PersonalityAnalysis(importID: report.importID, completed: completed, provider: report.provider),
                StoryCheckpoint(owner: owner, importID: report.importID, revision: revision, phase: phase))
    }

    func questions(owner: String, importID: UUID) async throws -> [PersonalityQuestion] {
        try await checkOwner(owner)
        let rows = try await PostgREST.callFunction("personality_questions", arguments: [
            "p_import_id": importID.uuidString.lowercased()
        ])
        try await checkOwner(owner)
        return try PersonalityQuestion.decode(rows)
    }

    /// False is an explicit refusal for a stale token. A transport failure
    /// says nothing about whether the server recorded the answer.
    func answer(_ id: String, value: PersonalityAnswer, owner: String, importID: UUID) async throws -> Bool {
        try await checkOwner(owner)
        var arguments: [String: Any] = [
            "p_import_id": importID.uuidString.lowercased(),
            "p_question_id": id
        ]
        let function: String
        if value == .favourite {
            function = "favourite_personality_question"
        } else if let confirmation = value.confirmation {
            function = "answer_personality_question"
            arguments["p_answer"] = confirmation
        } else {
            function = "neutral_personality_question"
        }
        let result = try await PostgREST.callFunction(function, arguments: arguments, expectedOwner: owner)
        try await checkOwner(owner)
        guard let accepted = result.first?["value"] as? Bool else { throw URLError(.badServerResponse) }
        if accepted { GardenDraw(owner: owner, importID: importID).refreshAfterFeedback() }
        return accepted
    }

    func claimReview(owner: String, importID: UUID) async throws -> ClaimReviewPage {
        try await checkOwner(owner)
        // The flower can finish before a slow connection acknowledges the
        // last swipe. Reuse the same idempotent, account-scoped outbox.
        let pending = PendingPersonalityAnswers(owner: owner, importID: importID)
        try await pending.flush { id, value in
            try await self.answer(id, value: value, owner: owner, importID: importID)
        } refused: { _ in
            // Only the current server queue can supply a replacement token.
        }
        try await checkOwner(owner)
        guard !SyncService.hasPendingDisconnect(owner: owner) else { throw CancellationError() }
        let rows = try await PostgREST.callFunction("personality_claim_review", arguments: [
            "p_import_id": importID.uuidString.lowercased()
        ], expectedOwner: owner)
        try await checkOwner(owner)
        guard !SyncService.hasPendingDisconnect(owner: owner) else { throw CancellationError() }
        return try ClaimReviewPage.decode(rows)
    }

    func petSticker(owner: String, importID: UUID, action: GardenPetSticker.Action,
                    scope: String?) async throws -> GardenPetSticker? {
        try await checkOwner(owner)
        guard !SyncService.hasPendingDisconnect(owner: owner) else { throw CancellationError() }
        var arguments: [String: Any] = ["p_import_id": importID.uuidString.lowercased(), "p_action": action.rawValue]
        if let scope { arguments["p_scope"] = scope }
        let rows = try await PostgREST.callFunction("pet_sticker", arguments: arguments, expectedOwner: owner)
        try await checkOwner(owner)
        guard !SyncService.hasPendingDisconnect(owner: owner) else { throw CancellationError() }
        return try GardenPetSticker.decode(rows, action: action, scope: scope)
    }

    /// Poll only the current print while a sticker page is visible. No city goes on the wire.
    func originArt(owner: String, importID: UUID) async throws -> (city: String, country: String, png: String?)? {
        try await checkOwner(owner)
        guard !SyncService.hasPendingDisconnect(owner: owner) else { throw CancellationError() }
        let rows = try await PostgREST.callFunction("personality_origin_art", arguments: [
            "p_import_id": importID.uuidString.lowercased()
        ], expectedOwner: owner)
        try await checkOwner(owner)
        guard !SyncService.hasPendingDisconnect(owner: owner) else { throw CancellationError() }
        guard !rows.isEmpty else { return nil }
        guard rows.count == 1, let body = rows.first?["payload"] as? [String: Any],
              let city = body["originCity"] as? String, GardenOriginStamp(rawValue: city) != nil,
              let country = body["originCountry"] as? String, GardenOriginArtwork.validCountry(country),
              body["originArt"] is NSNull || body["originArt"] is String
        else { throw URLError(.badServerResponse) }
        return (city, country, body["originArt"] as? String)
    }

    func claimEvidence(owner: String, importID: UUID, claim: ReviewClaim) async throws -> [ClaimEvidence] {
        try await checkOwner(owner)
        let rows = try await PostgREST.callFunction("personality_claim_evidence", arguments: [
            "p_import_id": importID.uuidString.lowercased(), "p_id": claim.id, "p_receipt": claim.receipt
        ])
        try await checkOwner(owner)
        return try ClaimEvidence.decode(rows, for: claim)
    }

    func editClaim(owner: String, importID: UUID, claim: ReviewClaim, operation: String,
                   value: String = "", editID: UUID) async throws {
        let change = ClaimReviewEdit(id: claim.id, receipt: claim.receipt, operation: operation,
                                     value: value, editID: editID)
        try await save(change, owner: owner, importID: importID)
    }

    func addClaim(owner: String, importID: UUID, kind: String, label: String, editID: UUID) async throws {
        let change = try ClaimReviewEdit.add(kind: kind, label: label, editID: editID)
        try await save(change, owner: owner, importID: importID)
    }

    private func save(_ change: ClaimReviewEdit, owner: String, importID: UUID) async throws {
        try await checkOwner(owner)
        let result = try await PostgREST.callFunction("edit_personality_claim",
                                                      arguments: change.arguments(importID: importID))
        try await checkOwner(owner)
        guard let accepted = result.first?["value"] as? Bool else { throw ClaimReviewError.invalidResponse }
        guard accepted else { throw ClaimReviewError.changed }
        GardenDraw(owner: owner, importID: importID).refreshAfterFeedback()
    }

    private static func upload(owner: String) async -> Bool {
        guard let build = Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String,
              let root = try? await ImportStorage.root(owner: owner),
              let token = await SupabaseAuth.shared.validAccessToken(),
              await SupabaseAuth.shared.currentUserID() == owner,
              AccountScope.current == owner, !Task.isCancelled else { return false }

        let path = "storage/v1/object/library-photos/\(root)/internal-import.json"
        var request = URLRequest(url: AppConfig.supabaseURL.appendingPathComponent(path),
                                 cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 20)
        request.httpMethod = "POST"
        request.setValue(AppConfig.supabaseAnonKey, forHTTPHeaderField: "apikey")
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("true", forHTTPHeaderField: "x-upsert")
        request.setValue("no-store", forHTTPHeaderField: "Cache-Control")
        do {
            let data = try JSONSerialization.data(withJSONObject: [
                "schema": "written-internal-import-v1", "build": build,
                "owner_id": owner, "purpose": "private_profile_evaluation"
            ], options: [.sortedKeys])
            // Replacing identical bytes changes the storage version and
            // interrupts in-flight review. Check the owner's marker first.
            var existing = request
            existing.httpMethod = "GET"
            existing.timeoutInterval = 5
            existing.setValue(nil, forHTTPHeaderField: "x-upsert")
            if let (body, result) = try? await URLSession.shared.data(for: existing),
               (result as? HTTPURLResponse)?.statusCode == 200, body == data {
                #if DEBUG && WRITTEN_PHOTO_TIMING
                PhotoTiming.mark("markerReused")
                #endif
                return AccountScope.current == owner && !Task.isCancelled
            }
            guard AccountScope.current == owner, !Task.isCancelled else { return false }
            let (_, response) = try await URLSession.shared.upload(for: request, from: data)
            guard let status = (response as? HTTPURLResponse)?.statusCode else { return false }
            return (200..<300).contains(status) && AccountScope.current == owner && !Task.isCancelled
        } catch {
            return false
        }
    }
}
#endif
