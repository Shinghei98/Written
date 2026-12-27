#if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
import Foundation

/// A transient, owner-scoped response. Never persist a private PNG or grant
/// in UserDefaults, and never send the phone's own pet names or selections.
struct GardenPetSticker: Equatable, Sendable {
    enum Action: String, Sendable { case status, request = "request_v1", remove }
    enum State: String, Sendable { case available, pending, ready, unavailable, failed }
    enum Basis: String, Sendable { case portrait, description }

    let scope: String
    let state: State
    let basis: Basis?
    let png: Data?

    /// Keep following the job while its page is open, including a delayed worker retry.
    /// Only a read may be repeated. A lost opt-in or removal reply needs a status check.
    @MainActor static func follow(
        action: Action, scope: String?,
        fetch: (Action, String?) async throws -> Self?,
        receive: (Self?) throws -> Void,
        wait: (Int) async throws -> Void = { try await Task.sleep(for: .seconds($0)) }
    ) async throws {
        var next = action
        var reconciling: Action?
        var pendingReads = 0
        var failures = 0
        while true {
            try Task.checkCancellation()
            let result: Self?
            do {
                result = try await fetch(next, next == .status ? nil : scope)
            } catch is CancellationError {
                throw CancellationError()
            } catch {
                try Task.checkCancellation()
                // A write can commit just before connectivity drops. Never send
                // it a second time. Ask for the owner's current receipt instead.
                if next != .status, let failure = error as? URLError,
                   [.timedOut, .networkConnectionLost, .notConnectedToInternet].contains(failure.code) {
                    reconciling = next
                    next = .status
                    try await wait(2)
                    continue
                }
                guard next == .status, failures < 2 else { throw error }
                failures += 1
                try await wait(failures == 1 ? 2 : 5)
                continue
            }
            try Task.checkCancellation()
            if let lost = reconciling {
                // A different input, or a request that never reached the server,
                // needs a deliberate new choice. Hide unconfirmed removals.
                if lost == .remove {
                    guard result == nil else { throw URLError(.badServerResponse) }
                } else {
                    guard let result, result.scope == scope, result.state != .available
                    else { throw URLError(.badServerResponse) }
                }
                reconciling = nil
            }
            try receive(result)
            guard result?.state == .pending else { return }
            next = .status
            failures = 0
            // Pick up a fresh painting quickly, then ease off for long queues.
            pendingReads += 1
            try await wait(pendingReads <= 12 ? 10 : pendingReads <= 20 ? 30 : 60)
        }
    }

    static func decode(_ rows: [[String: Any]], action: Action = .status, scope expected: String? = nil) throws -> Self? {
        if rows.isEmpty && action == .status { return nil }
        guard rows.count == 1, let payload = rows.first?["payload"] as? [String: Any],
              let raw = payload["state"] as? String else { throw URLError(.badServerResponse) }
        if raw == "removed" { return nil }
        guard action != .remove, let state = State(rawValue: raw),
              let scope = payload["scope"] as? String, scope.utf8.count == 64,
              scope.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }),
              action != .request || (expected == scope && state != .available)
        else { throw URLError(.badServerResponse) }
        if state != .ready {
            guard payload["png"] is NSNull, payload["basis"] is NSNull else { throw URLError(.badServerResponse) }
            return Self(scope: scope, state: state, basis: nil, png: nil)
        }
        guard let method = payload["basis"] as? String, let basis = Basis(rawValue: method),
              let encoded = payload["png"] as? String,
              let png = GardenStickerPNG.decode(encoded, width: 512, height: 512)?.png
        else { throw URLError(.badServerResponse) }
        return Self(scope: scope, state: state, basis: basis, png: png)
    }
}
#endif
