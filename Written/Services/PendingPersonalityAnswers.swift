#if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
import Foundation

/// Only unacknowledged taps survive a suspended or terminated app. No wording
/// or evidence is cached. The same token can safely be retried after a lost reply.
struct PendingPersonalityAnswers {
    let owner: String
    let importID: UUID
    var root: URL = .applicationSupportDirectory

    private var directory: URL {
        root.appendingPathComponent("written-answers-v1", isDirectory: true)
    }

    private var file: URL {
        directory.appendingPathComponent(owner + "-" + importID.uuidString + ".plist")
    }

    // Always deliver a parent Yes before a follow-up, even after relaunch.
    private struct Swipe: Codable, Equatable {
        let id: String
        let value: PersonalityAnswer
    }

    func load() throws -> [String: PersonalityAnswer] {
        try queue().reduce(into: [:]) { $0[$1.id] = $1.value }
    }

    private func queue() throws -> [Swipe] {
        do {
            let data = try Data(contentsOf: file)
            let decoder = PropertyListDecoder()
            if let ordered = try? decoder.decode([Swipe].self, from: data) { return ordered }
            // A pre-update outbox only contains independent answers.
            if let old = try? decoder.decode([String: PersonalityAnswer].self, from: data) {
                return old.map { Swipe(id: $0.key, value: $0.value) }
            }
            return try decoder.decode([String: Bool].self, from: data)
                .map { Swipe(id: $0.key, value: $0.value ? .yes : .no) }
        } catch let error as CocoaError where error.code == .fileReadNoSuchFile {
            return []
        }
    }

    /// Stage before advancing the deck. All read-modify-writes happen on
    /// the main actor so a returning answer cannot overwrite the next swipe.
    @MainActor
    func stage(_ id: String, value: PersonalityAnswer) throws {
        var pending = try queue()
        pending.removeAll { $0.id == id }
        pending.append(Swipe(id: id, value: value))
        var folder = directory
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        var protection = URLResourceValues()
        protection.isExcludedFromBackup = true
        try folder.setResourceValues(protection)
        try write(pending)
    }

    @MainActor
    func flush(send: (String, PersonalityAnswer) async throws -> Bool, refused: (String) -> Void) async throws {
        while let swipe = try queue().first {
            try Task.checkCancellation()
            let accepted = try await send(swipe.id, swipe.value)
            #if DEBUG && WRITTEN_PHONE_TIMING
            PhoneCardClock.acknowledged(importID, swipe.id, accepted: accepted)
            #endif
            try remove(swipe)
            if !accepted { refused(swipe.id) }
        }
    }

    private func remove(_ swipe: Swipe) throws {
        var pending = try queue()
        guard let index = pending.firstIndex(of: swipe) else { return }
        pending.remove(at: index)
        if pending.isEmpty {
            try FileManager.default.removeItem(at: file)
        } else {
            try write(pending)
        }
    }

    private func write(_ pending: [Swipe]) throws {
        let data = try PropertyListEncoder().encode(pending)
        #if os(iOS)
        try data.write(to: file, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        #else
        try data.write(to: file, options: .atomic)
        #endif
    }

    func clear() {
        try? FileManager.default.removeItem(at: file)
    }
}
#endif
