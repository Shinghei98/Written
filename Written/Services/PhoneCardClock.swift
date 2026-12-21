#if DEBUG && WRITTEN_PHONE_TIMING && WRITTEN_INTERNAL_RECALL
import CryptoKit
import Foundation

// Local instrumented build only. Keep IDs, content and answers out of the log.
// A run-scoped fingerprint lets the private report join delivery receipts.
@MainActor
enum PhoneCardClock {
    private static var zero: TimeInterval?
    private static var active: UUID?
    private static var numbers: [String: Int] = [:]
    private static var ranks: [String: Int] = [:]
    private static var awaiting = Set<String>()
    private static var previous: [Int]?
    private static var adaptiveSession: String?
    private static let writer = DispatchQueue(label: "written.phone.card-timing")
    private static var file: URL?

    enum Stage: String { case noText, prompt, parsed, formatError, saveError }
    static func stage(_ stage: Stage) { log(stage.rawValue) }

    static func beginPaste(to destination: URL = URL.cachesDirectory.appendingPathComponent("written-phone-timing.jsonl")) {
        reset(to: destination)
        log("paste", replace: true)
    }

    private static func reset(to destination: URL) {
        zero = ProcessInfo.processInfo.systemUptime
        file = destination
        active = nil
        adaptiveSession = nil
        numbers.removeAll()
        ranks.removeAll()
        awaiting.removeAll()
        previous = nil
    }

    /// A new ranking session can open an existing import without another paste.
    static func adaptive(_ id: UUID, session: String, count: Int,
                         to destination: URL = URL.cachesDirectory.appendingPathComponent("written-phone-timing.jsonl")) {
        guard active != id || adaptiveSession != session else { return }
        let restart = active != id || adaptiveSession != nil
        if restart {
            reset(to: destination)
            active = id
        }
        adaptiveSession = session
        log("adaptive", remaining: count, replace: restart)
    }

    static func reordered(_ id: UUID, _ keys: [String]) {
        guard active == id, adaptiveSession != nil else { return }
        log("reordered", keys.map { ordinal($0) }, remaining: keys.count)
    }

    static func connected(_ id: UUID) {
        guard zero != nil, active == nil else { return }
        active = id
        log("connected")
    }

    private static func ordinal(_ key: String) -> Int {
        if let existing = numbers[key] { return existing }
        let number = numbers.count + 1
        numbers[key] = number
        return number
    }

    static func received(_ id: UUID, _ keys: [String]) {
        guard active == id else { return }
        let ids = keys.map { ordinal($0) }
        if ids == previous { return }
        previous = ids
        log("final", ids)
    }

    static func appeared(_ id: UUID, _ question: String) {
        // Only the front face calls this. Foregrounding or remounting that
        // face cannot create another impression or change its exposure rank.
        guard active == id, ranks[question] == nil else { return }
        ranks[question] = ranks.count + 1
        log("visible", question: question)
    }

    static func swiped(_ id: UUID, _ question: String, remaining: Int) {
        guard active == id, awaiting.insert(question).inserted else { return }
        log("swipe", question: question, remaining: remaining)
    }

    static func acknowledged(_ id: UUID, _ question: String, accepted: Bool) {
        guard active == id, awaiting.remove(question) != nil else { return }
        log(accepted ? "ack" : "refused", question: question)
    }

    private nonisolated static func tag(_ text: String) -> String {
        SHA256.hash(data: Data(text.utf8)).prefix(16).map { String(format: "%02x", $0) }.joined()
    }

    private static func log(_ name: String, _ deck: [Int] = [], question: String? = nil,
                            remaining: Int? = nil, replace: Bool = false) {
        guard let zero, let url = file else { return }
        let seconds = ProcessInfo.processInfo.systemUptime - zero
        let run = active?.uuidString.lowercased()
        let ids = question.map { [ordinal($0)] } ?? deck
        let rank = question.flatMap { ranks[$0] }
        writer.async {
            var row: [String: Any] = ["event": name, "seconds": seconds, "ids": ids]
            if let run {
                row["run"] = tag(run)
                if let question { row["card"] = tag(run + ":" + question) }
            }
            if let rank { row["rank"] = rank }
            if let remaining { row["remaining"] = remaining }
            guard var bytes = try? JSONSerialization.data(withJSONObject: row) else { return }
            bytes.append(10)
            if replace {
                try? bytes.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
            } else if let output = try? FileHandle(forWritingTo: url) {
                defer { try? output.close() }
                do {
                    _ = try output.seekToEnd()
                    try output.write(contentsOf: bytes)
                } catch { return }
            }
        }
    }
    #if os(macOS)
    static func flushForTesting() { writer.sync {} }
    #endif
}
#endif
