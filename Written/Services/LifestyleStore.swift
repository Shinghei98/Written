import Foundation

/// Account-scoped fitness summary for installs that have no activity records to replay.
enum LifestyleStore {
    /// Application Support beside the distillation, one file per account.
    private static var fileURL: URL? {
        guard let directory = try? FileManager.default.url(
            for: .applicationSupportDirectory, in: .userDomainMask,
            appropriateFor: nil, create: true
        ) else { return nil }
        return directory.appendingPathComponent("written-lifestyle-\(AccountScope.current).json")
    }

    static func load() -> LifestyleHighlights.Summary? {
        guard let fileURL, let data = try? Data(contentsOf: fileURL),
              let cached = try? JSONDecoder().decode(LifestyleHighlights.Summary.self, from: data)
        else { return nil }
        return cached
    }

    // Write the small summary in the same account session that produced it.
    // A detached write can race sign-out or resolve the next account's path.
    static func save(_ summary: LifestyleHighlights.Summary) {
        guard summary != .empty else { return clear() }
        guard let fileURL, let data = try? JSONEncoder().encode(summary) else { return }
        try? data.write(to: fileURL, options: .atomic)
    }

    static func clear() {
        guard let fileURL else { return }
        try? FileManager.default.removeItem(at: fileURL)
    }
}
