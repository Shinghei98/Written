#if WRITTEN_CAMPUS_STUDENT && (!WRITTEN_CAMPUS_PROFILE || WRITTEN_INTERNAL_RECALL || DEBUG || WRITTEN_STAGING || WRITTEN_PHONE_TIMING || WRITTEN_PHOTO_TIMING || WRITTEN_PHOTO_SAMPLE)
#error("Student campus builds require the cloud route and exclude internal, staging, debug and timing tools.")
#elseif WRITTEN_CAMPUS_PROFILE && !WRITTEN_INTERNAL_RECALL && !WRITTEN_CAMPUS_STUDENT
#error("Choose an internal or student campus build explicitly.")
#endif

#if WRITTEN_CAMPUS_PROFILE
import Foundation

/// A source connection or a restored Personality reply is never an authorization.
/// Only the accepted US policy and the exact connected sources go to admission.
struct CampusProfile {
    #if WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS
    static let policy = CampusAnchor.policy
    #else
    static let policy = "campus-profile-us-v1"
    #endif
    static let supported: Set<String> = [
        "amazon", "apple_calendar", "apple_music", "apple_podcasts", "chatgpt", "chewy",
        "crunchyroll", "duolingo", "google_calendar", "health", "location", "music_library",
        "netflix", "outlook_calendar", "petco", "petsmart", "photos", "prime_video",
        "steam", "twitch", "twitter", "youtube"
    ]

    struct Scope: Equatable {
        let request: PersonalityImportWindow.Request
        let sources: [String]

        init(request: PersonalityImportWindow.Request, connections: Set<String>) {
            self.request = request
            // All three Personality providers use the chatgpt storage connection.
            sources = connections.subtracting(["user"]).union(["chatgpt"]).sorted()
        }

        var supported: Bool {
            let selected = Set(sources)
            #if WRITTEN_CAMPUS_STUDENT
            // Existing accounts can restore sources that the invitation build
            // does not offer. Never silently omit one from the exact consent.
            guard selected.isDisjoint(with: ["health", "location"]) else { return false }
            #endif
            return selected.isSubset(of: CampusProfile.supported)
        }

        // A pending withdrawal survives termination. Never persist a grant.
        private var stopKey: String { "written.campus.stop.\(request.owner)" }
        var stopping: Bool { UserDefaults.standard.string(forKey: stopKey) == request.importID.uuidString }

        func saveStop() { UserDefaults.standard.set(request.importID.uuidString, forKey: stopKey) }

        func clearStop() {
            if stopping { UserDefaults.standard.removeObject(forKey: stopKey) }
        }
    }

    enum State: String, CaseIterable {
        case absent, queued, running, held, complete, denied, expired, revoked, unavailable

        static func decode(_ rows: [[String: Any]]) throws -> Self {
            guard rows.count == 1, let text = rows[0]["state"] as? String, let value = Self(rawValue: text)
            else { throw URLError(.badServerResponse) }
            return value
        }
    }

    enum Progress: Equatable {
        case checking, submitting, stopping, stopUnconfirmed, syncFailed, unknown, server(State)
    }

    struct Work: Equatable {
        let scope: Scope
        let generation: UInt
    }

    private var scope: Scope?
    private var progress = Progress.checking
    private var generation: UInt = 0
    private var approval: Scope?
    // A temporary loss of connectivity or a paused route does not cancel an
    // existing grant. Keep the ability to withdraw for that import only.
    private var activeImport: PersonalityImportWindow.Request?

    func canStop(_ scope: Scope) -> Bool {
        if scope.stopping { return true }
        switch progress(for: scope) {
        case .submitting, .server(.queued), .server(.running), .server(.held):
            return true
        case .checking, .unknown, .server(.denied):
            return activeImport?.owner == scope.request.owner
                && activeImport?.importID == scope.request.importID
        default:
            return false
        }
    }

    #if WRITTEN_CAMPUS_STUDENT
    /// A restored reply alone has no pending authorization. Show a paused
    /// import's withdrawal action even if its next status check is denied.
    func personalityExpanded(_ scope: Scope, preference: Bool?) -> Bool {
        if canStop(scope) { return true }
        if let preference { return preference }
        switch progress(for: scope) {
        case .server(.absent), .syncFailed, .server(.complete): return true
        default: return false
        }
    }
    #endif

    // A queued import cannot start more often than a dispatcher tick.
    // Stagger foreground reads and return to short polls during processing.
    static func pollDelay(queuedChecks: Int, jitter: Double = .random(in: 0...1)) -> Double {
        let base = queuedChecks > 0 ? min(15, 3 * min(queuedChecks, 5)) : 3
        return Double(base) + jitter
    }

    func work(for scope: Scope) -> Work { Work(scope: scope, generation: generation) }

    func progress(for scope: Scope) -> Progress {
        if scope.stopping { return self.scope == scope && progress == .stopping ? .stopping : .stopUnconfirmed }
        return self.scope == scope ? progress : .checking
    }

    mutating func refresh(_ scope: Scope) {
        generation &+= 1
        approval = nil
        self.scope = scope
        progress = scope.stopping ? .stopping : .checking
    }

    mutating func approve(_ scope: Scope) {
        guard scope.supported, progress(for: scope) == .server(.absent) else { return }
        refresh(scope)
        approval = scope
        progress = .submitting
    }

    mutating func stop(_ scope: Scope) {
        guard canStop(scope) else { return }
        scope.saveStop()
        refresh(scope)
    }

    enum Action { case request, status, revoke }

    /// Pre-cloud reports have no admission row. A fresh story read checks
    /// the database revision and receipt, even on a clean install.
    static func published(_ status: (PersonalityAnalysis, StoryCheckpoint)?, state: State,
                          for request: PersonalityImportWindow.Request,
                          pending: PersonalityAnalysis) -> Bool {
        guard state == .absent || state == .complete, let (report, checkpoint) = status else { return false }
        return !pending.completed && report.completed && pending.provider == report.provider
            && pending.importID == request.importID && report.importID == request.importID
            && checkpoint.owner == request.owner && checkpoint.importID == request.importID
            && !checkpoint.revision.isEmpty
    }

    /// A cancelled or ambiguous submission resumes with a read. It never
    /// resubmits consent, even if source names happen to match a later import.
    mutating func begin(_ work: Work) -> Action {
        defer { approval = nil }
        if work.scope.stopping { return .revoke }
        guard approval == work.scope else { return .status }
        activeImport = work.scope.request
        return .request
    }

    mutating func show(_ progress: Progress, for work: Work) {
        guard generation == work.generation else { return }
        switch progress {
        case .server(.queued), .server(.running), .server(.held):
            activeImport = work.scope.request
        case .server(.absent), .server(.complete), .server(.expired), .server(.revoked),
             .server(.unavailable), .syncFailed:
            activeImport = nil
        case .server(.denied) where self.progress == .submitting:
            // Admission explicitly refused this request. Status checks for a
            // previously running import may also say denied during a pause.
            activeImport = nil
        default: break
        }
        scope = work.scope
        self.progress = progress
    }

    /// PostgREST checks the session after refreshing the bearer token. The
    /// server derives owner, model route, expiry and budget independently.
    static func call(_ action: Action, scope: Scope, manifest: [String: Any]? = nil) async throws -> State {
        let owner = scope.request.owner
        try Task.checkCancellation()
        guard AccountScope.current == owner else { throw CancellationError() }
        var arguments: [String: Any] = ["p_import_id": scope.request.importID.uuidString.lowercased()]
        let rpc: String
        switch action {
        case .request:
            guard let manifest, scope.supported, !scope.stopping else { throw CancellationError() }
            arguments["p_sources"] = scope.sources
            arguments["p_policy"] = policy
            arguments["p_photo_manifest"] = manifest
            #if WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS
            rpc = "request_campus_anchor_profile"
            #else
            rpc = "request_campus_profile"
            #endif
        case .revoke: rpc = "revoke_campus_profile"
        case .status: rpc = "campus_profile_status"
        }
        let rows = try await PostgREST.callFunction(rpc, arguments: arguments, expectedOwner: owner)
        try Task.checkCancellation()
        guard AccountScope.current == owner else { throw CancellationError() }
        return try State.decode(rows)
    }
}
#endif
