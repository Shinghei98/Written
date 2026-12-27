import Foundation

/// The account's protected replay directory. Health captures are FIFO.
/// Other source summaries use one replaceable file per connection.
struct PendingHealthReplayStore {
    struct Batch {
        let file: URL
        let records: [DistilledRecord]
        let updatesSignals: Bool
    }

    private struct Payload: Codable {
        let records: [DistilledRecord]
        let updatesSignals: Bool
    }

    let directory: URL

    static func forAccount(_ owner: String) throws -> Self {
        let support = try FileManager.default.url(
            for: .applicationSupportDirectory, in: .userDomainMask,
            appropriateFor: nil, create: true
        )
        return Self(directory: support.appendingPathComponent("written-health-replay-\(owner)", isDirectory: true))
    }

    /// Age is the existing coarse profile row. Activity is limited to workouts
    /// and the aggregates that HealthKitDistiller already produces.
    static func cloudRecords(in records: [DistilledRecord]) -> [DistilledRecord] {
        records.filter { record in
            record.source == "health" && ["workout", "activity_day", "activity_hour", "age"].contains(record.dataType)
        }
    }

    /// A previously saved summary can be recovered without replacing an item
    /// the server already has. Profile rows are outside this recovery path.
    static func missingSummaries(local: [DistilledRecord], cloud: [DistilledRecord]) -> [DistilledRecord] {
        func key(_ record: DistilledRecord) -> String { "\(record.dataType):\(record.itemID)" }
        let saved = Set(cloudRecords(in: cloud).map(key))
        return cloudRecords(in: local).filter { $0.dataType != "age" && !saved.contains(key($0)) }
    }

    @discardableResult
    func stage(
        _ records: [DistilledRecord], updatesSignals: Bool = true, now: Date = Date()
    ) throws -> Bool {
        let rows = Self.cloudRecords(in: records)
        guard !rows.isEmpty else { return false }
        let milliseconds = Int64(now.timeIntervalSince1970 * 1000)
        let file = directory.appendingPathComponent(String(format: "%020lld", milliseconds) + "-\(UUID()).json")
        try save(Payload(records: rows, updatesSignals: updatesSignals), to: file)
        return true
    }

    private func save(_ payload: Payload, to file: URL) throws {
        var directory = file.deletingLastPathComponent()
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        var protection = URLResourceValues()
        protection.isExcludedFromBackup = true
        try directory.setResourceValues(protection)
#if os(iOS)
        let options: Data.WritingOptions = [.atomic, .completeFileProtectionUntilFirstUserAuthentication]
#else
        let options: Data.WritingOptions = .atomic
#endif
        try JSONEncoder().encode(payload).write(to: file, options: options)
    }

    private func firstFile(in directory: URL) throws -> URL? {
        let files: [URL]
        do {
            files = try FileManager.default.contentsOfDirectory(
                at: directory, includingPropertiesForKeys: nil, options: [.skipsHiddenFiles]
            )
        } catch let error as CocoaError where error.code == .fileReadNoSuchFile || error.code == .fileNoSuchFile {
            return nil
        }
        return files.filter({ $0.pathExtension == "json" }).min(by: {
            $0.lastPathComponent < $1.lastPathComponent
        })
    }

    func next() throws -> Batch? {
        guard let file = try firstFile(in: directory) else { return nil }
        let payload = try JSONDecoder().decode(Payload.self, from: Data(contentsOf: file))
        return Batch(file: file, records: Self.cloudRecords(in: payload.records), updatesSignals: payload.updatesSignals)
    }

    func acknowledge(_ batch: Batch) throws {
        if FileManager.default.fileExists(atPath: batch.file.path) {
            try FileManager.default.removeItem(at: batch.file)
        }
    }

    func clear() throws {
        do {
            try FileManager.default.removeItem(at: directory)
        } catch CocoaError.fileNoSuchFile {
            return
        }
    }

    #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
    private var summaries: URL { directory.appendingPathComponent("summaries", isDirectory: true) }

    private func summaryURL(_ source: String) throws -> URL {
        guard !source.isEmpty, source.allSatisfy({ $0.isLetter || $0.isNumber || $0 == "_" }),
              !["user", "chatgpt", "health"].contains(source) else { throw URLError(.badURL) }
        return summaries.appendingPathComponent(source + ".json")
    }

    /// A source may deliberately upload an empty summary to register a connection.
    func stageSummary(_ rows: [DistilledRecord], source: String) throws {
        try save(Payload(records: rows, updatesSignals: false), to: summaryURL(source))
    }

    func nextSummary() throws -> (source: String, records: [DistilledRecord])? {
        guard let file = try firstFile(in: summaries) else { return nil }
        let source = file.deletingPathExtension().lastPathComponent
        let data = try Data(contentsOf: summaryURL(source))
        return (source, try JSONDecoder().decode(Payload.self, from: data).records)
    }

    func removeSummary(_ source: String) throws {
        let file = try summaryURL(source)
        if FileManager.default.fileExists(atPath: file.path) {
            try FileManager.default.removeItem(at: file)
        }
    }
    #endif
}
