import Foundation

/// What one connected modality contributes to the tree's shape.
struct ModalityMetrics: Equatable {
    /// How many records the modality yielded. Drives branch length and thickness.
    let volume: Int

    /// 0…1. How varied that footprint is — one artist on repeat is near 0, a
    /// wide spread of artists and genres approaches 1. Drives how much the
    /// branch sub-divides and fans out.
    let diversity: Double

    /// 0…1. The largest single cluster's share of the footprint. Drives how far
    /// the branch leans, so a narrow taste literally bends the tree.
    let dominantShare: Double

    static let none = ModalityMetrics(volume: 0, diversity: 0, dominantShare: 1)
}

/// Everything the tree's geometry is derived from. Pure data: no SwiftUI, no
/// records, nothing to mock when previewing shapes.
struct TreeState: Equatable {
    /// Only modalities the user has actually connected appear here.
    var branches: [Modality: ModalityMetrics]

    init(branches: [Modality: ModalityMetrics] = [:]) {
        self.branches = branches
    }

    static let empty = TreeState()

    /// Nothing connected yet — renders as the two-leaf shoot.
    var isSeedling: Bool { branches.isEmpty }

    /// Existing branches follow the current unlock order, even when a
    /// returning user connected them in an earlier version of the app.
    var connectedModalities: [Modality] {
        Modality.allCases.filter { branches[$0] != nil }
    }

    /// Restored branches can expose extra badges before the user reaches
    /// Lifestyle. Keep a previously connected Interests branch accessible.
    func canOpen(_ modality: Modality) -> Bool {
        switch modality {
        case .music: return branches[.lifestyle] != nil || branches[.music] != nil
        case .personality:
            #if WRITTEN_CAMPUS_STUDENT
            // A student can contribute just a written reply. Server admission
            // still requires an invitation and consent for the exact sources.
            return true
            #else
            return Modality.offered.allSatisfy { branches[$0] != nil }
                && (branches[.games] != nil || branches[.pets] != nil)
            #endif
        default: return true
        }
    }

    // Personality grows at the tip of the sapling. It never adds a shoot
    // or counts towards reaching the sapling in a partial restore.
    var plant: TreeState {
        var state = self
        state.branches.removeValue(forKey: .personality)
        return state
    }

    var nextModality: Modality? {
        if let branch = Modality.offered.first(where: { branches[$0] == nil }) { return branch }
        return canOpen(.personality) && branches[.personality] == nil ? .personality : nil
    }

    /// Average diversity across connected branches, for the trunk's own vigour.
    var overallDiversity: Double {
        guard !branches.isEmpty else { return 0 }
        return branches.values.map(\.diversity).reduce(0, +) / Double(branches.count)
    }
}
