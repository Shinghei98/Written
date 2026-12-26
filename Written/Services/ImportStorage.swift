import Foundation

/// A reset retires one immutable server folder. Persist that folder before
/// sending the RPC so an interrupted reset can only retry its original target.
actor ImportStorage {
    static let shared = ImportStorage()

    private var roots: [String: String] = [:]

    private nonisolated static func pendingURL(owner: String) -> URL {
        URL.applicationSupportDirectory.appendingPathComponent("disconnect-\(owner).pending")
    }

    nonisolated static func hasPendingReset(owner: String) -> Bool {
        UUID(uuidString: owner) != nil && FileManager.default.fileExists(atPath: pendingURL(owner: owner).path)
    }

    nonisolated static func finishReset(owner: String) {
        guard UUID(uuidString: owner) != nil else { return }
        try? FileManager.default.removeItem(at: pendingURL(owner: owner))
    }

    static func root(owner: String) async throws -> String {
        try await shared.currentRoot(owner: owner)
    }

    private func currentRoot(owner: String) async throws -> String {
        guard UUID(uuidString: owner) != nil, AccountScope.current == owner, !Task.isCancelled,
              !Self.hasPendingReset(owner: owner) else { throw CancellationError() }
        if let root = roots[owner] { return root }
        let rows = try await PostgREST.callFunction("import_storage_root", arguments: ["p_expected_owner": owner],
                                                   expectedOwner: owner)
        guard AccountScope.current == owner, !Task.isCancelled, !Self.hasPendingReset(owner: owner),
              let root = rows.first?["value"] as? String, Self.valid(root, owner: owner),
              roots[owner] == nil || roots[owner] == root else { throw URLError(.badServerResponse) }
        roots[owner] = root
        return root
    }

    private static func valid(_ root: String, owner: String) -> Bool {
        if root == owner { return true }
        let parts = root.components(separatedBy: "/")
        return parts.count == 2 && parts[0] == owner && UUID(uuidString: parts[1]) != nil
    }

    func disconnect(owner: String) async throws {
        guard UUID(uuidString: owner) != nil, AccountScope.current == owner else { throw CancellationError() }
        let file = Self.pendingURL(owner: owner)
        let previous: String
        if Self.hasPendingReset(owner: owner) {
            previous = try String(contentsOf: file, encoding: .utf8)
        } else {
            previous = try await currentRoot(owner: owner)
            try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
            try Data(previous.utf8).write(to: file, options: .atomic)
        }
        guard Self.valid(previous, owner: owner), AccountScope.current == owner else { throw CancellationError() }
        let rows = try await PostgREST.callFunction("disconnect_all", arguments: [
            "p_expected_owner": owner, "p_expected_root": previous
        ])
        guard let next = rows.first?["value"] as? String, Self.valid(next, owner: owner),
              next != previous, next != owner else { throw URLError(.badServerResponse) }
        roots[owner] = next
    }
}
