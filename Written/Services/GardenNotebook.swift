import Foundation
#if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
import CoreGraphics
#endif

struct GardenDraw: Hashable {
    enum Entry: Hashable { case reveal, notebook }
    let owner: String
    let importID: UUID
    var entry: Entry = .reveal

    #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
    private let revision: String

    init(owner: String, importID: UUID, entry: Entry = .reveal, in defaults: UserDefaults = .standard) {
        self.owner = owner
        self.importID = importID
        self.entry = entry
        let key = PersonalityAnalysis.notebookKey(owner: owner, importID: importID)
        revision = NotebookCache.read(defaults.data(forKey: key)).revision
    }
    #endif
}

#if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
enum DrawnNotebook: Codable {
    case page(GardenReading)
    case toon(GardenIdentity)

    var identity: GardenIdentity {
        switch self {
        case .page(let reading): reading.identity
        case .toon(let identity): identity
        }
    }

    static func decode(_ data: Data?) -> Self? {
        NotebookCache.read(data).notebook
    }
}

/// The revision shares the notebook's owner, import and disconnect lifetime.
private struct NotebookCache: Codable {
    var revision: String
    var notebook: DrawnNotebook?

    static func read(_ data: Data?) -> Self {
        guard let data else { return Self(revision: "") }
        let decoder = JSONDecoder()
        if let cache = try? decoder.decode(Self.self, from: data) { return cache }
        // Earlier builds stored the drawing directly.
        return Self(revision: "", notebook: try? decoder.decode(DrawnNotebook.self, from: data))
    }
}

extension GardenReading {
    /// The profile can change on another device without an analysis revision.
    /// A cached label alone cannot establish the current city or its country.
    mutating func clearOrigin() {
        originStamp = nil
        inferredOrigin = nil
        originArtwork = nil
        originVersion = nil
    }

    mutating func refreshOrigin(from page: ClaimReviewPage, declared: String? = nil) {
        clearOrigin()
        guard page.ready, !page.unavailable else { return }
        originStamp = GardenOriginStamp.confirmed(on: page, declared: declared)
        if originStamp == nil, page.originSource == .inferred || page.originSource == nil, let city = page.originCity {
            inferredOrigin = GardenOriginStamp.resolve(page.items, declared: declared, inferred: city)
        }
        if let stamp = originStamp ?? inferredOrigin {
            originArtwork = GardenOriginArtwork(stamp: stamp, page: page)
        }
        // A replacement review may withdraw a guess or deliver the finished print.
        // Only the confirmed label can be serialized. Recheck artwork on each open.
        originVersion = inferredOrigin == nil && originArtwork == nil ? GardenOriginStamp.version : nil
    }

    /// Compute the track inventory only when an opened notebook needs this slot.
    mutating func refreshMusic(from page: ClaimReviewPage, version: Int,
                               select: () -> (word: String?, awaitingRecords: Bool)) {
        guard musicVersion != version, page.ready, !page.unavailable else { return }
        let selection = select()
        // Explicit genre declarations can still succeed with no local tracks.
        guard selection.word != nil || !selection.awaitingRecords else { return }
        musicStickerWord = selection.word
        musicVersion = version
    }
}

extension GardenDraw {
    var notebookKey: String { PersonalityAnalysis.notebookKey(owner: owner, importID: importID) }
    var paperLayoutKey: String { "written.paper.\(owner).\(importID.uuidString)" }
    var lidLayoutKey: String { "written.lid.\(owner).\(importID.uuidString)" }

    func remember(_ notebook: DrawnNotebook, in defaults: UserDefaults = .standard) {
        // An old reveal can finish its animation after the next receipt arrives.
        guard NotebookCache.read(defaults.data(forKey: notebookKey)).revision == revision else { return }
        save(NotebookCache(revision: revision, notebook: notebook), in: defaults)
    }

    private func save(_ cache: NotebookCache, in defaults: UserDefaults) {
        if let data = try? JSONEncoder().encode(cache) { defaults.set(data, forKey: notebookKey) }
    }

    func refreshAfterAnalysis(revision: String, in defaults: UserDefaults = .standard) {
        var cache = NotebookCache.read(defaults.data(forKey: notebookKey))
        guard !revision.isEmpty, cache.revision != revision else { return }
        cache.revision = revision
        if case .page(var reading) = cache.notebook {
            reading.originVersion = nil
            reading.hobbyWord = nil
            reading.hobbyVersion = nil
            // Keep the previous word until the phone can recheck the new library.
            reading.musicVersion = nil
            cache.notebook = .page(reading)
        }
        save(cache, in: defaults)
    }

    func restore(in defaults: UserDefaults = .standard) -> DrawnNotebook? {
        if let saved = DrawnNotebook.decode(defaults.data(forKey: notebookKey)) { return saved }
        // Earlier builds only recorded which Toon was on the page when that sticker was moved.
        let positions = [paperLayoutKey, lidLayoutKey].compactMap { key -> [String: CGPoint]? in
            guard let data = defaults.data(forKey: key) else { return nil }
            return try? JSONDecoder().decode([String: CGPoint].self, from: data)
        }
        let found = GardenIdentity.allCases.filter { toon in positions.contains { $0[toon.title] != nil } }
        guard found.count == 1, let identity = found.first else { return nil }
        let notebook = DrawnNotebook.toon(identity)
        remember(notebook, in: defaults)
        return notebook
    }

    func refreshAfterFeedback(in defaults: UserDefaults = .standard) {
        if case .page(let reading) = DrawnNotebook.decode(defaults.data(forKey: notebookKey)) {
            remember(.toon(reading.identity), in: defaults)
        }
    }
}
#endif
