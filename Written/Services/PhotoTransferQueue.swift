import Foundation

/// One producer per import. iOS owns the transfers and is the source of
/// truth for occupancy, including tasks recovered after a process relaunch.
/// Keep a single pending signal so a completion between checking the count
/// and suspending the producer cannot be lost.
final class PhotoTransferQueue: Sendable {
    static let capacity = 128
    static let window = 64

    private let changes = AsyncStream<Void>.makeStream(bufferingPolicy: .bufferingNewest(1))

    func changed() { changes.continuation.yield(()) }

    /// Reserving a window covers the worst case where every foreground
    /// request needs to be handed to iOS. A full-capacity reservation waits
    /// for the last receipt before finalizing the inventory.
    func waitForRoom(_ count: Int, occupied: () async -> Int) async -> Bool {
        precondition((1...Self.capacity).contains(count))
        var iterator = changes.stream.makeAsyncIterator()
        while !Task.isCancelled {
            if await occupied() <= Self.capacity - count { return !Task.isCancelled }
            guard await iterator.next() != nil else { break }
        }
        return false
    }
}
