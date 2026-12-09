import Foundation

/// Queues the existing HealthKit cloud rows until Supabase acknowledges them.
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

        var directory = directory
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        var protection = URLResourceValues()
        protection.isExcludedFromBackup = true
        try directory.setResourceValues(protection)
        let milliseconds = Int64(now.timeIntervalSince1970 * 1000)
        let file = directory.appendingPathComponent(String(format: "%020lld", milliseconds) + "-\(UUID()).json")
#if os(iOS)
        let options: Data.WritingOptions = [.atomic, .completeFileProtectionUntilFirstUserAuthentication]
#else
        let options: Data.WritingOptions = .atomic
#endif
        try JSONEncoder().encode(Payload(records: rows, updatesSignals: updatesSignals)).write(to: file, options: options)
        return true
    }

    func next() throws -> Batch? {
        let files: [URL]
        do {
            files = try FileManager.default.contentsOfDirectory(
                at: directory, includingPropertiesForKeys: nil, options: [.skipsHiddenFiles]
            )
        } catch let error as CocoaError where error.code == .fileReadNoSuchFile || error.code == .fileNoSuchFile {
            return nil
        }
        guard let file = files.filter({ $0.pathExtension == "json" }).min(by: {
            $0.lastPathComponent < $1.lastPathComponent
        }) else { return nil }
        let payload = try JSONDecoder().decode(Payload.self, from: Data(contentsOf: file))
        return Batch(file: file, records: Self.cloudRecords(in: payload.records), updatesSignals: payload.updatesSignals)
    }

    func acknowledge(_ batch: Batch) throws {
        if FileManager.default.fileExists(atPath: batch.file.path) {
            try FileManager.default.removeItem(at: batch.file)
        }
    }

    func clear() {
        try? FileManager.default.removeItem(at: directory)
    }
}
