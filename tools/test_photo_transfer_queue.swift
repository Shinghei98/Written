// swiftc Written/Services/PhotoTransferQueue.swift tools/test_photo_transfer_queue.swift -o /tmp/photo-queue
import Foundation

@main
enum PhotoTransferQueueTests {
    static let total = 5_001

    /// The consumer owns the pending files while the producer is suspended.
    /// Give the producer every wake together, as iOS can do on a relaunch.
    private actor Transfers {
        private var pending: [Int]
        private var received: Set<Int> = []
        private var peak: Int
        private let events = AsyncStream<Int>.makeStream()

        init(recovered: Int) {
            pending = Array(0..<recovered)
            peak = recovered
        }

        func count() -> Int {
            events.continuation.yield(pending.count)
            return pending.count
        }

        func enqueue(_ indices: Range<Int>) {
            pending.append(contentsOf: indices)
            peak = max(peak, pending.count)
            precondition(peak <= 128)
        }

        func drain(_ queue: PhotoTransferQueue) async {
            for await count in events.stream {
                // A partial tail can still fit when fewer than 64 slots are free.
                guard count == 128 || received.count + pending.count == total else { continue }
                for id in pending { precondition(received.insert(id).inserted) }
                pending.removeAll()
                queue.changed()
                if received.count == total { break }
            }
            precondition(peak == 128 && received == Set(0..<total))
        }
    }

    static func main() async {
        for recovered in [0, 64, 128] {
            let queue = PhotoTransferQueue()
            let session = Transfers(recovered: recovered)
            async let consumer: Void = session.drain(queue)
            for start in stride(from: recovered, to: total, by: PhotoTransferQueue.window) {
                let batch = start..<min(start + PhotoTransferQueue.window, total)
                let ready = await queue.waitForRoom(batch.count) { await session.count() }
                precondition(ready)
                await session.enqueue(batch)
            }
            let empty = await queue.waitForRoom(PhotoTransferQueue.capacity) { await session.count() }
            precondition(empty)
            await consumer
        }

        // A receipt arrives inside the occupancy read, before next() starts.
        let queue = PhotoTransferQueue()
        var checks = 0
        let room = await queue.waitForRoom(64) {
            checks += 1
            if checks == 1 {
                for _ in 0..<64 { queue.changed() }
                return 128
            }
            return 64
        }
        precondition(room && checks == 2)

        // Disconnect must interrupt a full, offline queue without a callback.
        let waiting = AsyncStream<Void>.makeStream()
        let producer = Task {
            await queue.waitForRoom(52) {
                waiting.continuation.yield(())
                return 77
            }
        }
        for await _ in waiting.stream { break }
        producer.cancel()
        let continued = await producer.value
        precondition(!continued)
        print("\(total) unique uploads passed from 0, 64 and 128 recovered tasks. Wake races and cancellation passed.")
    }
}
