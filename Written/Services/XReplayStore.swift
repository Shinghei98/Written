import Foundation

/// Keeps a short-lived, account-scoped copy until Supabase acknowledges it.
actor XReplayStore {
    static let shared = XReplayStore()
    private var active: [String: (id: UUID, task: Task<Bool, Never>)] = [:]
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

    func stage(_ snapshot: XReplaySnapshot, owner: String) throws {
        try Task.checkCancellation()
        guard AccountScope.current == owner, !erasing.contains(owner),
              !snapshot.expires(at: Date()) else { throw XReplaySnapshot.Failure.accountChanged }
        let file = try Self.file(owner: owner)
        try snapshot.encode().write(
            to: file, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication]
        )
    }

    func pending(owner: String) -> XReplaySnapshot? {
        guard AccountScope.current == owner,
              let file = try? Self.file(owner: owner),
              let body = try? Data(contentsOf: file),
              let snapshot = try? XReplaySnapshot.decode(body) else { return nil }
        if snapshot.expires(at: Date()) {
            Self.clear(owner: owner)
            return nil
        }
        return snapshot
    }

    @discardableResult
    func flush(owner: String) async -> Bool {
        while let worker = active[owner] {
            let saved = await worker.task.value
            if active[owner]?.id == worker.id { active.removeValue(forKey: owner) }
            if !saved { return false }
        }
        guard AppConfig.xReplayEnabled, AccountScope.current == owner, !erasing.contains(owner) else { return false }
        let id = UUID()
        let task = Task { await self.uploadPending(owner: owner) }
        active[owner] = (id, task)
        defer {
            if active[owner]?.id == id { active.removeValue(forKey: owner) }
        }
        return await task.value
    }

    func erase(owner: String) async throws {
        guard AccountScope.current == owner, erasing.insert(owner).inserted else {
            throw XReplaySnapshot.Failure.accountChanged
        }
        defer { erasing.remove(owner) }
        _ = await active[owner]?.task.value
        Self.clear(owner: owner)
        try await request("rpc/delete_x_replay_archive", owner: owner, body: Data("{}".utf8))
    }

    /// Clearing local files is safe before auth switches accounts.
    nonisolated static func clear(owner: String) {
        guard let file = try? file(owner: owner) else { return }
        try? FileManager.default.removeItem(at: file)
    }

    private func uploadPending(owner: String) async -> Bool {
        do {
            let file = try Self.file(owner: owner)
            while !erasing.contains(owner), AccountScope.current == owner,
                  FileManager.default.fileExists(atPath: file.path) {
                let payload = try Data(contentsOf: file)
                let snapshot = try XReplaySnapshot.decode(payload)
                if snapshot.expires(at: Date()) {
                    try FileManager.default.removeItem(at: file)
                    return false
                }
                let body = Data(#"{"p_snapshot":"#.utf8) + payload + Data("}".utf8)
                do {
                    try await request("rpc/save_x_replay_archive", owner: owner, body: body)
                } catch XReplaySnapshot.Failure.http(409), XReplaySnapshot.Failure.http(410) {
                    if let current = try? Data(contentsOf: file), current == payload {
                        try FileManager.default.removeItem(at: file)
                        return false
                    }
                    continue
                }
                if let current = try? Data(contentsOf: file), current == payload {
                    try FileManager.default.removeItem(at: file)
                }
            }
            return !erasing.contains(owner) && AccountScope.current == owner
        } catch {
            return false
        }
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

    private nonisolated static func file(owner: String) throws -> URL {
        let support = try FileManager.default.url(
            for: .applicationSupportDirectory, in: .userDomainMask,
            appropriateFor: nil, create: true
        )
        var directory = support.appendingPathComponent("written-x-replay", isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        var properties = URLResourceValues()
        properties.isExcludedFromBackup = true
        try directory.setResourceValues(properties)
        return directory.appendingPathComponent("\(owner).json")
    }
}
