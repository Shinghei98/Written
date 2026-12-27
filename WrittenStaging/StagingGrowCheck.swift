#if WRITTEN_STAGING && DEBUG
/// The permission sheet can finish while the app is still inactive. Only
/// consume an armed check on a later transition all the way to background.
enum StagingGrowCheck {
    case idle, requesting, waitingForActive, armed, simulating, sending

    mutating func permission(granted: Bool, active: Bool) {
        guard self == .requesting else { return }
        self = granted ? (active ? .armed : .waitingForActive) : .idle
    }

    mutating func becameActive() {
        if self == .waitingForActive { self = .armed }
        if self == .simulating { self = .idle }
    }

    mutating func takeBackgroundEvent(simulateWork: Bool = false) -> Bool {
        guard self == .armed else { return false }
        self = simulateWork ? .simulating : .sending
        return true
    }

    mutating func finishSample(stillAway: Bool) -> Bool {
        guard self == .simulating else { return false }
        self = stillAway ? .sending : .idle
        return stillAway
    }

    static func musicSample() -> GrowCompletion? {
        GrowCompletion.connection(source: "apple_music", status: .done(count: 1),
                                  tree: TreeState(branches: [.media: ModalityMetrics.none]))
    }
}
#endif
