// Run with tools/test_staging_phone.sh. The client has its real bundle resources
// and sends every request through one local JSON-lines connection to PGlite.
import CryptoKit
import Foundation

private final class Fixture {
    let process = Process(), input = Pipe(), output = Pipe()
    enum Fault { case wrongOwner, expired, unmarked, missingMode, corruptRead, deniedRead, deniedCity, wrongImport, wrongCity, failedPet, petOnly }
    var fault: Fault?
    var liveDisclosure = false
    var conflicts = 0, missing = 0, logouts = 0, calls = 0

    init() throws {
        process.executableURL = URL(fileURLWithPath: "/usr/bin/env")
        process.arguments = [CommandLine.arguments[1], "-B", "tools/staging_phone_fixture.py"]
        process.standardInput = input
        process.standardOutput = output
        try process.run()
    }

    func close() {
        input.fileHandleForWriting.closeFile()
        process.waitUntilExit()
        precondition(process.terminationStatus == 0)
    }

    func send(_ request: URLRequest) throws -> (Int, Data) {
        let url = request.url!
        precondition(url.scheme == "https" && url.host == "cijwovvfnudkphjhlvxs.supabase.co")
        precondition(url.port == nil && url.user == nil && url.password == nil && url.fragment == nil)
        let key = request.value(forHTTPHeaderField: "apikey")!
        let fingerprint = SHA256.hash(data: Data(key.utf8)).map { String(format: "%02x", $0) }.joined()
        precondition(fingerprint == "331d332b1d9a175d5efab9303e80ba360c375783587b65d016f1f4bbf8adf689")
        precondition(request.value(forHTTPHeaderField: "Cache-Control") == "no-store")
        precondition(request.value(forHTTPHeaderField: "Cookie") == nil)
        let auth = request.value(forHTTPHeaderField: "Authorization")
        let open = ["/auth/v1/settings", "/auth/v1/token"].contains(url.path)
        precondition(open ? auth == nil : auth == "Bearer phone.test.token")
        let path = url.path + (url.query.map { "?" + $0 } ?? "")
        if fault == .deniedCity && path.hasSuffix("_save_memory_hometown") { return (403, Data()) }
        let method = request.httpMethod!
        if path.hasPrefix("/storage/"), method == "POST" {
            precondition(request.value(forHTTPHeaderField: "x-upsert") == nil)
            let mime = path.hasSuffix(".jpg") ? "image/jpeg" : "application/json"
            precondition(request.value(forHTTPHeaderField: "Content-Type") == mime)
        }
        calls += 1
        let message = ["method": method, "path": path, "authorization": auth ?? "",
                       "body": request.httpBody?.base64EncodedString() ?? ""]
        try input.fileHandleForWriting.write(contentsOf: JSONEncoder().encode(message) + [10])
        var line = Data()
        while line.last != 10 {
            let chunk = output.fileHandleForReading.availableData
            guard !chunk.isEmpty else { throw StageError.response }
            line.append(chunk)
        }
        struct Reply: Decodable { let status: Int; let body: Data }
        let reply = try JSONDecoder().decode(Reply.self, from: line)
        if path.hasPrefix("/auth/v1/logout") { logouts += 1 }
        if reply.status == 409 { conflicts += 1 }
        if method == "GET", path.hasPrefix("/storage/") {
            if fault == .deniedRead { return (403, Data()) }
            if fault == .corruptRead { return (200, Data("wrong file".utf8)) }
            if reply.status == 404 { missing += 1 }
        }
        if path == "/auth/v1/user" || path.hasSuffix("_admission") {
            var body = try JSONSerialization.jsonObject(with: reply.body) as! [String: Any]
            if fault == .missingMode && path.hasSuffix("_admission") { body.removeValue(forKey: "art_live") }
            if fault == .petOnly && path.hasSuffix("_admission") { body["hometown_enabled"] = false }
            if liveDisclosure && path.hasSuffix("_admission") { body["art_live"] = true }
            if fault == .unmarked { body["app_metadata"] = [:] as [String:String] }
            if fault == .wrongOwner { body["owner"] = UUID().uuidString }
            if fault == .expired { body["deadline"] = "2001-01-01T00:00:00Z" }
            return (reply.status, try JSONSerialization.data(withJSONObject: body))
        }
        if fault == .wrongImport && path.hasSuffix("_personality_story_status") {
            var rows = try JSONSerialization.jsonObject(with: reply.body) as! [[String: Any]]
            rows[0]["import_id"] = UUID().uuidString
            return (reply.status, try JSONSerialization.data(withJSONObject: rows))
        }
        if fault == .failedPet && path.hasSuffix("_pet_sticker") {
            var rows = try JSONSerialization.jsonObject(with: reply.body) as! [[String: Any]]
            var payload = rows[0]["payload"] as! [String: Any]
            payload["state"] = "failed"
            payload["basis"] = NSNull()
            payload["png"] = NSNull()
            rows[0]["payload"] = payload
            return (reply.status, try JSONSerialization.data(withJSONObject: rows))
        }
        if fault == .wrongCity && path.hasSuffix("_memory_hometown") {
            return (reply.status, Data(#"[{"payload":{"source":"user","city":"Other","country":"US","countries":["US"]}}]"#.utf8))
        }
        return (reply.status, reply.body)
    }
}

@main enum StagingChecks {
    static func main() async throws {
        let fixture = try Fixture()
        defer { fixture.close() }
        let client = StagingClient(send: fixture.send)
        let tag = "ffee0099", email = "joint-ios@example.com"
        let sample = "ffee0099\r\njoint-phone-ffee0099@example.com\r\nMixedCase-DEMO_123\n"
        let parsed = try StagingClient.invitation(sample)
        precondition(parsed.tag == tag && parsed.password == "MixedCase-DEMO_123")
        for invalid in [sample + "extra", sample.replacingOccurrences(of: "phone-ffee", with: "phone-ffef"), ""] {
            do { _ = try StagingClient.invitation(invalid); fatalError("Accepted malformed invitation") }
            catch StageError.login {}
        }
        do {
            _ = try await StagingClient(send: { _ in (400, Data()) }).login(tag: tag, email: email, password: "invalid")
            fatalError("Accepted invalid login")
        } catch StageError.login {}
        func login() async throws -> StagingClient.Run {
            try await client.login(tag: tag, email: email, password: "dummy")
        }
        for (code, address) in [("../other", email), ("FFEE0099", email), (tag, "other@example.com"),
                                (tag, "joint-ios@example.com.evil"), (tag, email + "\n")] {
            do {
                _ = try await client.login(tag: code, email: address, password: "dummy")
                fatalError("Accepted an invalid test login")
            } catch StageError.login {}
        }
        precondition(fixture.calls == 0)
        try await client.checkConnection()
        for problem in [Fixture.Fault.unmarked, .wrongOwner, .expired] {
            fixture.fault = problem
            do { _ = try await login(); fatalError("Accepted a mismatched or expired grant") }
            catch StageError.mismatch where problem != .expired {}
            catch StageError.closed where problem == .expired {}
        }
        fixture.fault = .missingMode
        do { _ = try await login(); fatalError("Accepted a missing artwork disclosure") }
        catch DecodingError.keyNotFound(let key, _) where key.stringValue == "art_live" {}
        precondition(fixture.logouts == 4)
        fixture.fault = .petOnly
        let petOnly = try await login()
        precondition(!petOnly.hometownEnabled)
        let calls = fixture.calls
        do { try await client.hometown(petOnly, save: true); fatalError("Accepted a disabled city") }
        catch StageError.hometownDisabled {}
        precondition(fixture.calls == calls)
        try await client.logout(petOnly)
        fixture.fault = nil
        let initial = try await login()
        let empty = try await client.read(initial)
        precondition(!initial.requested && !initial.artLive && empty == nil)
        let badFile = StagingClient(send: { _ in fatalError("Uploaded an unpinned fixture") }, sample: { Data() })
        do { try await badFile.submit(initial); fatalError("Accepted a different JPEG") }
        catch StageError.fixture {}
        try await client.submit(initial)
        let queuedProgress = try await client.progress(initial)
        precondition(queuedProgress.phase == 1 && !queuedProgress.completed)
        fixture.fault = .corruptRead
        do { try await client.submit(initial); fatalError("Accepted a conflicting object") }
        catch StageError.fixture {}
        fixture.fault = nil
        try await client.submit(initial)
        precondition(fixture.conflicts == 3)
        try await client.logout(initial)
        // Only exercise the server disclosure flag. All image transport stays offline.
        fixture.liveDisclosure = true
        let run = try await login()
        precondition(run.artLive && run.hometownEnabled)
        guard run.requested, let first = try await client.read(run), let pet = first.pet else {
            fatalError("Missing report after reentry")
        }
        let memories = first.page.memoryLists(matching: "")
        precondition(memories.flatMap(\.rows).map(\.label) == ["playing chess"])
        let published = try await client.progress(run, after: queuedProgress)
        precondition(published.phase == 4 && published.completed)
        fixture.fault = .wrongImport
        do { _ = try await client.progress(run); fatalError("Accepted the wrong import") }
        catch StageError.mismatch {}
        fixture.fault = .wrongCity
        do { _ = try await client.read(run); fatalError("Accepted inconsistent hometown") }
        catch StageError.changed {}
        fixture.fault = nil
        let evidence = try await client.evidence(run, claim: first.page.items[0])
        precondition(evidence.count == 4)
        var current = first
        for operation in ["add", "correct", "yes", "hide", "restore", "reset"] {
            let claim = current.page.items[0]
            let change = ClaimReviewEdit(id: claim.id, receipt: claim.receipt, operation: operation,
                                         value: "", editID: UUID())
            if ["add", "correct"].contains(operation) {
                let count = fixture.calls
                do { try await client.save(run, edit: change, matching: current); fatalError("Unsupported edit") }
                catch ClaimReviewError.changed {}
                precondition(fixture.calls == count)
                continue
            }
            try await client.save(run, edit: change, matching: current)
            try await client.save(run, edit: change, matching: current)
            current = try await client.read(run)!
            precondition(current.page.items[0].id == claim.id)
            precondition(current.receipt != claim.receipt)
            do { _ = try await client.read(run, matching: claim.receipt); fatalError("Accepted the prior version") }
            catch StageError.changed {}
            precondition(current.page.items[0].hidden == (operation == "hide"))
            if operation == "yes" { precondition(current.page.items[0].answer == "yes") }
        }
        precondition(current.page.items[0].answer == nil)
        precondition(first.origin == nil && pet.state == .available && pet.png == nil)
        do { _ = try await client.read(run, matching: "changed"); fatalError("Accepted stale receipt") }
        catch StageError.changed {}
        fixture.fault = .deniedCity
        do { try await client.hometown(run, save: true); fatalError("Accepted a blocked city change") }
        catch StageError.hometownDisabled {}
        fixture.fault = nil
        let unchanged = try await client.read(run, matching: current.receipt)
        precondition(unchanged?.origin == nil && unchanged?.pet == pet)
        fixture.fault = .failedPet
        let noCity = try await client.read(run, matching: current.receipt)!
        let fallback = noCity.notebook(stickersVisible: true)
        precondition(noCity.petFailed && fallback.identity == .nomad)
        precondition(fallback.originStamp == nil && fallback.petWatercolor == nil)
        fixture.fault = nil
        try await client.hometown(run, save: true)
        let queued = try await client.petAction(run, .request, scope: pet.scope)
        precondition(queued?.state == .pending)
        let ready = try await client.read(run, matching: current.receipt)!
        precondition(ready.origin?.image?.width == 384 && ready.origin?.image?.height == 576)
        precondition(ready.pet?.state == .ready && ready.pet?.basis == .description && ready.pet?.png != nil)
        fixture.fault = .failedPet
        let resumed = try await client.read(run)!
        precondition(resumed.petFailed && !resumed.pending && resumed.pet?.png == nil)
        precondition(resumed.origin?.image != nil && !ready.petFailed)
        let held = resumed.notebook(stickersVisible: true)
        precondition(held.identity == .nomad && held.originStamp?.rawValue == "St. Louis")
        precondition(held.originArtwork?.image != nil && held.petWatercolor == nil)
        let delivered = ready.notebook(stickersVisible: true)
        precondition(delivered.petWatercolor == ready.pet?.png && delivered.originArtwork?.image != nil)
        precondition(ready.notebook(stickersVisible: false).petWatercolor == nil)
        fixture.fault = nil
        let repeatRead = try await client.read(run, matching: current.receipt)!
        precondition(repeatRead.pet == ready.pet && repeatRead.page.originArt == ready.page.originArt)
        try await client.petAction(run, .remove, scope: pet.scope)
        try await client.hometown(run, save: false)
        let cleared = try await client.read(run, matching: current.receipt)!
        precondition(cleared.pet == nil && cleared.origin == nil)
        fixture.fault = .deniedRead
        do { try await client.cleanup(run); fatalError("Counted forbidden read as deletion") }
        catch StageError.denied {}
        fixture.fault = nil
        try await client.cleanup(run)
        precondition(fixture.missing == 2)
        try await client.logout(run)
        do { _ = try await client.read(run); fatalError("Accepted expired session") }
        catch StageError.closed {}
        print("PASS Swift → tagged PostgreSQL → profile worker → progress, evidence, edits, both stickers, retry and cleanup")
    }
}
