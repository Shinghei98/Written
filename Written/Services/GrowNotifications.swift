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

    static func pendingImport(_ report: PersonalityAnalysis?, background: Bool,
                              hydrating: Bool, disconnecting: Bool) -> UUID? {
        guard background, !hydrating, !disconnecting, let report, !report.completed else { return nil }
        return report.importID
    }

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
    private let defaults: UserDefaults
    private var registered: (owner: String, token: String)?
    @Published private(set) var device: GrowWatch?
    private var latest: Int64?
    private var notified: Set<GrowCompletion> = []
    private let sequenceKey = "written.grow.sequence"

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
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

    func request(_ event: GrowCompletion, owner: String, background: Bool) -> UNNotificationRequest? {
        guard background, let token = defaults.string(forKey: tokenKey(owner)),
              notified.insert(event).inserted else { return nil }
        let content = UNMutableNotificationContent()
        content.title = event.title
        content.body = "Open Grow to see what’s next."
        content.sound = .default
        content.userInfo = ["category": "grow", "token": token]
        // A nil trigger means immediate delivery. No delayed fallback.
        return UNNotificationRequest(identifier: "written.grow.\(UUID().uuidString)", content: content, trigger: nil)
    }

    /// Persist the need to disarm across cold launches. A sequence stamped
    /// before each call lets the server ignore an arm arriving after a return.
    func update(_ watch: GrowWatch, now: Date = Date()) -> GrowWatch.Update? {
        let key = pendingKey(watch.owner)
        guard watch.importID != nil || defaults.bool(forKey: key) else { return nil }
        defaults.set(true, forKey: key)
        let previous = (defaults.object(forKey: sequenceKey) as? NSNumber)?.int64Value ?? 0
        let sequence = max(previous + 1, Int64(now.timeIntervalSince1970 * 1_000_000))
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
