#if WRITTEN_CAMPUS_PROFILE && !WRITTEN_INTERNAL_RECALL
#error("Campus profiles require the internal Written build.")
#endif

#if WRITTEN_INTERNAL_RECALL && WRITTEN_CAMPUS_PROFILE
import Foundation

/// A source connection or a restored Personality reply is never an authorization.
/// Only the accepted US policy and the exact connected sources go to admission.
struct CampusProfile {
    static let policy = "campus-profile-us-v1"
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

        var supported: Bool { Set(sources).isSubset(of: CampusProfile.supported) }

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
        return approval == work.scope ? .request : .status
    }

    mutating func show(_ progress: Progress, for work: Work) {
        guard generation == work.generation else { return }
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
            rpc = "request_campus_profile"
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
