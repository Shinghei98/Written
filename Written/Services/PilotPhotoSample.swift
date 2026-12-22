import Foundation

/// Select positions from across the visible timeline, with an identifier tie-break for bursts.
enum PilotPhotoSample {
    static let policy = "visible-timeline-500-v1"
    static let limit = 500

    struct Asset {
        let id: String
        let created: Date?
        let hidden: Bool
    }

    static func indices(_ assets: [Asset]) -> [Int] {
        let hidden = Set(assets.lazy.filter(\.hidden).map(\.id))
        var seen = Set<String>()
        let ordered = assets.indices.filter { !hidden.contains(assets[$0].id) && seen.insert(assets[$0].id).inserted }
            .sorted { a, b in
                let left = assets[a].created ?? .distantPast
                let right = assets[b].created ?? .distantPast
                return left == right ? assets[a].id < assets[b].id : left < right
            }
        guard ordered.count > limit else { return ordered }
        return (0..<limit).map { ordered[$0 * (ordered.count - 1) / (limit - 1)] }
    }
}
