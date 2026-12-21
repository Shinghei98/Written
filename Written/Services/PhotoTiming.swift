#if DEBUG && WRITTEN_PHOTO_TIMING
import Foundation
import UIKit

/// Local timing only. Rows are monotonic microseconds, event, transient ID, numeric value.
/// No asset IDs, file paths, URLs, account fields, locations or response bodies.
enum PhotoTiming {
    #if WRITTEN_PHOTO_SAMPLE
    // A frozen trial reuses the worker's verified 50-photo set. Leave the
    // full-library queue and its completion flags untouched for later.
    static let frozenSample = ProcessInfo.processInfo.arguments.contains("--written-frozen-photo-sample")

    // One device benchmark. Reserve before decoding so a failed transfer,
    // foreground notification or restart cannot silently extend the sample.
    // The regular uploader and TestFlight never use this flag.
    private static let sampleKey = "written.debug.photo-sample-reserved.v1"
    static var sampleRemaining: Int {
        guard !frozenSample, ProcessInfo.processInfo.arguments.contains("--written-photo-sample") else { return 0 }
        return max(0, 50 - UserDefaults.standard.integer(forKey: sampleKey))
    }
    static func reserveSample(_ requested: Int) -> Int {
        // Called only by the serialized uploader, before spawning batch tasks.
        let left = sampleRemaining
        let n = min(left, requested)
        UserDefaults.standard.set(50 - left + n, forKey: sampleKey)
        mark("reserved", 0, n)
        return n
    }
    #endif
    @TaskLocal static var item: Int?
    private static let sink = Sink()
    private static func now() -> UInt64 { DispatchTime.now().uptimeNanoseconds / 1_000 }
    static func nextID() -> Int { sink.allocate() }

    static func mark(_ stage: String, _ id: Int = 0, _ value: Int = 0) {
        sink.record(now(), stage, id, value)
    }

    @discardableResult
    static func start(_ stage: String, _ id: Int = 0) -> UInt64 {
        let t = now()
        sink.record(t, "+" + stage, id, 0)
        return t
    }

    static func end(_ stage: String, _ id: Int = 0, _ start: UInt64) {
        let t = now()
        sink.record(t, "-" + stage, id, Int(t - start))
    }

    static func measure<T>(_ stage: String, _ id: Int = 0, _ body: () throws -> T) rethrows -> T {
        let t = start(stage, id)
        defer { end(stage, id, t) }
        return try body()
    }

    static func measureAsync<T>(_ stage: String, _ id: Int = 0, _ body: () async -> T) async -> T {
        let t = start(stage, id)
        defer { end(stage, id, t) }
        return await body()
    }

    // The same URLSession, per-task delegate, no authentication or redirect overrides.
    final class Probe: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
        let id: Int
        let prefix: String
        init(_ id: Int, _ prefix: String) { self.id = id; self.prefix = prefix; super.init() }
        func urlSession(_ session: URLSession, task: URLSessionTask, didFinishCollecting metrics: URLSessionTaskMetrics) {
            PhotoTiming.metrics(metrics, id: id, prefix: prefix)
        }
        func urlSession(_ session: URLSession, taskIsWaitingForConnectivity task: URLSessionTask) {
            PhotoTiming.mark(prefix + ".waiting", id)
        }
    }

    // Preserve actual transaction boundaries. Durations for TCP and TLS overlap.
    static func metrics(_ metrics: URLSessionTaskMetrics, id: Int, prefix: String) {
        let reference = Date()
        let t = Int(now())
        for tx in metrics.transactionMetrics {
            func phase(_ name: String, _ from: Date?, _ to: Date?) {
                guard let from, let to, to >= from else { return }
                let us = Int(to.timeIntervalSince(from) * 1e6)
                let finish = t + Int(to.timeIntervalSince(reference) * 1e6)
                guard finish >= us else { return }
                sink.record(UInt64(finish - us), "+" + prefix + "." + name, id, 0)
                sink.record(UInt64(finish), "-" + prefix + "." + name, id, us)
            }
            mark(prefix + ".reused", id, tx.isReusedConnection ? 1 : 0)
            mark(prefix + ".cellular", id, tx.isCellular ? 1 : 0)
            mark(prefix + ".bytes", id, Int(tx.countOfRequestBodyBytesSent))
            phase("setup", tx.fetchStartDate, tx.requestStartDate)
            phase("dns", tx.domainLookupStartDate, tx.domainLookupEndDate)
            phase("connect", tx.connectStartDate, tx.connectEndDate)
            phase("tls", tx.secureConnectionStartDate, tx.secureConnectionEndDate)
            phase("send", tx.requestStartDate, tx.requestEndDate)
            phase("wait", tx.requestEndDate, tx.responseStartDate)
            phase("response", tx.responseStartDate, tx.responseEndDate)
        }
    }

    private final class Sink: @unchecked Sendable {
        let lock = NSLock()
        var sequence = 0
        let io = DispatchQueue(label: "written.debug.photo-timing", qos: .utility)
        var buffer = ""
        var file: FileHandle?
        let timer: DispatchSourceTimer
        var observers: [NSObjectProtocol] = []
        var lastPulse = 0
        let origin = PhotoTiming.now()
        func allocate() -> Int { lock.withLock { sequence += 1; return sequence } }

        init() {
            timer = DispatchSource.makeTimerSource(queue: io)
            io.async {
                let url = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
                    .appendingPathComponent("written-photo-timing.csv")
                try? Data().write(to: url, options: .atomic)
                self.file = try? FileHandle(forWritingTo: url)
                self.pulse()
            }
            timer.schedule(deadline: .now() + .seconds(1), repeating: .seconds(1))
            timer.setEventHandler { [weak self] in self?.pulse() }
            timer.resume()
            DispatchQueue.main.async {
                for (name, event) in [(UIApplication.didBecomeActiveNotification, "active"),
                                      (UIApplication.willResignActiveNotification, "inactive"),
                                      (UIApplication.didEnterBackgroundNotification, "background"),
                                      (UIApplication.willEnterForegroundNotification, "foreground"),
                                      (UIApplication.protectedDataWillBecomeUnavailableNotification, "locked")] {
                    self.observers.append(NotificationCenter.default.addObserver(forName: name, object: nil, queue: .main) { _ in
                        PhotoTiming.mark(event)
                        self.io.async { self.flush() }
                    })
                }
            }
        }
        func record(_ t: UInt64, _ stage: String, _ id: Int, _ value: Int) {
            io.async {
                self.buffer += "\(t),\(stage),\(id),\(value)\n"
                if self.buffer.utf8.count >= 32768 { self.flush() }
            }
        }
        func pulse() {
            let t = PhotoTiming.now()
            if t - origin > 7_200_000_000 {
                timer.cancel()
                flush()
                return
            }
            lastPulse += 1
            let n = lastPulse
            buffer += "\(t),pulse,\(n),\(Int(Date().timeIntervalSince1970 * 1e6))\n"
            buffer += "\(t),thermal,\(n),\(ProcessInfo.processInfo.thermalState.rawValue)\n"
            DispatchQueue.main.async {
                PhotoTiming.mark("ui", n, UIApplication.shared.applicationState.rawValue)
            }
            flush()
        }
        func flush() {
            guard !buffer.isEmpty else { return }
            try? file?.write(contentsOf: Data(buffer.utf8))
            buffer.removeAll(keepingCapacity: true)
        }
    }
}
#endif
