import Combine
import Foundation
import UserNotifications

/// A finished connection is known locally. Personality is separate because
/// the receipt can arrive long after iOS has suspended the app.
enum GrowCompletion: Hashable {
    case connected(Modality)
    case archiveSaved

    static func connection(source: String, status: SourceStatus, tree: TreeState) -> Self? {
        guard case .done = status, let branch = Modality.owning(source: source),
              branch != .personality, tree.branches[branch] != nil else { return nil }
        return .connected(branch)
    }

    var title: String {
        switch self {
        case .connected(let branch): return "\(branch.label) connected"
        case .archiveSaved: return "Your import is saved"
        }
    }

    #if !WRITTEN_STAGING
    static func pendingImport(_ report: PersonalityAnalysis?, inactiveOrBackground: Bool,
                              hydrating: Bool, disconnecting: Bool) -> UUID? {
        guard inactiveOrBackground, !hydrating, !disconnecting, let report, !report.completed else { return nil }
        return report.importID
    }

    #endif

    #if WRITTEN_INTERNAL_RECALL && WRITTEN_CAMPUS_PROFILE
    static func canWatch(_ progress: CampusProfile.Progress) -> Bool {
        switch progress {
        // A restored job may still be running during the first status read.
        // Watching cannot start work. Publication still requires a real receipt.
        case .checking, .submitting, .server(.queued), .server(.running): return true
        default: return false
        }
    }
    #endif
}

/// Only the installation waiting on this particular import can be notified.
/// The push carries the opaque route token, never an owner or import ID.
struct GrowWatch: Equatable {
    let owner: String
    let deviceToken: String
    let routeToken: String
    let importID: UUID?

    struct Update {
        let watch: GrowWatch
        let sequence: Int64

        var arguments: [String: Any] {
            ["p_token": watch.deviceToken, "p_route_token": watch.routeToken,
             "p_import_id": watch.importID.map { $0.uuidString.lowercased() as Any } ?? NSNull(),
             "p_away": watch.importID != nil, "p_sequence": sequence]
        }
    }
}

@MainActor
final class GrowNotifications: ObservableObject {
    enum Visibility { case active, inactive, background }

    private let defaults: UserDefaults
    private let removePending: ([String]) -> Void
    private var registered: (owner: String, token: String)?
    @Published private(set) var device: GrowWatch?
    private var latest: Int64?
    private var waiting: [GrowCompletion: String] = [:]
    private var notified: [GrowCompletion: String] = [:]
    private var backgroundStart: TimeInterval?
    private var departure: (watch: GrowWatch, started: Date)?
    private static let transition: TimeInterval = 1
    private let sequenceKey = "written.grow.sequence"

    init(defaults: UserDefaults = .standard, removePending: @escaping ([String]) -> Void = {
        UNUserNotificationCenter.current().removePendingNotificationRequests(withIdentifiers: $0)
    }) {
        self.defaults = defaults
        self.removePending = removePending
    }

    private func tokenKey(_ owner: String) -> String { "written.grow.allow.\(owner)" }
    private func pendingKey(_ owner: String) -> String { "written.grow.pending.\(owner)" }

    func isEnabled(for owner: String) -> Bool {
        defaults.string(forKey: tokenKey(owner)) != nil
    }

    func enable(for owner: String) {
        if !isEnabled(for: owner) {
            defaults.set(UUID().uuidString.lowercased(), forKey: tokenKey(owner))
        }
        if let registered, registered.owner == owner {
            register(owner: owner, token: registered.token)
        }
    }

    func accepts(_ token: String, owner: String) -> Bool {
        defaults.string(forKey: tokenKey(owner)) == token.lowercased()
    }

    func register(owner: String, token: String) {
        registered = (owner, token)
        device = defaults.string(forKey: tokenKey(owner)).map {
            GrowWatch(owner: owner, deviceToken: token, routeToken: $0, importID: nil)
        }
    }

    func returned() {
        backgroundStart = nil
        departure = nil
        waiting.removeAll()
        if !notified.isEmpty { removePending(Array(notified.values)) }
        notified.removeAll()
    }

    func reset(owner: String) {
        returned()
        if registered?.owner == owner {
            registered = nil
            device = nil
        }
        defaults.removeObject(forKey: pendingKey(owner))
        defaults.removeObject(forKey: tokenKey(owner))
    }

    /// A permission sheet and a swipe Home both pass through inactive.
    /// Keep only the current opt-in token until iOS confirms which happened.
    func request(_ event: GrowCompletion, owner: String, visibility: Visibility,
                 now: TimeInterval = ProcessInfo.processInfo.systemUptime) -> UNNotificationRequest? {
        guard visibility != .active, let token = defaults.string(forKey: tokenKey(owner)),
              notified[event] == nil else { return nil }
        if visibility == .inactive {
            waiting[event] = token
            return nil
        }
        waiting[event] = nil
        if backgroundStart == nil { backgroundStart = now }
        let content = UNMutableNotificationContent()
        content.title = event.title
        content.body = "Open Grow to see what’s next."
        content.sound = .default
        content.userInfo = ["category": "grow", "token": token]
        // During the Home animation iOS can accept a nil trigger but never
        // display it. Hand off one request to iOS before suspension. Never
        // send an immediate alert plus a second, speculative retry.
        let crossing = backgroundStart.map { now - $0 < Self.transition } ?? false
        let trigger = crossing ? UNTimeIntervalNotificationTrigger(timeInterval: Self.transition, repeats: false) : nil
        let id = "written.grow.\(UUID().uuidString)"
        notified[event] = id
        return UNNotificationRequest(identifier: id, content: content, trigger: trigger)
    }

    func enteredBackground(owner: String?, now: TimeInterval = ProcessInfo.processInfo.systemUptime)
        -> [UNNotificationRequest] {
        if backgroundStart == nil { backgroundStart = now }
        let deferred = waiting
        waiting.removeAll()
        guard let owner else { return [] }
        return deferred.compactMap { event, token in
            guard accepts(token, owner: owner) else { return nil }
            return request(event, owner: owner, visibility: .background, now: now)
        }
    }

    /// A return or sign-out can win the race with the notification center's
    /// add callback. Cancel that exact ID again without touching a later trip.
    @discardableResult
    func submissionFinished(id: String, accepted: Bool) -> Bool {
        guard let event = notified.first(where: { $0.value == id })?.key else {
            if accepted { removePending([id]) }
            return false
        }
        if !accepted { notified[event] = nil }
        return true
    }

    /// Remember a pending Personality import locally, without arming the
    /// server for Control Center, permission prompts or an abandoned swipe.
    func becameInactive(watching watch: GrowWatch?, now: Date = Date()) {
        guard let watch, watch.importID != nil else { departure = nil; return }
        departure = (watch, now)
    }

    /// Persist the need to disarm across cold launches. A sequence stamped
    /// before each call lets the server ignore an arm arriving after a return.
    func update(_ watch: GrowWatch, now: Date = Date()) -> GrowWatch.Update? {
        let key = pendingKey(watch.owner)
        guard watch.importID != nil || defaults.bool(forKey: key) else { return nil }
        defaults.set(true, forKey: key)
        let previous = (defaults.object(forKey: sequenceKey) as? NSNumber)?.int64Value ?? 0
        // 0550 compares the report timestamp to this microsecond sequence.
        // Include a seal during this swipe only if the same pending watch
        // survives through confirmed backgrounding. Never backdate a cancel.
        let timestamp: Date
        if let departure, departure.watch == watch,
           (0...Self.transition).contains(now.timeIntervalSince(departure.started)) {
            timestamp = departure.started
        } else {
            timestamp = now
        }
        departure = nil
        let sequence = max(previous + 1, Int64(timestamp.timeIntervalSince1970 * 1_000_000))
        defaults.set(sequence, forKey: sequenceKey)
        latest = sequence
        return GrowWatch.Update(watch: watch, sequence: sequence)
    }

    func isCurrent(_ update: GrowWatch.Update) -> Bool { latest == update.sequence }

    func acknowledged(_ update: GrowWatch.Update) {
        if isCurrent(update), update.watch.importID == nil {
            defaults.removeObject(forKey: pendingKey(update.watch.owner))
        }
    }
}
