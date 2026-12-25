import BackgroundTasks
import UIKit

// **Work that survives the person leaving the app** (owner, 2026-11-29: "the
// connection, particularly those data heavy like photo, needs to be robust
// against user interruption"). Three layers, each covering what the one above
// cannot:
//
// 1. `BackgroundTime` — `beginBackgroundTask`, ~30 seconds after leaving, on
//    every iOS version. Always taken, with its expiration handler.
// 2. `ContinuedWork` — iOS 26's `BGContinuedProcessingTask`: a connection the
//    person started keeps running off screen, with the system's own progress
//    indicator, for as long as iOS allows. It **must report real progress** —
//    a task that looks stalled is expired — so callers report a fraction, and
//    sources with no natural fraction get a heartbeat that only moves while
//    the work is genuinely still running and never claims to finish.
// 3. `BackgroundUploads` — a background `URLSession`: files handed to it are
//    sent by the system while the app is suspended. A user force-quit
//    cancels system transfers. Written reconciles those files on next open.
//
// Sign-in and any provider pages that must render in WebKit need the foreground.
// Amazon hands its authorized order pages to a native reader after sign-in.

/// One `beginBackgroundTask`, ended exactly once — by the work or by expiry.
/// **The expiration handler is not optional**: time running out with none
/// takes the app down.
@MainActor
final class BackgroundTime {
    private var id: UIBackgroundTaskIdentifier = .invalid

    static func begin(_ name: String) -> BackgroundTime {
        let time = BackgroundTime()
        time.id = UIApplication.shared.beginBackgroundTask(withName: name) { [weak time] in
            Task { @MainActor in time?.end() }
        }
        return time
    }

    func end() {
        guard id != .invalid else { return }
        UIApplication.shared.endBackgroundTask(id)
        id = .invalid
    }

    deinit {
        // A handle dropped without `end()` must not leak the assertion.
        let id = self.id
        if id != .invalid { Task { @MainActor in UIApplication.shared.endBackgroundTask(id) } }
    }
}

/// A connection that keeps going off screen (iOS 26+), plus `BackgroundTime`
/// everywhere. An import resumed by iOS can join continued processing when
/// the app next becomes active, without restarting the import.
@MainActor
final class ContinuedWork {
    /// Matches `BGTaskSchedulerPermittedIdentifiers` in `Written-Info.plist`.
    static let identifierPrefix = "com.written.datingapp.connect."

    private let time: BackgroundTime
    private var task: AnyObject?          // BGContinuedProcessingTask, iOS 26+
    private var fraction: Double = 0
    private var heartbeat: Timer?
    private var activationObserver: NSObjectProtocol?
    private var finished = false

    // A granted continued-processing task may do network work after the
    // scene deactivates. Background URLSession transfers submitted at that
    // point can be deferred even when isDiscretionary is false.
    var canTransferDirectly: Bool {
        !finished && (task != nil || UIApplication.shared.applicationState == .active)
    }

    private init(name: String) { time = BackgroundTime.begin(name) }

    /// - Parameters:
    ///   - key: a short, stable name ("photos", "youtube"); a unique suffix is added.
    ///   - reportsProgress: true when the caller will call `report(_:)` with a
    ///     real fraction; false for a heartbeat that creeps toward 90% while the
    ///     work runs — iOS expires a task whose progress never moves.
    ///   - continues: request continued processing once from the foreground.
    ///     False takes the grace time only.
    static func begin(
        _ key: String, title: String, subtitle: String, reportsProgress: Bool = false,
        continues: Bool = true, onExpiration: (@MainActor () -> Void)? = nil
    ) -> ContinuedWork {
        let work = ContinuedWork(name: key)
        if #available(iOS 26.0, *), continues {
            if UIApplication.shared.applicationState == .active {
                work.submit(key: key, title: title, subtitle: subtitle, onExpiration: onExpiration)
            } else {
                #if DEBUG && WRITTEN_PHOTO_TIMING
                if key == "photos" { PhotoTiming.mark("processingDeferred") }
                #endif
                work.activationObserver = NotificationCenter.default.addObserver(
                    forName: UIApplication.didBecomeActiveNotification, object: nil, queue: .main
                ) { [weak work] _ in
                    MainActor.assumeIsolated {
                        guard let work, work.activationObserver != nil,
                              UIApplication.shared.applicationState == .active else { return }
                        work.stopWaitingForActivation()
                        work.submit(key: key, title: title, subtitle: subtitle, onExpiration: onExpiration)
                    }
                }
            }
        }
        if !reportsProgress {
            work.heartbeat = Timer.scheduledTimer(withTimeInterval: 2, repeats: true) { [weak work] _ in
                Task { @MainActor in
                    guard let work, !work.finished else { return }
                    work.report(work.fraction + (0.9 - work.fraction) * 0.04)
                }
            }
        }
        return work
    }

    private func stopWaitingForActivation() {
        guard let activationObserver else { return }
        NotificationCenter.default.removeObserver(activationObserver)
        self.activationObserver = nil
    }

    @available(iOS 26.0, *)
    private func submit(
        key: String, title: String, subtitle: String, onExpiration: (@MainActor () -> Void)?
    ) {
        let id = Self.identifierPrefix + key + "." + UUID().uuidString.prefix(8)
        // Continued-processing handlers may be registered at any time (the
        // only exemption from "before launch finishes").
        // The handler runs on the main queue, so the task is taken and its
        // expiration handler set **before it returns** — the SDK marks a task
        // with no expiration handler "complete and unsuccessful" the moment
        // the system needs the time back (the first version set it a turn
        // later, and iOS showed "Task failed").
        let registered = BGTaskScheduler.shared.register(forTaskWithIdentifier: id, using: .main) { [weak self] task in
            MainActor.assumeIsolated {
                guard let task = task as? BGContinuedProcessingTask else {
                    task.setTaskCompleted(success: false); return
                }
                guard let self, !self.finished else {
                    task.setTaskCompleted(success: true); return
                }
                self.task = task
                #if DEBUG && WRITTEN_PHOTO_TIMING
                if key == "photos" { PhotoTiming.mark("processingGranted") }
                #endif
                task.progress.totalUnitCount = 1000
                task.progress.completedUnitCount = Int64(self.fraction * 1000)
                task.expirationHandler = { [weak self, weak task] in
                    // iOS wants the time back or the user canceled. Callers
                    // that need to stop a read supply their own cleanup.
                    Task { @MainActor in
                        guard let task, self?.task === task else { return }
                        self?.task = nil
                        #if DEBUG && WRITTEN_PHOTO_TIMING
                        if key == "photos" { PhotoTiming.mark("processingExpired") }
                        #endif
                        task.setTaskCompleted(success: false)
                        onExpiration?()
                    }
                }
            }
        }
        guard registered else {
            #if DEBUG && WRITTEN_PHOTO_TIMING
            if key == "photos" { PhotoTiming.mark("processingUnregistered") }
            #endif
            return
        }
        let request = BGContinuedProcessingTaskRequest(identifier: id, title: title, subtitle: subtitle)
        // The work is already running in the app; queueing it to start later
        // would be a second copy.
        request.strategy = .fail
        do {
            try BGTaskScheduler.shared.submit(request)
        } catch {
            // Refused (system busy, or not in the foreground): the grace time
            // still covers the first half-minute.
            #if DEBUG && WRITTEN_PHOTO_TIMING
            if key == "photos" { PhotoTiming.mark("processingRefused", 0, (error as NSError).code) }
            #endif
        }
    }

    /// 0...1 — what share of the work is done.
    func report(_ value: Double, subtitle: String? = nil) {
        fraction = min(max(value, fraction), 1)
        guard #available(iOS 26.0, *), let task = task as? BGContinuedProcessingTask else { return }
        task.progress.completedUnitCount = Int64(fraction * 1000)
        if let subtitle { task.updateTitle(task.title, subtitle: subtitle) }
    }

    func end(success: Bool = true) {
        guard !finished else { return }
        finished = true
        stopWaitingForActivation()
        heartbeat?.invalidate()
        if #available(iOS 26.0, *), let task = task as? BGContinuedProcessingTask {
            if success { task.progress.completedUnitCount = task.progress.totalUnitCount }
            task.expirationHandler = nil
            task.setTaskCompleted(success: success)
        }
        task = nil
        time.end()
    }
}

/// The system-run upload queue. Results arrive through the delegate,
/// waking the app if need be.
final class BackgroundUploads: NSObject, URLSessionDataDelegate {
    static let shared = BackgroundUploads()
    static let identifier = "com.written.datingapp.uploads"

    /// iOS can deliver several wakes for one batch of delegate callbacks.
    /// Each wake has its own acknowledgement.
    @MainActor private var systemCompletions: [() -> Void] = []
    @MainActor private var handoff: (id: UUID, complete: () -> Void)?

    /// Told about each finished upload: (task description, succeeded).
    private var listeners: [(String, Bool) -> Void] = []
    private let lock = NSLock()
    // URLSession can remove a finished task from allTasks before it calls
    // our delegate. Keep ownership through the last receipt write.
    private var outstanding: [Int: (name: String, queue: PhotoTransferQueue)] = [:]

    private lazy var session: URLSession = {
        let configuration = URLSessionConfiguration.background(withIdentifier: Self.identifier)
        configuration.isDiscretionary = false  // Applies when enqueued in the foreground.
        configuration.sessionSendsLaunchEvents = true  // wake the app for results
        configuration.allowsCellularAccess = true
        configuration.httpMaximumConnectionsPerHost = 4
        return URLSession(configuration: configuration, delegate: self, delegateQueue: nil)
    }()

    /// Touch the session so a relaunch reconnects to transfers already in flight.
    func reconnect() { _ = session }

    @MainActor func handleEvents(_ completion: @escaping () -> Void) {
        systemCompletions.append(completion)
        reconnect()
    }

    func onFinish(_ listener: @escaping (String, Bool) -> Void) {
        lock.lock(); listeners.append(listener); lock.unlock()
    }

    /// Adopt surviving tasks once when a producer attaches to the session.
    func inFlight(tracking queue: PhotoTransferQueue? = nil, prefix: String = "") async -> Set<String> {
        let tasks = await session.allTasks
        return lock.withLock {
            var names = Set<String>()
            for (id, item) in outstanding where item.name.hasPrefix(prefix) {
                names.insert(item.name)
                if let queue { outstanding[id] = (item.name, queue) }
            }
            for task in tasks where task.state == .running || task.state == .suspended {
                guard let name = task.taskDescription, name.hasPrefix(prefix) else { continue }
                names.insert(name)
                if let queue { outstanding[task.taskIdentifier] = (name, queue) }
            }
            return names
        }
    }

    func count(in queue: PhotoTransferQueue) -> Int {
        lock.withLock { outstanding.values.reduce(0) { $0 + ($1.queue === queue ? 1 : 0) } }
    }

    /// Disconnect can abandon a retired folder immediately. A later connection
    /// has distinct task prefixes, even when it uploads the same photos.
    func cancelUploads(withPrefixes prefixes: [String]) async {
        for task in await session.allTasks {
            if let name = task.taskDescription, prefixes.contains(where: name.hasPrefix) {
                task.cancel()
            }
        }
    }

    /// Leave valid transfers running across wakes. Withdraw stale legacy
    /// tasks before adopting the remaining transfers.
    func stopStaleUploads(withPrefixes prefixes: [String], keeping current: Set<String>) async -> Bool {
        let deadline = ContinuousClock.now + .seconds(20)
        while true {
            let pending = await session.allTasks.filter { task in
                guard task.state != .completed, let description = task.taskDescription else { return false }
                return !current.contains(description) && prefixes.contains(where: description.hasPrefix)
            }
            guard !pending.isEmpty else { return true }
            for task in pending where task.countOfBytesSent == 0 || task.state == .suspended { task.cancel() }
            guard ContinuousClock.now < deadline, !Task.isCancelled else { return false }
            try? await Task.sleep(for: .milliseconds(250))
        }
    }

    /// Queue `file` for upload. `description` identifies it to listeners.
    func enqueue(_ request: URLRequest, file: URL, description: String, queue: PhotoTransferQueue) {
        let task = session.uploadTask(with: request, fromFile: file)
        task.taskDescription = description
        lock.withLock { outstanding[task.taskIdentifier] = (description, queue) }
        #if DEBUG && WRITTEN_PHOTO_TIMING
        if Self.isPhotoUpload(description) {
            PhotoTiming.mark("bg.enqueue", -task.taskIdentifier, description.hasPrefix("library-manifest|") ? 1 : 0)
        }
        #endif
        task.resume()
    }

    #if DEBUG && WRITTEN_PHOTO_TIMING
    private static func isPhotoUpload(_ description: String) -> Bool {
        description.hasPrefix("library-photos|") || description.hasPrefix("library-manifest|")
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didFinishCollecting metrics: URLSessionTaskMetrics) {
        guard let description = task.taskDescription, Self.isPhotoUpload(description) else { return }
        PhotoTiming.metrics(metrics, id: -task.taskIdentifier, prefix: "bg")
    }
    #endif

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        let status = (task.response as? HTTPURLResponse)?.statusCode ?? 0
        let ok = error == nil && (200..<300).contains(status)
        let description = task.taskDescription
        let taskID = task.taskIdentifier
        func finish(_ confirmed: Bool) {
            if let description {
                let current = lock.withLock { listeners }
                for listener in current { listener(description, confirmed) }
            }
            // Failed transfers also release their slots. Their staged files
            // stay on disk for the next pass.
            let item = lock.withLock { outstanding.removeValue(forKey: taskID) }
            item?.queue.changed()
        }
        guard let description else { finish(false); return }
        #if DEBUG && WRITTEN_PHOTO_TIMING
        if Self.isPhotoUpload(description) {
            let result = error.map { error in
                let code = (error as NSError).code
                return code < 0 ? code : -max(1, code)
            } ?? status
            PhotoTiming.mark("bg.complete", -task.taskIdentifier, result)
        }
        #endif
        if error == nil, PhotoObject.isConflict(status), description.hasPrefix("library-photos|"),
           let request = task.originalRequest {
            Task { finish(await LibraryPhotoUploader.matchesStoredCopy(request, description: description)) }
        } else {
            finish(ok)
        }
    }

    func urlSessionDidFinishEvents(forBackgroundURLSession session: URLSession) {
        DispatchQueue.main.async {
            let completions = self.systemCompletions
            guard !completions.isEmpty else { return }
            self.systemCompletions.removeAll()
            self.finishHandoff()
            // iOS can suspend us immediately after acknowledgement. Give
            // the producer time to hand back a batch, never wait on the
            // network, a slow iCloud read or geocoding indefinitely.
            let id = UUID()
            self.handoff = (id, { completions.forEach { $0() } })
            guard LibraryPhotoUploader.resumeIfOwed() else { self.finishHandoff(); return }
            DispatchQueue.main.asyncAfter(deadline: .now() + 8) {
                if self.handoff?.id == id { self.finishHandoff() }
            }
        }
    }

    @MainActor func finishHandoff() {
        let completion = handoff?.complete
        handoff = nil
        completion?()
    }
}
