#if !WRITTEN_STAGING || !WRITTEN_INTERNAL_RECALL || !DEBUG
#error("Only include this client in Written Staging.")
#endif
import Foundation
import CryptoKit

enum StageError: Error, LocalizedError {
    case login, closed, denied, hometownDisabled, mismatch, fixture, changed, response, status(Int)
    var errorDescription: String? {
        switch self {
        case .login: return "Sign-in failed. Use the latest invitation and check the temporary email and password. The password is case-sensitive."
        case .closed: return "This run is closed or the sign-in expired. Sign in again with an active test account."
        case .denied: return "This test account can’t perform that action."
        case .hometownDisabled: return "Hometown changes are off for this test."
        case .mismatch: return "The server did not confirm this test account and import."
        case .fixture: return "The sample files don’t match this build. The import was stopped."
        case .changed: return "The profile changed during this run. Sign in again to check it."
        case .response: return "Written couldn’t verify the staging response. Refresh before trying again."
        case .status(let status): return "The staging server returned HTTP \(status). Check the connection and retry."
        }
    }
}

private final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

/// This client has no selectable project or shared session, even on a phone with the pilot installed.
struct StagingClient {
    static let host = "https://cijwovvfnudkphjhlvxs.supabase.co"
    // Public app identifier for written-replay. Only a verified admission permits an import.
    private static let key = "sb_publishable_rNi_gfUzR35QNY9qHDB2Tg_HOvhRIB9"
    typealias Send = (URLRequest) async throws -> (Int, Data)
    private let send: Send
    private let sample: () throws -> Data

    init(send: @escaping Send = StagingClient.network, sample: @escaping () throws -> Data = {
        guard let url = Bundle.main.url(forResource: "checkerboard", withExtension: "jpg")
        else { throw StageError.fixture }
        return try Data(contentsOf: url)
    }) {
        self.send = send
        self.sample = sample
    }

    private static let session: URLSession = {
        let config = URLSessionConfiguration.ephemeral
        config.urlCache = nil
        config.httpCookieStorage = nil
        config.urlCredentialStorage = nil
        config.timeoutIntervalForRequest = 20
        config.timeoutIntervalForResource = 45
        return URLSession(configuration: config, delegate: NoRedirect(), delegateQueue: nil)
    }()

    static func network(_ request: URLRequest) async throws -> (Int, Data) {
        let (bytes, response) = try await session.bytes(for: request)
        guard response.url == request.url, let http = response as? HTTPURLResponse,
              response.expectedContentLength <= 2_097_152 else { throw StageError.response }
        var data = Data()
        for try await byte in bytes {
            guard data.count < 2_097_152 else { throw StageError.response }
            data.append(byte)
        }
        return (http.statusCode, data)
    }

    private func call(_ path: String, method: String = "POST", token: String? = nil,
                      body: Data? = nil, mime: String = "application/json",
                      allowConflict: Bool = false, checkMissing: Bool = false) async throws -> Data {
        try Task.checkCancellation()
        guard let url = URL(string: Self.host + path), path.hasPrefix("/") else { throw StageError.response }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData)
        request.httpMethod = method
        request.setValue(Self.key, forHTTPHeaderField: "apikey")
        request.setValue("no-store", forHTTPHeaderField: "Cache-Control")
        if let token { request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization") }
        if let body {
            request.setValue(mime, forHTTPHeaderField: "Content-Type")
            request.httpBody = body
        }
        let (status, data) = try await send(request)
        if (200..<300).contains(status) { return data }
        if checkMissing && (status == 404 || (status == 400 &&
            (try? Self.object(data)["statusCode"] as? String) == "404")) { throw StageError.status(404) }
        if allowConflict && (status == 409 || (status == 400 &&
            (try? Self.object(data)["statusCode"] as? String) == "409")) { return Data() }
        if status == 403 {
            if path.hasSuffix("_save_memory_hometown") { throw StageError.hometownDisabled }
            throw StageError.denied
        }
        if status == 401 || status == 404 { throw StageError.closed }
        throw StageError.status(status)
    }

    private static func object(_ data: Data) throws -> [String: Any] {
        guard let result = try JSONSerialization.jsonObject(with: data) as? [String: Any]
        else { throw StageError.response }
        return result
    }

    /// Availability of Auth alone never means a worker or an import is available.
    func checkConnection() async throws {
        let data = try await call("/auth/v1/settings", method: "GET")
        guard try Self.object(data)["external"] is [String: Any] else { throw StageError.response }
    }

    struct Run {
        let id = UUID()
        fileprivate let token: String
        fileprivate let tag: String
        fileprivate let owner: String
        fileprivate let batch: String
        let deadline: Date
        let requested: Bool
        let artLive: Bool
        let hometownEnabled: Bool
    }

    static func validLogin(tag: String, email: String) -> Bool {
        tag.utf8.count == 8 && tag.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) })
            && email.range(of: #"\Ajoint-[a-z0-9._+-]{1,58}@example\.com\z"#, options: .regularExpression) != nil
    }

    /// Accept one local invitation only through the system paste control.
    /// Never inspect the clipboard at launch or submit automatically.
    static func invitation(_ value: String) throws -> (tag: String, email: String, password: String) {
        let lines = value.split(whereSeparator: \.isNewline).map { $0.trimmingCharacters(in: .whitespaces) }
        guard lines.count == 3, validLogin(tag: lines[0], email: lines[1]),
              lines[1] == "joint-phone-\(lines[0])@example.com",
              (16...128).contains(lines[2].utf8.count),
              lines[2].utf8.allSatisfy({ (33...126).contains($0) }) else { throw StageError.login }
        return (lines[0], lines[1], lines[2])
    }

    private struct Identity: Decodable {
        let id: UUID
        let email: String
        let app_metadata: Metadata
        struct Metadata: Decodable { let written_test: String? }
    }
    private struct Login: Decodable {
        let access_token: String
        let user: User
        struct User: Decodable { let id: UUID }
    }
    private struct Admission: Decodable {
        let owner: UUID
        let import_id: UUID
        let deadline: String
        let requested: Bool
        let art_live: Bool
        let hometown_enabled: Bool
    }

    func login(tag: String, email: String, password: String) async throws -> Run {
        guard Self.validLogin(tag: tag, email: email), !password.isEmpty else { throw StageError.login }
        let data: Data
        do {
            data = try await call("/auth/v1/token?grant_type=password",
                                  body: JSONSerialization.data(withJSONObject: ["email": email, "password": password]))
        } catch StageError.status(400) { throw StageError.login }
        let auth = try JSONDecoder().decode(Login.self, from: data)
        let token = auth.access_token
        guard !token.isEmpty, token.utf8.allSatisfy({ (33...126).contains($0) }) else { throw StageError.login }
        do {
            let identity = try await call("/auth/v1/user", method: "GET", token: token)
            let user = try JSONDecoder().decode(Identity.self, from: identity)
            guard user.id == auth.user.id, user.email.lowercased() == email,
                  user.app_metadata.written_test == "profile-v1" else { throw StageError.mismatch }
            let admitted = try await call("/rest/v1/rpc/written_phone_\(tag)_admission",
                                          token: token, body: Data("{}".utf8))
            guard let details = try JSONDecoder().decode(Admission?.self, from: admitted),
                  details.owner == user.id, details.import_id != user.id else { throw StageError.mismatch }
            let iso = ISO8601DateFormatter()
            iso.formatOptions.insert(.withFractionalSeconds)
            guard let end = iso.date(from: details.deadline) ?? ISO8601DateFormatter().date(from: details.deadline),
                  end > Date() else { throw StageError.closed }
            return Run(token: token, tag: tag, owner: user.id.uuidString.lowercased(),
                       batch: details.import_id.uuidString.lowercased(), deadline: end,
                       requested: details.requested, artLive: details.art_live,
                       hometownEnabled: details.hometown_enabled)
        } catch {
            try? await logout(token)
            throw error
        }
    }

    private func logout(_ token: String) async throws {
        _ = try await call("/auth/v1/logout?scope=local", token: token)
    }

    func logout(_ run: Run) async throws { try await logout(run.token) }

    /// The two disposable objects are the only permissible cleanup targets.
    /// A denied request does not count as proof that an object was removed.
    func cleanup(_ run: Run) async throws {
        guard run.deadline > Date() else { throw StageError.closed }
        let bucket = "/storage/v1/object/library-photos"
        let paths = ["internal-import.json", String(repeating: "0", count: 32) + ".jpg"]
            .map { run.owner + "/" + $0 }
        _ = try await call(bucket, method: "DELETE", token: run.token,
                           body: JSONSerialization.data(withJSONObject: ["prefixes": paths]))
        for path in paths {
            do {
                _ = try await call("/storage/v1/object/authenticated/library-photos/" + path,
                                   method: "GET", token: run.token, checkMissing: true)
                throw StageError.response
            } catch StageError.status(404) { continue }
        }
    }

    private func rpc(_ run: Run, _ name: String, _ args: [String: Any]) async throws -> Data {
        guard run.deadline > Date() else { throw StageError.closed }
        return try await call("/rest/v1/rpc/written_phone_\(run.tag)_\(name)", token: run.token,
                              body: JSONSerialization.data(withJSONObject: args))
    }

    /// Match the signed-in Fargate client byte for byte, including its synthetic build marker.
    /// A retry may encounter an existing object. Never overwrite it or trust it without readback.
    func submit(_ run: Run) async throws {
        let jpeg = try sample()
        guard SHA256.hash(data: jpeg).map({ String(format: "%02x", $0) }).joined()
                == "7bb77ad144656e3029a2b4123cf99c19d06562c6112b25cd8b02076a766a6b58"
        else { throw StageError.fixture }
        let marker = try JSONSerialization.data(withJSONObject: [
            "build": "77", "owner_id": run.owner, "purpose": "private_profile_evaluation",
            "schema": "written-internal-import-v1"
        ], options: .sortedKeys)
        let zero = String(repeating: "0", count: 32)
        for (name, bytes, mime) in [("internal-import.json", marker, "application/json"),
                                    (zero + ".jpg", jpeg, "image/jpeg")] {
            guard run.deadline > Date() else { throw StageError.closed }
            let path = "/library-photos/\(run.owner)/\(name)"
            _ = try await call("/storage/v1/object" + path, token: run.token, body: bytes, mime: mime,
                               allowConflict: true)
            let read = try await call("/storage/v1/object/authenticated" + path, method: "GET", token: run.token)
            guard read == bytes else { throw StageError.fixture }
        }
        let accepted = try await rpc(run, "profile_request", ["p_import": run.batch])
        guard try JSONDecoder().decode(Bool.self, from: accepted) else { throw StageError.mismatch }
    }

    struct Progress: Decodable {
        let revision: String
        let phase: Int
        let completed: Bool
        fileprivate let import_id: UUID
        fileprivate let provider: String
    }

    func progress(_ run: Run, after prior: Progress? = nil) async throws -> Progress {
        let raw = try await rpc(run, "personality_story_status", ["p_import_id": run.batch])
        let rows = try JSONDecoder().decode([Progress].self, from: raw)
        guard rows.count == 1, let status = rows.first,
              status.import_id.uuidString.lowercased() == run.batch, status.provider == "chatgpt",
              !status.revision.isEmpty, (1...4).contains(status.phase) else { throw StageError.mismatch }
        if let prior {
            guard prior.revision == status.revision, prior.phase <= status.phase,
                  !prior.completed || status.completed else { throw StageError.changed }
        }
        return status
    }

    func evidence(_ run: Run, claim: ReviewClaim) async throws -> [ClaimEvidence] {
        guard claim.label == "playing chess", !claim.isQuestion, !claim.added else { throw StageError.mismatch }
        let data = try await rpc(run, "personality_claim_evidence", [
            "p_import_id": run.batch, "p_id": claim.id, "p_receipt": claim.receipt
        ])
        guard let rows = try JSONSerialization.jsonObject(with: data) as? [[String: Any]]
        else { throw StageError.response }
        return try ClaimEvidence.decode(rows, for: claim)
    }

    func save(_ run: Run, edit: ClaimReviewEdit, matching snapshot: Snapshot) async throws {
        guard let batch = UUID(uuidString: run.batch), edit.value.isEmpty,
              ["yes", "no", "neutral", "hide", "restore", "reset"].contains(edit.operation),
              snapshot.receipt == edit.receipt,
              snapshot.page.items.contains(where: { $0.id == edit.id && $0.receipt == edit.receipt })
        else { throw ClaimReviewError.changed }
        let raw = try await rpc(run, "edit_personality_claim", edit.arguments(importID: batch))
        guard try JSONDecoder().decode(Bool.self, from: raw) else { throw ClaimReviewError.changed }
    }

    struct Snapshot {
        let page: ClaimReviewPage
        let receipt: String
        let pet: GardenPetSticker?
        let origin: GardenOriginArtwork?
        var pending: Bool { pet?.state == .pending || origin?.awaitingPrint == true }
        var petFailed: Bool { pet?.state == .failed }

        func notebook(stickersVisible: Bool) -> GardenReading {
            var reading = GardenReading.resolve(page)
            reading.originArtwork = origin
            if stickersVisible { reading.petWatercolor = pet?.png }
            return reading
        }
    }

    func read(_ run: Run, matching prior: String? = nil) async throws -> Snapshot? {
        let raw = try await rpc(run, "profile_review", ["p_import": run.batch])
        var item = try Self.object(raw)
        if item["ready"] as? Bool == false, item["unavailable"] == nil,
           (item["items"] as? [Any])?.isEmpty == true { item["unavailable"] = false }
        let page = try ClaimReviewPage.decode([["payload": item]])
        guard !page.unavailable else { throw StageError.closed }
        guard page.ready else {
            guard prior == nil, page.items.isEmpty else { throw StageError.changed }
            return nil
        }
        guard page.items.count == 1, let claim = page.items.first,
              claim.label == "playing chess", !claim.isQuestion, !claim.added,
              claim.correction == nil else { throw StageError.changed }
        let receipt = claim.receipt
        guard prior == nil || prior == receipt else { throw StageError.changed }
        var origin: GardenOriginArtwork?
        if let name = page.originCity {
            guard name == "St. Louis", page.originCountry == "US", page.originSource == .user,
                  let stamp = GardenOriginStamp(rawValue: name),
                  let art = GardenOriginArtwork(stamp: stamp, page: page),
                  page.originArt == nil || art.image != nil else { throw StageError.response }
            origin = art
        }
        let home = try await rpc(run, "memory_hometown", [:])
        guard let rows = try JSONSerialization.jsonObject(with: home) as? [[String: Any]], rows.count == 1,
              let details = rows[0]["payload"] as? [String: Any],
              details["countries"] as? [String] == ["US"],
              details["source"] as? String == (page.originSource ?? .empty).rawValue,
              details["city"] as? String == page.originCity,
              details["country"] as? String == page.originCountry else { throw StageError.changed }
        let pet = try await petAction(run, .status)
        return Snapshot(page: page, receipt: receipt, pet: pet, origin: origin)
    }

    func hometown(_ run: Run, save: Bool) async throws {
        guard run.hometownEnabled else { throw StageError.hometownDisabled }
        let args: [String: Any] = save ? ["p_city": "St. Louis", "p_country": "US"]
                                       : ["p_city": NSNull(), "p_country": NSNull()]
        let data = try await rpc(run, "save_memory_hometown", args)
        guard let rows = try JSONSerialization.jsonObject(with: data) as? [[String: Any]], rows.count == 1,
              let result = rows[0]["payload"] as? [String: Any],
              result["source"] as? String == (save ? "user" : "cleared"),
              save ? (result["city"] as? String == "St. Louis" && result["country"] as? String == "US")
                   : (result["city"] is NSNull && result["country"] is NSNull)
        else { throw StageError.response }
    }

    @discardableResult
    func petAction(_ run: Run, _ action: GardenPetSticker.Action, scope: String? = nil) async throws -> GardenPetSticker? {
        let args: [String: Any] = ["p_import_id": run.batch, "p_action": action.rawValue,
                                   "p_scope": scope as Any? ?? NSNull()]
        let data = try await rpc(run, "pet_sticker", args)
        guard let rows = try JSONSerialization.jsonObject(with: data) as? [[String: Any]] else { throw StageError.response }
        return try GardenPetSticker.decode(rows, action: action, scope: scope)
    }
}
