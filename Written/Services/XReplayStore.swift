import Foundation

/// Keeps an account-scoped copy until Supabase acknowledges it.
actor XReplayStore {
    static let shared = XReplayStore()
    enum FlushStatus { case saved, pending, discarded }

    private struct UploadResult {
        var drained = false
        var discarded: Set<UUID> = []
    }

    private var active: [String: (id: UUID, task: Task<UploadResult, Never>)] = [:]
    private var erasing: Set<String> = []

    private init() {}

    func checkAvailable(owner: String) async throws {
        guard AppConfig.xReplayEnabled, owner != "local" else { throw XReplaySnapshot.Failure.unavailable }
        do {
            try await request("rpc/assert_x_replay_available", owner: owner, body: Data("{}".utf8))
        } catch XReplaySnapshot.Failure.http {
            throw XReplaySnapshot.Failure.unavailable
        }
    }

    func stage(_ entry: XReplaySnapshot.Entry, owner: String) throws {
        try Task.checkCancellation()
        guard AccountScope.current == owner, !erasing.contains(owner) else {
            throw XReplaySnapshot.Failure.accountChanged
        }
        let directory = try Self.directory(owner: owner)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let suffix = entry.page.map { page in
            String(format: "p-%@-%012lld.json", page.endpoint.rawValue, Int64(page.number))
        } ?? "z-report.json"
        let prefix = Self.prefix(for: entry.capture)
        let file = directory.appendingPathComponent(prefix + suffix)
        try entry.encode().write(to: file, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }

    func pendingReport(owner: String) -> XReplaySnapshot.Entry? {
        guard AccountScope.current == owner, let files = try? Self.files(owner: owner),
              let file = files.last(where: { $0.lastPathComponent.hasSuffix("-z-report.json") }),
              let payload = try? Data(contentsOf: file),
              let entry = try? XReplaySnapshot.Entry.decode(payload) else { return nil }
        return entry
    }

    @discardableResult
    func flush(owner: String, expecting run: UUID?) async -> FlushStatus {
        while let worker = active[owner] {
            let result = await worker.task.value
            if active[owner]?.id == worker.id { active.removeValue(forKey: owner) }
            if let run, result.discarded.contains(run) { return .discarded }
            if !result.drained { return .pending }
        }
        guard AppConfig.xReplayEnabled, AccountScope.current == owner, !erasing.contains(owner) else { return .pending }
        let id = UUID()
        let task = Task { await self.uploadPending(owner: owner) }
        active[owner] = (id, task)
        defer {
            if active[owner]?.id == id { active.removeValue(forKey: owner) }
        }
        let result = await task.value
        if let run, result.discarded.contains(run) { return .discarded }
        return result.drained ? .saved : .pending
    }

    func beginErasure(owner: String) -> Bool {
        guard AccountScope.current == owner, erasing.insert(owner).inserted else { return false }
        active.removeValue(forKey: owner)?.task.cancel()
        return true
    }

    func finishErasure(owner: String) {
        erasing.remove(owner)
    }

    func erase(owner: String) async throws {
        guard beginErasure(owner: owner) else { throw XReplaySnapshot.Failure.accountChanged }
        defer { finishErasure(owner: owner) }
        Self.clear(owner: owner)
        try await request("rpc/delete_x_replay_archive", owner: owner, body: Data("{}".utf8))
    }

    /// Clearing local files is safe before auth switches accounts.
    nonisolated static func clear(owner: String) {
        try? purgeLocal(owner: owner)
    }

    nonisolated static func purgeLocal(owner: String) throws {
        let directory = try directory(owner: owner)
        let legacyFile = directory.deletingLastPathComponent().appendingPathComponent("\(owner).json")
        var failure: Error?
        for file in [directory, legacyFile] {
            do {
                try FileManager.default.removeItem(at: file)
            } catch CocoaError.fileNoSuchFile {
                continue
            } catch {
                failure = failure ?? error
            }
        }
        if let failure { throw failure }
    }

    private func uploadPending(owner: String) async -> UploadResult {
        var result = UploadResult()
        do {
            let files = try Self.files(owner: owner)
            // Each run's report sorts after all its pages. Keep failed uploads queued
            // and finish the report only after every page has been acknowledged.
            for file in files {
                guard !Task.isCancelled, !erasing.contains(owner), AccountScope.current == owner else { return result }
                guard FileManager.default.fileExists(atPath: file.path) else { continue }
                let payload = try Data(contentsOf: file)
                let entry = try XReplaySnapshot.Entry.decode(payload)
                let capture = entry.capture
                let body = Data(#"{"p_entry":"#.utf8) + payload + Data("}".utf8)
                do {
                    try await request("rpc/ingest_x_replay_entry", owner: owner, body: body)
                } catch XReplaySnapshot.Failure.http(409), XReplaySnapshot.Failure.http(410) {
                    try Self.discard(capture, from: files)
                    result.discarded.insert(capture.runID)
                    continue
                }
                try Task.checkCancellation()
                if FileManager.default.fileExists(atPath: file.path) {
                    try FileManager.default.removeItem(at: file)
                }
            }
            result.drained = !Task.isCancelled && !erasing.contains(owner) && AccountScope.current == owner
        } catch {
            return result
        }
        return result
    }

    private nonisolated static func discard(_ capture: XReplaySnapshot, from files: [URL]) throws {
        let prefix = prefix(for: capture)
        for file in files where file.lastPathComponent.hasPrefix(prefix) {
            if FileManager.default.fileExists(atPath: file.path) { try FileManager.default.removeItem(at: file) }
        }
    }

    private nonisolated static func prefix(for capture: XReplaySnapshot) -> String {
        let second = Int64(capture.capturedAt.timeIntervalSince1970)
        return "\(second)-\(capture.runID.uuidString)-"
    }

    private nonisolated static func files(owner: String) throws -> [URL] {
        let directory = try directory(owner: owner)
        guard FileManager.default.fileExists(atPath: directory.path) else { return [] }
        return try FileManager.default.contentsOfDirectory(at: directory, includingPropertiesForKeys: nil,
                                                            options: .skipsHiddenFiles)
            .filter { $0.pathExtension == "json" }
            .sorted { $0.lastPathComponent < $1.lastPathComponent }
    }

    private func request(_ path: String, owner: String, body: Data? = nil) async throws {
        guard AccountScope.current == owner,
              let token = await SupabaseAuth.shared.validAccessToken(),
              await SupabaseAuth.shared.userID == owner,
              AccountScope.current == owner else { throw XReplaySnapshot.Failure.accountChanged }
        guard let url = URL(string: "\(AppConfig.supabaseURL.absoluteString)/rest/v1/\(path)") else {
            throw XReplaySnapshot.Failure.unavailable
        }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 25)
        request.setValue(AppConfig.supabaseAnonKey, forHTTPHeaderField: "apikey")
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        if let body {
            request.httpMethod = "POST"
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = body
        }
        let (_, response) = try await URLSession.shared.data(for: request)
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard (200..<300).contains(status) else { throw XReplaySnapshot.Failure.http(status) }
    }

    private nonisolated static func directory(owner: String) throws -> URL {
        guard UUID(uuidString: owner) != nil else { throw XReplaySnapshot.Failure.accountChanged }
        let support = try FileManager.default.url(
            for: .applicationSupportDirectory, in: .userDomainMask,
            appropriateFor: nil, create: true
        )
        var directory = support.appendingPathComponent("written-x-replay", isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        var properties = URLResourceValues()
        properties.isExcludedFromBackup = true
        try directory.setResourceValues(properties)
        return directory.appendingPathComponent(owner, isDirectory: true)
    }
}
