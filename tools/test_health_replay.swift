import Foundation

// The replay test never uses account storage. This supplies the namespace that
// BanList's persistence methods need when compiled outside the iOS target.
enum AccountScope {
    static func key(_ value: String) -> String { value }
}

@main
struct HealthReplayChecks {
    static func main() throws {
        let dayRows = (1...7).map { day in
            record("activity_day", id: String(day), extra: "steps=\(5000 + day * 1000);first_move=07:00")
        }
        let hourlyRows = [
            record("activity_hour", id: "07", extra: "hour=7;share=0.4"),
            record("activity_hour", id: "12", extra: "hour=12;share=0.2")
        ]
        let running = record("workout", id: "run", name: "Running", extra: "duration_min=35")
        let yoga = record("workout", id: "yoga", name: "Yoga", extra: "duration_min=45")
            .markedRemoved(reason: "banned_sport")
        let saved = dayRows + hourlyRows + [running, yoga]
        let data = try JSONEncoder().encode(saved)
        let restored = try JSONDecoder().decode([DistilledRecord].self, from: data)
        let replayed = LifestyleHighlights.replay(in: restored)

        precondition(replayed == LifestyleHighlights.replay(in: saved))
        precondition(replayed?.averageDailySteps == 9000)
        precondition(replayed?.chronotype?.medianWakeMinutes == 420)
        precondition(replayed?.hourlyActivity[7] == 1 && replayed?.hourlyActivity[12] == 0.5)
        precondition(replayed?.sports == [.init(name: "Running", sessions: 1, minutes: 35)])
        precondition(LifestyleHighlights.replay(in: [yoga]) == .empty)
        precondition(LifestyleHighlights.replay(in: [record("age", id: "age")]) == nil)
        precondition(LifestyleHighlights.replay(in: [
            record("step_sample", id: "unsupported", extra: "steps=100")
        ]) == nil)

        let legacy = Data(#"{"hourlyActivity":[],"sports":[],"averageDailySteps":8400}"#.utf8)
        let cached = try JSONDecoder().decode(LifestyleHighlights.Summary.self, from: legacy)
        precondition(cached.averageDailySteps == 8400 && cached.chronotype == nil)
        try checkPendingUploads(rows: saved)
        print("Apple Health replay and pending upload checks passed")
    }

    private static func checkPendingUploads(rows: [DistilledRecord]) throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let firstAccount = PendingHealthReplayStore(directory: root.appendingPathComponent("first"))
        let secondAccount = PendingHealthReplayStore(directory: root.appendingPathComponent("second"))
        defer { try? FileManager.default.removeItem(at: root) }

        let stepSample = record("step_sample", id: "sample", extra: "steps=100")
        let profileCharacteristic = record("biological_sex", id: "profile")
        let first = try firstAccount.stage(rows + [stepSample, profileCharacteristic], now: Date(timeIntervalSince1970: 1))
        let later = record("workout", id: "later", name: "Cycling")
        let missing = PendingHealthReplayStore.missingSummaries(
            local: rows + [later, stepSample, profileCharacteristic, record("age", id: "age")], cloud: rows
        )
        precondition(missing.map(\.itemID) == ["later"])
        let second = try firstAccount.stage(missing, updatesSignals: false, now: Date(timeIntervalSince1970: 2))
        precondition(first && second)
        let other = try secondAccount.next()
        precondition(other == nil)

        // Reopen the store as if the app had restarted after a failed request.
        let reopened = PendingHealthReplayStore(directory: firstAccount.directory)
        guard let batch = try reopened.next() else { preconditionFailure("The queued upload disappeared") }
        precondition(batch.records.map(\.itemID) == rows.map(\.itemID) && batch.updatesSignals)
        try reopened.acknowledge(batch)
        let remaining = try reopened.next()
        precondition(remaining?.records.map(\.itemID) == ["later"] && remaining?.updatesSignals == false)
        #if WRITTEN_INTERNAL_RECALL
        let summary = DistilledRecord(source: "steam", dataType: "game", itemID: "new", name: "Game",
                                      creator: "", detail: "", extra: "", collectedAt: Date(timeIntervalSince1970: 0))
        try firstAccount.stageSummary([], source: "steam")
        try firstAccount.stageSummary([summary], source: "steam")
        try firstAccount.stageSummary([], source: "youtube")
        // A relaunch or failed sync leaves the newest complete source pending.
        let isolated = try secondAccount.nextSummary()
        let queued = try reopened.nextSummary()
        let retry = try reopened.nextSummary()
        precondition(isolated == nil && queued?.source == "steam" && queued?.records.map(\.itemID) == [summary.itemID])
        precondition(retry?.records.map(\.itemID) == queued?.records.map(\.itemID))
        try reopened.removeSummary("steam")
        let empty = try reopened.nextSummary()
        precondition(empty?.source == "youtube" && empty?.records == [])
        let health = try reopened.next()
        precondition(health?.records.map(\.itemID) == ["later"])
        precondition((try? reopened.stageSummary([], source: "../other")) == nil)
        #endif
        try reopened.clear()
        let afterDisconnect = try reopened.next()
        precondition(afterDisconnect == nil)
        #if WRITTEN_INTERNAL_RECALL
        let summaries = try reopened.nextSummary()
        precondition(summaries == nil)
        #endif
    }

    private static func record(
        _ type: String, id: String, name: String = "", extra: String = ""
    ) -> DistilledRecord {
        DistilledRecord(
            source: "health", dataType: type, itemID: id, name: name,
            creator: "", detail: "", extra: extra, collectedAt: Date(timeIntervalSince1970: 0)
        )
    }
}
