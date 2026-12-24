import Foundation
#if WRITTEN_INTERNAL_RECALL
import CoreGraphics
#endif

struct GardenDraw: Hashable {
    enum Entry: Hashable { case reveal, notebook }
    let owner: String
    let importID: UUID
    var entry: Entry = .reveal
}

#if WRITTEN_INTERNAL_RECALL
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
        guard let data else { return nil }
        return try? JSONDecoder().decode(Self.self, from: data)
    }
}

extension GardenDraw {
    var notebookKey: String { PersonalityAnalysis.notebookKey(owner: owner, importID: importID) }
    var paperLayoutKey: String { "written.paper.\(owner).\(importID.uuidString)" }
    var lidLayoutKey: String { "written.lid.\(owner).\(importID.uuidString)" }

    func remember(_ notebook: DrawnNotebook, in defaults: UserDefaults = .standard) {
        if let data = try? JSONEncoder().encode(notebook) { defaults.set(data, forKey: notebookKey) }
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
