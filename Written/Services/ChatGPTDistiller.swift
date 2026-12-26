import Foundation

#if WRITTEN_INTERNAL_RECALL
/// A source can finish reading on the phone while its summary is still uploading.
/// Track each upload independently, even when two belong to the same source.
struct PersonalityImportWindow {
    enum UploadState { case ready, transferring, blocked }

    struct Request: Equatable {
        let owner: String
        let importID: UUID
        let revision: UUID
    }

    private var uploads: Set<UUID> = []
    private var latestUpload: [String: UUID] = [:]
    private(set) var revision = UUID()

    var hasUploads: Bool { !uploads.isEmpty }

    // Only for devices unable to save a checkpoint. Keep source names,
    // never records, so a restart cannot silently skip the failed upload.
    static var unstagedSources: Set<String> {
        get { Set(UserDefaults.standard.stringArray(forKey: AccountScope.key("written.unstaged")) ?? []) }
        set {
            let key = AccountScope.key("written.unstaged")
            if newValue.isEmpty { UserDefaults.standard.removeObject(forKey: key) }
            else { UserDefaults.standard.set(Array(newValue), forKey: key) }
        }
    }

    mutating func connected() {
        revision = UUID()
    }

    mutating func beginUpload(source: String) -> UUID {
        let ticket = UUID()
        uploads.insert(ticket)
        latestUpload[source] = ticket
        return ticket
    }

    /// A failed older batch must not replace a newer successful summary.
    @discardableResult
    mutating func finishUpload(_ ticket: UUID, source: String) -> Bool {
        guard uploads.remove(ticket) != nil, latestUpload[source] == ticket else { return false }
        latestUpload.removeValue(forKey: source)
        return true
    }

    func request(owner: String, report: PersonalityAnalysis?, busy: Bool) -> Request? {
        guard !busy, !hasUploads, let report, !report.completed else { return nil }
        return Request(owner: owner, importID: report.importID, revision: revision)
    }
}
#endif

extension PersonalityProvider {
    var newChatURL: URL {
        switch self {
        case .chatGPT: return URL(string: "https://chatgpt.com/")!
        case .claude: return URL(string: "https://claude.ai/new")!
        case .gemini: return URL(string: "https://gemini.google.com/app")!
        }
    }

    /// iOS app links only. The website fallback opens a blank chat instead.
    var draftURL: URL {
        var link = URLComponents(url: newChatURL, resolvingAgainstBaseURL: false)!
        let field = self == .gemini ? "prompt" : "q"
        link.queryItems = [URLQueryItem(name: field, value: ChatGPTImport.prompt)]
        return link.url!
    }
}

enum StoryPhase: Int, Codable {
    case gathering = 1, reading, understanding, consolidating

    var title: String {
        switch self {
        case .gathering: "Gathering Stories..."
        case .reading: "Reading Stories..."
        case .understanding: "Understanding Stories..."
        case .consolidating: "Consolidating..."
        }
    }

    var subtitle: String {
        switch self {
        case .gathering: "Percolating"
        case .reading: "Osmosing"
        case .understanding: "Photosynthesizing"
        case .consolidating: "Writing your next chapter"
        }
    }
}

/// Keep the last confirmed stop across foreground changes and app launches.
/// A different evidence revision is a new run, even for the same report.
struct StoryCheckpoint: Codable, Equatable {
    let owner: String
    let importID: UUID
    let revision: String
    let phase: StoryPhase

    func advances(_ previous: Self?) -> Bool {
        guard let previous, owner == previous.owner, importID == previous.importID,
              revision == previous.revision else { return true }
        return phase.rawValue > previous.phase.rawValue
    }

    static func cached() -> Self? {
        guard let data = UserDefaults.standard.data(forKey: AccountScope.key("written.storyCheckpoint")) else { return nil }
        return try? JSONDecoder().decode(Self.self, from: data)
    }

    static func cache(_ value: Self?) {
        let key = AccountScope.key("written.storyCheckpoint")
        if let value, value.owner == AccountScope.current {
            UserDefaults.standard.set(try? JSONEncoder().encode(value), forKey: key)
        } else {
            UserDefaults.standard.removeObject(forKey: key)
        }
    }
}

/// Only the provider, correlation ID and completion state belong in the receipt.
/// The private response stays out of the public profile, rankings and highlights.
struct PersonalityAnalysis: Codable, Equatable, Sendable {
    let importID: UUID
    let completed: Bool
    let provider: PersonalityProvider

    init(importID: UUID, completed: Bool, provider: PersonalityProvider = .chatGPT) {
        self.importID = importID
        self.completed = completed
        self.provider = provider
    }

    init(from decoder: Decoder) throws {
        let values = try decoder.container(keyedBy: CodingKeys.self)
        importID = try values.decode(UUID.self, forKey: .importID)
        completed = try values.decode(Bool.self, forKey: .completed)
        // The first V4 clients only offered ChatGPT.
        provider = try values.decodeIfPresent(PersonalityProvider.self, forKey: .provider) ?? .chatGPT
    }

    private static var cacheKey: String { AccountScope.key("written.personality.v4") }

    static func cached() -> Self? {
        guard let bytes = UserDefaults.standard.data(forKey: cacheKey) else { return nil }
        return try? JSONDecoder().decode(Self.self, from: bytes)
    }

    /// A saved receipt identifies a report, but its sources or the worker
    /// version can change while the app is closed. An idempotent request
    /// validates both before a fresh receipt read opens the deck.
    var restored: Self {
        #if WRITTEN_INTERNAL_RECALL
        if UUID(uuidString: AccountScope.current) != nil {
            return Self(importID: importID, completed: false, provider: provider)
        }
        #endif
        return self
    }

    static func cache(_ value: Self?) {
        #if WRITTEN_INTERNAL_RECALL
        // Includes sign-out, disconnect, account deletion and report replacement.
        if let old = cached(), old.importID != value?.importID {
            PendingPersonalityAnswers(owner: AccountScope.current, importID: old.importID).clear()
            UserDefaults.standard.removeObject(forKey: notebookKey(owner: AccountScope.current, importID: old.importID))
            bloomedImportID = nil
            openedImportID = nil
        }
        #endif
        if let value {
            UserDefaults.standard.set(try? JSONEncoder().encode(value), forKey: cacheKey)
        } else {
            UserDefaults.standard.removeObject(forKey: cacheKey)
        }
    }

    #if WRITTEN_INTERNAL_RECALL
    static func notebookKey(owner: String, importID: UUID) -> String {
        "written.drawnNotebook.\(owner).\(importID.uuidString)"
    }

    // A short final report can bloom without ever presenting a deck, so the
    // bloom alone cannot authorize a short round after the next launch.
    static var openedImportID: UUID? {
        get {
            UserDefaults.standard.string(forKey: AccountScope.key("written.deck.opened"))
                .flatMap(UUID.init(uuidString:))
        }
        set {
            UserDefaults.standard.set(newValue?.uuidString, forKey: AccountScope.key("written.deck.opened"))
        }
    }

    /// The garden blooms after review. Store no questions or answers here.
    static var bloomedImportID: UUID? {
        get {
            UserDefaults.standard.string(forKey: AccountScope.key("written.rose.bloom"))
                .flatMap(UUID.init(uuidString:))
        }
        set {
            UserDefaults.standard.set(newValue?.uuidString, forKey: AccountScope.key("written.rose.bloom"))
        }
    }

    // The matching receipt commits with the final deck. Until then there
    // is no list to read, even if the source investigations are complete.
    func canReview(owner: String, tree: TreeState) -> Bool {
        completed && UUID(uuidString: owner) != nil && tree.canOpen(.personality)
    }

    /// A flower that opened on this phone belongs to its report, even while the deck is revalidating.
    func hasOpenedFlower(owner: String, review: PersonalityReviewSession) -> Bool {
        if UUID(uuidString: owner) != nil {
            return review.hasBloomed(owner: owner, importID: importID)
        }
        #if DEBUG && targetEnvironment(simulator)
        if DebugLaunch.personalityFixture == "first-review" {
            return review.hasBloomed(owner: owner, importID: importID)
        }
        #endif
        return completed
    }
    #endif

    /// A new import and its predecessor's receipt can coexist in the summary.
    /// Check both rows from the same read, including when restoring on another phone.
    static func resolve(_ rows: [DistilledRecord]) -> Self? {
        let current = rows.filter {
            $0.source == ChatGPTDistiller.source && $0.itemID == "current" && !$0.isRemovedByUser
        }
        let inputs = current.filter { $0.dataType == "personality_v4" }
        guard inputs.count == 1,
              let provider = PersonalityProvider(rawValue: inputs[0].extraValue("provider") ?? "chatgpt"),
              let key = inputs[0].extraValue("import_id"), let id = UUID(uuidString: key) else { return nil }
        let receipts = current.filter { $0.dataType == "personality_result" }
        let done = receipts.count == 1 && receipts[0].extraValue("import_id") == key
            && (receipts[0].extraValue("provider") ?? "chatgpt") == provider.rawValue
            && validFingerprint(receipts[0].extraValue("prediction_sha256"))
        return Self(importID: id, completed: done, provider: provider)
    }

    private static func validFingerprint(_ digest: String?) -> Bool {
        guard let digest, digest.utf8.count == 64 else { return false }
        return digest.utf8.allSatisfy { (48...57).contains($0) || (97...102).contains($0) }
    }
}

enum ChatGPTDistiller {
    // Keep the original storage key so every provider replaces the same current
    // reply. The provider identifies the app in the UI and in evidence exports.
    static let source = "chatgpt"

    enum Failure: LocalizedError {
        case accountChanged, save
        var errorDescription: String? {
            switch self {
            case .accountChanged: return "Please reopen Personality in your signed-in account."
            case .save: return "Written couldn’t save the reply. Check your connection and try again."
            }
        }
    }

    // One replaceable input, so a shorter second response cannot inherit old evidence.
    static func record(_ document: ChatGPTImport.Document, id: UUID, provider: PersonalityProvider) -> DistilledRecord {
        var metadata = "import_id=\(id.uuidString.lowercased());provider=\(provider.rawValue)"
        if document.isAIReport { metadata += ";format=ai_report_v1" }
        return DistilledRecord(source: source, dataType: "personality_v4", itemID: "current",
                               name: provider.name, creator: "", detail: document.jsonLines,
                               extra: metadata, collectedAt: Date())
    }
}
