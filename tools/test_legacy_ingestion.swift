// swiftc -D DEBUG -D WRITTEN_INTERNAL_RECALL Written/AppConfig.swift Written/Services/SemanticIngestionService.swift tools/test_legacy_ingestion.swift -o /tmp/written-vault && /tmp/written-vault
// Also run without either flag. The test links the actual transport with local
// traps in place of the phone's queue and authentication services.
import Foundation

enum AccountScope {
    static var current: String { fatalError("Looked up an account") }
}
enum SyncService {
    static func hasPendingDisconnect(owner: String) -> Bool { fatalError("Read disconnect state") }
}
enum SemanticSource: String { case youtube }
struct SourceEnvelope: Encodable {
    func encode(to encoder: Encoder) throws { fatalError("Encoded a retired vault request") }
}
enum PendingEnvelopeStore {
    struct Batch {
        let id: String
        let body: Data
    }
    static func stage(_ body: Data, ingestionID: UUID, sequence: Int) { fatalError("Staged a batch") }
    static func load() -> [Batch] { fatalError("Read the old queue") }
    static func clear(_ id: String) { fatalError("Deleted a batch") }
    static func purge() throws { fatalError("Deleted the old queue") }
}
actor SupabaseAuth {
    struct Failure { let message: String }
    static let shared = SupabaseAuth()
    var lastTokenFailure: Failure? { fatalError("Accessed authentication state") }
    func validAccessToken() async -> String? { fatalError("Requested a token") }
}

@main enum LegacyIngestionChecks {
    static func main() async {
        precondition(!AppConfig.semanticIngestionEnabled && AppConfig.semanticIngestionURL == nil)
        precondition(AppConfig.rawArchiveEnabled)
        precondition(AppConfig.semanticIngestionSources == [
            "apple_music", "apple_calendar", "google_calendar", "outlook_calendar", "health",
            "apple_podcasts", "music_library", "location", "user", "youtube"
        ])
        let service = SemanticIngestionService.shared
        let submission = await service.submit([SourceEnvelope()], connector: .youtube, ingestionID: UUID())
        let replay = await service.flush()
        precondition(submission.isEmpty && replay.isEmpty)
        #if DEBUG
        let result = await service.probe()
        precondition(result == "Legacy ingestion is disabled.")
        #endif
        print("PASS legacy ingestion disabled without staging, replay, deletion or token lookup")
    }
}
