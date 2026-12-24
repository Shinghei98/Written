import CoreLocation
import CryptoKit
import Photos
import UIKit

/// Upload one row per visible, accessible still image in the selected inventory.
/// A row identifies one asset, not a subject or an outing. Even when JPEG
/// bytes match, separate actions, dates and places remain in the inventory.
/// Rendering and uploads are bounded independently of the size of the roll.
enum LibraryPhotoUploader {
    private static let bucket = "library-photos"
    private static let edge: CGFloat = 1024

    // The network can be waiting for acknowledgments while PhotoKit prepares
    // the next images. Keep the count of full-size decoded images small.
    private static let uploadWidth = 16
    private static let foreground: URLSession = {
        let configuration = URLSessionConfiguration.default
        configuration.httpMaximumConnectionsPerHost = uploadWidth
        configuration.urlCache = nil
        return URLSession(configuration: configuration)
    }()

    private actor RenderSlots {
        private var free = 4
        private var waiting: [CheckedContinuation<Void, Never>] = []

        func render(_ asset: PHAsset) async -> Data? {
            if free > 0 {
                free -= 1
            } else {
                await withCheckedContinuation { waiting.append($0) }
            }
            defer {
                if waiting.isEmpty { free += 1 }
                else { waiting.removeFirst().resume() }
            }
            guard !Task.isCancelled else { return nil }
            return await LibraryPhotoUploader.jpeg(asset)
        }
    }

    private static func uploadedKey(_ owner: String) -> String { "library-photos-uploaded.\(owner)" }
    private static func rootKey(_ owner: String) -> String { "library-manifest-digest.\(owner)" }
    private static func generationKey(_ owner: String) -> String { "library-photo-generation.\(owner)" }
    private static func visionKey(_ owner: String) -> String { "library-vision-owed.\(owner)" }

    private static func currentScope(owner: String) -> Bool {
        guard let generation = UserDefaults.standard.string(forKey: generationKey(owner)) else { return false }
        #if WRITTEN_INTERNAL_RECALL
        return generation.hasPrefix(PilotPhotoSample.policy + ":")
        #else
        return UUID(uuidString: generation) != nil
        #endif
    }

    /// A connected account from an older build needs a new inventory, even
    /// when the previous library upload completed.
    static func needsInventory(owner: String) -> Bool {
        #if DEBUG && WRITTEN_PHOTO_TIMING
        if PhotoTiming.frozenSample { return false }
        #endif
        let defaults = UserDefaults.standard
        let didImportHere = defaults.string(forKey: generationKey(owner)) != nil
            || defaults.object(forKey: uploadedKey(owner)) != nil
        return defaults.bool(forKey: visionKey(owner)) || (didImportHere && !currentScope(owner: owner))
    }

    static func finishVision(owner: String) {
        UserDefaults.standard.removeObject(forKey: visionKey(owner))
    }

    private static func owedKey(_ owner: String) -> String { "library-photos-owed.\(owner)" }
    #if WRITTEN_INTERNAL_RECALL
    private static func pendingLibraryKey(_ owner: String) -> String { "library-photos-pending.\(owner)" }
    private static func manifestKey(_ key: String) -> String { "library-final-manifest.\(key)" }

    static func hasPendingPhotos(owner: String) -> Bool {
        let defaults = UserDefaults.standard
        return defaults.object(forKey: pendingLibraryKey(owner)) as? Bool
            ?? defaults.bool(forKey: owedKey(owner))
    }

    /// PhotosStatus covers local labels only. Wait for the JPEGs and the
    /// final inventory as well. Optional future place lookups are independent.
    static func finishUploads(owner: String) async -> PersonalityImportWindow.UploadState {
        let key = uploadedKey(owner)
        guard !Task.isCancelled, AccountScope.current == owner else { return .blocked }
        if await gate.busy(owner: owner) { return .transferring }
        let queued = await BackgroundUploads.shared.inFlight()
        if queued.contains(where: {
            $0.hasPrefix("library-photos|\(key)|") || $0.hasPrefix("library-manifest|\(key)|")
        }) { return .transferring }
        #if DEBUG && WRITTEN_PHOTO_TIMING
        if PhotoTiming.frozenSample { return !Task.isCancelled && AccountScope.current == owner ? .ready : .blocked }
        #endif
        let defaults = UserDefaults.standard
        let pending = hasPendingPhotos(owner: owner)
        guard pending || defaults.string(forKey: manifestKey(key)) != nil else { return .ready }
        guard !Task.isCancelled, AccountScope.current == owner else { return .blocked }
        // A background transfer may have completed since the last inventory
        // was written, or failed while the phone was away. Reconcile it.
        defaults.set(true, forKey: owedKey(owner))
        let scheduled = resumeIfOwed()
        return scheduled && PhotosDistiller.hasAccess ? .transferring : .blocked
    }
    #endif

    private actor Gate {
        private var running: (owner: String, task: Task<Void, Never>)?
        private var erasing: Set<String> = []

        func busy(owner: String) -> Bool { running?.owner == owner || erasing.contains(owner) }

        func run(owner: String) async {
            #if DEBUG && WRITTEN_PHOTO_TIMING
            if PhotoTiming.frozenSample { return }
            #endif
            #if DEBUG && WRITTEN_PHOTO_TIMING && WRITTEN_PHOTO_SAMPLE
            guard PhotoTiming.sampleRemaining > 0 else { return }
            #endif
            guard running == nil, !erasing.contains(owner),
                  UserDefaults.standard.object(forKey: owedKey(owner)) as? Bool != false else { return }
            // A new import can supersede a pass while iCloud is delivering
            // an asset. Complete the latest inventory before declaring idle.
            repeat {
                let generation = UserDefaults.standard.string(forKey: generationKey(owner))
                let task = Task { await uploadIfEligible(owner: owner) }
                running = (owner, task)
                await task.value
                running = nil
                if generation == UserDefaults.standard.string(forKey: generationKey(owner)) { break }
            } while !erasing.contains(owner) && AccountScope.current == owner
        }

        func stopForErasure(owner: String) async -> Bool {
            guard erasing.insert(owner).inserted else { return false }
            UserDefaults.standard.set(false, forKey: owedKey(owner))
            if let running, running.owner == owner {
                running.task.cancel()
                await running.task.value
            }
            return true
        }

        func finishErasure(owner: String) { erasing.remove(owner) }
    }
    private static let gate = Gate()

    /// Called on every foreground: carries on an unfinished run, nothing else.
    @discardableResult
    static func resumeIfOwed() -> Bool {
        guard let owner = SupabaseAuth.storedUserID else { return false }
        #if WRITTEN_INTERNAL_RECALL
        guard currentScope(owner: owner) else { return false }
        // A profile picture or a different account's permission is not a library import.
        guard UserDefaults.standard.bool(forKey: owedKey(owner)) else { return false }
        #else
        guard UserDefaults.standard.object(forKey: owedKey(owner)) as? Bool != false else { return false }
        #endif
        Task.detached(priority: .utility) { await gate.run(owner: owner) }
        return true
    }

    static func startAfterImport(owner: String, resuming: Bool) {
        guard SupabaseAuth.storedUserID == owner else { return }
        // Foregrounding resumes both the upload and local Vision. Join the
        // existing upload without invalidating its in-progress inventory.
        // Explicit imports and first-time upgrades still start a fresh pass.
        if resuming, UserDefaults.standard.bool(forKey: owedKey(owner)),
           currentScope(owner: owner) {
            resumeIfOwed()
            return
        }
        #if WRITTEN_INTERNAL_RECALL
        let generation = PilotPhotoSample.policy + ":" + UUID().uuidString
        #else
        let generation = UUID().uuidString
        #endif
        UserDefaults.standard.set(generation, forKey: generationKey(owner))
        UserDefaults.standard.set(true, forKey: visionKey(owner))
        #if WRITTEN_INTERNAL_RECALL
        UserDefaults.standard.set(true, forKey: pendingLibraryKey(owner))
        #endif
        UserDefaults.standard.set(true, forKey: owedKey(owner))
        resumeIfOwed()
    }

    static func erase(owner: String) async -> String? {
        guard await gate.stopForErasure(owner: owner) else { return "Photo deletion is already running." }
        #if WRITTEN_INTERNAL_RECALL
        await InternalImport.shared.beginErasure(owner: owner)
        #endif
        let result = await eraseStoppedUploads(owner: owner)
        #if WRITTEN_INTERNAL_RECALL
        await InternalImport.shared.finishErasure(owner: owner)
        #endif
        await gate.finishErasure(owner: owner)
        return result
    }

    private static func eraseStoppedUploads(owner: String) async -> String? {
        let key = uploadedKey(owner)
        #if WRITTEN_INTERNAL_RECALL
        UserDefaults.standard.removeObject(forKey: pendingLibraryKey(owner))
        UserDefaults.standard.removeObject(forKey: manifestKey(key))
        #endif
        UserDefaults.standard.set(false, forKey: owedKey(owner))
        UserDefaults.standard.removeObject(forKey: rootKey(owner))
        UserDefaults.standard.removeObject(forKey: generationKey(owner))
        UserDefaults.standard.removeObject(forKey: visionKey(owner))
        let settled = await BackgroundUploads.shared.stopUploads(withPrefixes: ["library-photos|\(key)|", "library-manifest|\(key)|"])
        uploadedLock.withLock { UserDefaults.standard.removeObject(forKey: key) }
        PhotoPlaces.forget(owner: owner)
#if DEBUG
        OwnerPhotoLocationExport.forget(owner: owner)
#endif
        var localFailure: String?
        do {
            let directory = spool(key)
            if FileManager.default.fileExists(atPath: directory.path) { try FileManager.default.removeItem(at: directory) }
        } catch {
            localFailure = "Couldn’t remove queued photos. Try disconnecting again."
        }
        guard settled else { return "Photo uploads are still finishing. Try disconnecting again." }
        let storageFailure = await RawArchive.eraseStorageObjects(owner: owner, bucket: bucket)
        return storageFailure ?? localFailure
    }

    private static func uploadIfEligible(owner: String) async {
    #if DEBUG && WRITTEN_PHOTO_TIMING
        let auth = PhotoTiming.start("eligibility")
    #endif
        // A little time after the app is left, so a run is not cut mid-batch.
        // **The expiration handler is not optional** (see
        // `DistillViewModel.beginPhotoBackgroundTask`): time running out with
        // none takes the app down. It ends the task; `resumeIfOwed` picks the
        // rest up on the next open.
        listen()
        guard PhotosDistiller.hasAccess else { return }
        #if WRITTEN_INTERNAL_RECALL
        guard await InternalImport.shared.record(owner: owner) else { return }
        #else
        guard await SupabaseAuth.shared.currentUserID() == owner,
              let rows = try? await PostgREST.callFunction("am_collaborator"),
              !Task.isCancelled, AccountScope.current == owner else { return }
        guard rows.first?["value"] as? Bool == true else {
            UserDefaults.standard.set(false, forKey: owedKey(owner))
            return
        }
        #endif
        guard await SupabaseAuth.shared.currentUserID() == owner,
              !Task.isCancelled, AccountScope.current == owner else { return }
        let time = await MainActor.run { BackgroundTime.begin("library-photos") }
        #if DEBUG && WRITTEN_PHOTO_TIMING
        PhotoTiming.end("eligibility", 0, auth)
        #endif
        await run(userID: owner)
        await MainActor.run { time.end() }
    }

    // MARK: The queue on disk

    private static let uploadedLock = NSLock()
    private static var listening = false

    /// Where rendered copies wait for the system to send them — Application
    /// Support (not Caches, which iOS may empty mid-queue), not backed up.
    private static func spool(_ uploadedKey: String, create: Bool = false) -> URL {
        var dir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("library-photos-spool", isDirectory: true)
            .appendingPathComponent(uploadedKey, isDirectory: true)
        guard create else { return dir }
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try? dir.setResourceValues(values)
        return dir
    }

    static func visionDirectory(owner: String) -> URL {
        let dir = spool(uploadedKey(owner), create: true).appendingPathComponent("vision", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    static func forgetVision(owner: String) {
        let dir = spool(uploadedKey(owner)).appendingPathComponent("vision", isDirectory: true)
        try? FileManager.default.removeItem(at: dir)
    }

    /// Hears every finished upload — including those finishing while the app
    /// was away, delivered when iOS wakes it. Safe to call repeatedly.
    static func listen() {
        uploadedLock.lock()
        defer { uploadedLock.unlock() }
        guard !listening else { return }
        listening = true
        BackgroundUploads.shared.onFinish { description, ok in
            // "library-photos|<uploaded key>|<filename>|<revision>" or
            // "library-manifest|<uploaded key>|<file name>" — names, never
            // absolute paths: iOS moves the app's container on update, and a
            // path stored before it would point nowhere afterwards.
            let parts = description.components(separatedBy: "|")
            switch parts.first {
            case "library-photos" where parts.count == 4:
                guard ok else { return }            // the file stays; next open re-queues
                confirm(key: parts[1], file: parts[2], revision: parts[3])
            case "library-photos" where parts.count == 3:
                // Pre-upgrade callbacks lack an asset revision.
                try? FileManager.default.removeItem(at: spool(parts[1]).appendingPathComponent(parts[2] + ".jpg"))
            case "library-manifest" where parts.count == 3:
                #if WRITTEN_INTERNAL_RECALL
                let key = manifestKey(parts[1])
                if ok, UserDefaults.standard.string(forKey: key) == parts[2] {
                    UserDefaults.standard.removeObject(forKey: key)
                }
                #endif
                try? FileManager.default.removeItem(at: spool(parts[1]).appendingPathComponent(parts[2]))
            default:
                break
            }
        }
    }

    /// One short append per confirmation. Rewriting an ever-growing defaults
    /// array on every JPEG made the old receipt store quadratic.
    private static func confirm(key: String, file: String, revision: String) {
        uploadedLock.withLock {
            let flag = key.replacingOccurrences(of: "library-photos-uploaded.", with: "library-photos-owed.", options: .anchored)
            guard UserDefaults.standard.object(forKey: flag) as? Bool != false else { return }
            let receipts = spool(key, create: true).appendingPathComponent("confirmed")
            let line = Data("\(file) \(revision)\n".utf8)
            do {
                if FileManager.default.fileExists(atPath: receipts.path) {
                    let handle = try FileHandle(forWritingTo: receipts)
                    defer { try? handle.close() }
                    try handle.seekToEnd()
                    try handle.write(contentsOf: line)
                } else {
                    try line.write(to: receipts, options: .atomic)
                }
            } catch { return } // Missing receipt means retry, never assume success.
            try? FileManager.default.removeItem(at: spool(key).appendingPathComponent(revision + "-" + file))
        }
    }

    private static func isOnScreen() async -> Bool {
        await MainActor.run { UIApplication.shared.applicationState == .active }
    }

    private static func receipts(key: String) -> [String: String] {
        uploadedLock.withLock {
            var result: [String: String] = [:]
            let file = spool(key).appendingPathComponent("confirmed")
            if let text = try? String(contentsOf: file, encoding: .utf8) {
                for line in text.split(separator: "\n") {
                    let fields = line.split(separator: " ")
                    if fields.count == 2 { result[String(fields[0])] = String(fields[1]) }
                }
            }
            return result
        }
    }

    private static func request(path: String, mime: String, token: String) -> URLRequest? {
        // A string, never `appendingPathComponent`, which escapes the `/` and
        // leaves `storage.foldername` no owner to find (see `PhotoService`).
        guard let url = URL(string: "\(AppConfig.supabaseURL.absoluteString)/storage/v1/object/\(bucket)/\(path)") else {
            return nil
        }
        var request = URLRequest(url: url, timeoutInterval: 30)
        request.httpMethod = "POST"
        request.setValue(AppConfig.supabaseAnonKey, forHTTPHeaderField: "apikey")
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue(mime, forHTTPHeaderField: "Content-Type")
        request.setValue("true", forHTTPHeaderField: "x-upsert")
        return request
    }

    /// A stable row per PhotoKit asset. A changed revision is not a receipt
    /// for the old image, even when the asset identifier has not changed.
    private struct Item {
        let file: String
        let revision: String
        init(_ asset: PHAsset) {
            file = LibraryPhotoUploader.fileName(for: asset.localIdentifier)
            revision = String((asset.modificationDate?.timeIntervalSince1970 ?? 0).bitPattern, radix: 16)
        }
    }

    private struct Inventory {
        var flat: [[String: Any]] = []
        var pages: [[String: Any]] = []
        var locations = PhotoPlaces.Spots()
        var missing = 0
        var count = 0
    }

    private static func sendPages(_ pages: [(String, Data)], owner: String) async -> Bool {
        await withTaskGroup(of: Bool.self) { group in
            for (name, data) in pages {
                group.addTask {
                    guard await sendJSON(data, name: name, owner: owner) else { return false }
                    confirm(key: uploadedKey(owner), file: name, revision: "page")
                    return true
                }
            }
            for await success in group where !success { return false }
            return true
        }
    }

    private static func inventory(_ assets: PhotosDistiller.Inventory, owner: String,
                                  receipts: [String: String], collectPlaces: Bool) async -> Inventory? {
        var result = Inventory()
        let places = PhotoPlaces.ownerLookup(owner: owner)
        let iso = ISO8601DateFormatter()
        let pageSize = 500
        var pendingPages = [(String, Data)]()
        // Anchor page boundaries at the oldest end. Appending new pictures
        // changes the first page instead of every page in the user's history.
        var start = 0
        while start < assets.count {
            guard !Task.isCancelled, AccountScope.current == owner, PhotosDistiller.hasAccess else { return nil }
            let remainder = assets.count % pageSize
            let end = start + (start == 0 && remainder != 0 ? remainder : pageSize)
            #if DEBUG && WRITTEN_PHOTO_TIMING
            let scan = PhotoTiming.start("pageBuild", start)
            #endif
            let rows: [[String: Any]] = autoreleasepool {
                var rows = [[String: Any]]()
                for asset in PhotosDistiller.visibleBatch((start..<end).map { assets.object(at: $0) }) {
                    let item = Item(asset)
                    var entry: [String: Any] = [
                        "file": item.file,
                        "kind": kind(asset),
                        "favourite": asset.isFavorite,
                        "pixels": "\(asset.pixelWidth)x\(asset.pixelHeight)",
                    ]
                    if let created = asset.creationDate { entry["created"] = iso.string(from: created) }
                    if let location = asset.location {
                        if collectPlaces { result.locations.add(location) }
                        entry.merge(places(location)) { $1 }
                    }
                    rows.append(entry)
                    if receipts[item.file] != item.revision { result.missing += 1 }
                }
                return rows
            }
            #if DEBUG && WRITTEN_PHOTO_TIMING
            PhotoTiming.end("pageBuild", start, scan)
            #endif
            start = end
            guard !rows.isEmpty else { continue }
            result.count += rows.count
            if assets.count <= pageSize {
                result.flat = rows
            } else {
                guard let data = try? JSONSerialization.data(withJSONObject: rows, options: [.sortedKeys]),
                      data.count <= 5 * 1024 * 1024 else { return nil }
                let name = "manifest-\(digest(data)).json"
                if receipts[name] == nil {
                    pendingPages.append((name, data))
                    if pendingPages.count == 4 {
                        guard await sendPages(pendingPages, owner: owner) else { return nil }
                        pendingPages.removeAll(keepingCapacity: true)
                    }
                }
                result.pages.append(["file": name, "count": rows.count])
            }
        }
        guard await sendPages(pendingPages, owner: owner) else { return nil }
        return result
    }

    private static func run(userID: String) async {
        let defaults = UserDefaults.standard
        #if DEBUG && WRITTEN_PHOTO_TIMING
        let pass = PhotoTiming.nextID()
        let passStart = PhotoTiming.start("pass", pass)
        defer { PhotoTiming.end("pass", pass, passStart) }
        #endif
        let generation = defaults.string(forKey: generationKey(userID))
        func current() -> Bool {
            !Task.isCancelled && AccountScope.current == userID && PhotosDistiller.hasAccess
                && defaults.string(forKey: generationKey(userID)) == generation
        }
        guard current() else { return }
        let key = uploadedKey(userID)
        let prefix = "library-photos|\(key)|"
        // A staged file can predate a change in visibility. Settle the last
        // generation before selecting anything for this pass.
        #if DEBUG && WRITTEN_PHOTO_TIMING
        let settle = PhotoTiming.start("settle", pass)
        #endif
        guard await BackgroundUploads.shared.stopUploads(withPrefixes: ["library-manifest|\(key)|", prefix]),
              current() else { return }
        #if DEBUG && WRITTEN_PHOTO_TIMING
        PhotoTiming.end("settle", pass, settle)
        let setup = PhotoTiming.start("setup", pass)
        #endif
        let assets = PhotosDistiller.Inventory.images()
        guard current() else { return }
        let known = receipts(key: key)
        #if DEBUG && WRITTEN_PHOTO_TIMING
        PhotoTiming.end("setup", pass, setup)
        let listing = PhotoTiming.start("inventory", pass)
        #endif
        guard var inventory = await inventory(assets, owner: userID, receipts: known, collectPlaces: true),
              current() else { return }
        #if DEBUG && WRITTEN_PHOTO_TIMING
        PhotoTiming.end("inventory", pass, listing)
        PhotoTiming.mark("missing", pass, inventory.missing)
        PhotoTiming.mark("count", pass, inventory.count)
        let root = PhotoTiming.start("publish", pass)
        #endif
        let locations = inventory.locations
        inventory.locations = PhotoPlaces.Spots()
        // Publish removals immediately too, including a now-empty library.
        guard await publish(inventory, owner: userID, placesOwed: nil), current() else { return }
        #if DEBUG && WRITTEN_PHOTO_TIMING
        PhotoTiming.end("publish", pass, root)
        async let remainingPlaces = PhotoTiming.measureAsync("places", pass) {
            await PhotoPlaces.resolve(locations, owner: userID, budget: 120)
        }
        let queue = PhotoTiming.start("inflight", pass)
        #else
        async let remainingPlaces = PhotoPlaces.resolve(locations, owner: userID, budget: 120)
        #endif
        let dir = spool(key, create: true)
        let held = await BackgroundUploads.shared.inFlight()
        let inFlight = Set(held.filter { $0.hasPrefix(prefix) }.compactMap { description -> String? in
            let parts = description.components(separatedBy: "|")
            guard parts.count >= 3 else { return nil }
            return parts.count == 3 ? parts[2] + ".jpg" : parts[2]
        })

        #if DEBUG && WRITTEN_PHOTO_TIMING
        PhotoTiming.end("inflight", pass, queue)
        let transfer = PhotoTiming.start("transfer", pass)
        #endif
        if inventory.missing > 0 {
            // Only the current window owns PHAsset and JPEG objects. Check
            // credentials regularly, as large iCloud imports can span hours.
            let window = 64
            let renderSlots = RenderSlots()
            for start in stride(from: 0, to: assets.count, by: window) {
                guard current() else { return }
                #if DEBUG && WRITTEN_PHOTO_TIMING && WRITTEN_PHOTO_SAMPLE
                if PhotoTiming.sampleRemaining == 0 { break }
                #endif
                #if DEBUG && WRITTEN_PHOTO_TIMING
                let batchID = PhotoTiming.nextID()
                let scan = PhotoTiming.start("select", batchID)
                #endif
                let page = (start..<min(start + window, assets.count)).map { assets.object(at: $0) }
                let eligible = PhotosDistiller.visibleBatch(page).compactMap { asset -> (PHAsset, Item)? in
                    let item = Item(asset)
                    guard known[item.file] != item.revision, !inFlight.contains(item.file) else { return nil }
                    return (asset, item)
                }
                #if DEBUG && WRITTEN_PHOTO_TIMING
                PhotoTiming.end("select", batchID, scan)
                #endif
                guard !eligible.isEmpty else { continue }
                #if DEBUG && WRITTEN_PHOTO_TIMING
                let pending = PhotoTiming.start("checkQueue", batchID)
                #endif
                let queued = await BackgroundUploads.shared.inFlight().filter { $0.hasPrefix(prefix) }
                // Back pressure bounds staged files while offline. Any unsent
                // rows remain pending for the next foreground/reconciliation.
                #if DEBUG && WRITTEN_PHOTO_TIMING
                PhotoTiming.end("checkQueue", batchID, pending)
                PhotoTiming.mark("queueLength", batchID, queued.count)
                #endif
                // Bound the background spool even when a whole page finishes
                // preparing before iOS starts it. Recheck while it drains.
                if queued.count >= 128 || (queued.count + eligible.count > 128 && !queued.isEmpty) {
                    let deadline = ContinuousClock.now + .seconds(15)
                    var count = queued.count
                    while count + eligible.count > 128, current(), ContinuousClock.now < deadline {
                        do { try await Task.sleep(for: .milliseconds(500)) } catch { return }
                        count = await BackgroundUploads.shared.inFlight().filter { $0.hasPrefix(prefix) }.count
                    }
                    if count + eligible.count > 128 { break }
                }
                #if DEBUG && WRITTEN_PHOTO_TIMING
                let auth = PhotoTiming.start("token", batchID)
                #endif
                guard let token = await SupabaseAuth.shared.validAccessToken(), current() else { return }
                #if DEBUG && WRITTEN_PHOTO_TIMING && WRITTEN_PHOTO_SAMPLE
                let batch = Array(eligible.prefix(PhotoTiming.reserveSample(eligible.count)))
                #else
                let batch = eligible
                #endif
                #if DEBUG && WRITTEN_PHOTO_TIMING
                PhotoTiming.end("token", batchID, auth)
                PhotoTiming.mark("batchSize", batchID, batch.count)
                let groupTime = PhotoTiming.start("batch", batchID)
                defer { PhotoTiming.end("batch", batchID, groupTime) }
                #endif
                await withTaskGroup(of: Void.self) { group in
                    var next = 0
                    func enqueue() {
                        guard next < batch.count, current() else { return }
                        let (asset, item) = batch[next]
                        next += 1
                        group.addTask {
                            #if DEBUG && WRITTEN_PHOTO_TIMING
                            let id = PhotoTiming.nextID()
                            PhotoTiming.mark("group", id, batchID)
                            let job = PhotoTiming.start("job", id)
                            defer { PhotoTiming.end("job", id, job) }
                            #endif
                            let file = dir.appendingPathComponent(item.revision + "-" + item.file)
                            if !FileManager.default.fileExists(atPath: file.path) {
                                #if DEBUG && WRITTEN_PHOTO_TIMING
                                let encoded = await PhotoTiming.$item.withValue(id) { await renderSlots.render(asset) }
                                guard let jpeg = encoded else { PhotoTiming.mark("unavailable", id); return }
                                PhotoTiming.mark("size", id, jpeg.count)
                                guard PhotoTiming.measure("validate", id, { current() && PhotosDistiller.stillVisible(asset) }),
                                      (try? PhotoTiming.measure("write", id, { try jpeg.write(to: file, options: .atomic) })) != nil
                                else { PhotoTiming.mark("unstaged", id); return }
                                #else
                                guard let jpeg = await renderSlots.render(asset),
                                      current(), PhotosDistiller.stillVisible(asset),
                                      (try? jpeg.write(to: file, options: .atomic)) != nil else { return }
                                #endif
                            }
                            #if DEBUG && WRITTEN_PHOTO_TIMING
                            let onScreen = await PhotoTiming.measureAsync("main", id) { await Self.isOnScreen() }
                            guard PhotoTiming.measure("validate", id, { current() && PhotosDistiller.stillVisible(asset) }),
                                  let request = Self.request(path: "\(userID)/\(item.file)", mime: "image/jpeg", token: token)
                            else { PhotoTiming.mark("skipped", id); return }
                            if onScreen, !Task.isCancelled,
                               await PhotoTiming.$item.withValue(id, operation: { await sendOnScreen(request, file: file) }) {
                                PhotoTiming.measure("confirm", id) { Self.confirm(key: key, file: item.file, revision: item.revision) }
                                return
                            }
                            PhotoTiming.mark("fallback", id, onScreen ? 1 : 0)
                            #else
                            let onScreen = await Self.isOnScreen()
                            guard current(), PhotosDistiller.stillVisible(asset),
                                  let request = Self.request(path: "\(userID)/\(item.file)", mime: "image/jpeg", token: token)
                            else { return }
                            if onScreen, !Task.isCancelled, await sendOnScreen(request, file: file) {
                                Self.confirm(key: key, file: item.file, revision: item.revision)
                                return
                            }
                            #endif
                            guard current(), !onScreen || PhotosDistiller.stillVisible(asset) else { return }
                            BackgroundUploads.shared.enqueue(request, file: file,
                                description: "\(prefix)\(item.file)|\(item.revision)")
                        }
                    }
                    let width = await Self.isOnScreen() ? uploadWidth : 4
                    for _ in 0..<width { enqueue() }
                    while await group.next() != nil { enqueue() }
                }
            }
        }

        #if DEBUG && WRITTEN_PHOTO_TIMING
        PhotoTiming.end("transfer", pass, transfer)
        let waitPlaces = PhotoTiming.start("placesWait", pass)
        #endif
        let placesOwed = await remainingPlaces
        #if DEBUG && WRITTEN_PHOTO_TIMING
        PhotoTiming.end("placesWait", pass, waitPlaces)
        let finish = PhotoTiming.start("finish", pass)
        defer { PhotoTiming.end("finish", pass, finish) }
        #endif
        guard current() else { return }
        let confirmed = receipts(key: key)
        // A long import can outlive the snapshot that started it.
        let visible = PhotosDistiller.Inventory.images()
        guard let final = await Self.inventory(visible, owner: userID, receipts: confirmed, collectPlaces: false),
              current(), await publish(final, owner: userID, placesOwed: placesOwed), current() else { return }
        #if WRITTEN_INTERNAL_RECALL
        defaults.removeObject(forKey: manifestKey(key))
        defaults.set(final.missing > 0, forKey: pendingLibraryKey(userID))
        #endif
        defaults.set(final.missing > 0 || placesOwed > 0, forKey: owedKey(userID))
    }

    private static func sendOnScreen(_ request: URLRequest, file: URL) async -> Bool {
        // Let a request already sent settle before erasure lists the bucket.
        await Task {
            #if DEBUG && WRITTEN_PHOTO_TIMING
            let id = PhotoTiming.item ?? PhotoTiming.nextID()
            let start = PhotoTiming.start("http", id)
            defer { PhotoTiming.end("http", id, start) }
            do {
                let (_, response) = try await foreground.upload(for: request, fromFile: file, delegate: PhotoTiming.Probe(id, "net"))
                let status = (response as? HTTPURLResponse)?.statusCode ?? 0
                PhotoTiming.mark("status", id, status)
                return (200..<300).contains(status)
            } catch {
                PhotoTiming.mark("status", id, (error as NSError).code)
                return false
            }
            #else
            guard let (_, response) = try? await foreground.upload(for: request, fromFile: file),
                  let http = response as? HTTPURLResponse else { return false }
            return (200..<300).contains(http.statusCode)
            #endif
        }.value
    }

    private static func digest(_ bytes: Data) -> String {
        SHA256.hash(data: bytes).map { String(format: "%02x", $0) }.joined()
    }

    private static func sendJSON(_ data: Data, name: String, owner: String) async -> Bool {
        guard !Task.isCancelled, data.count <= 5 * 1024 * 1024,
              let token = await SupabaseAuth.shared.validAccessToken(), AccountScope.current == owner,
              let request = request(path: "\(owner)/\(name)", mime: "application/json", token: token) else { return false }
        // Finish an outstanding request before erasure lists the folder.
        return await Task {
            #if DEBUG && WRITTEN_PHOTO_TIMING
            let id = PhotoTiming.nextID()
            let start = PhotoTiming.start("manifestHTTP", id)
            defer { PhotoTiming.end("manifestHTTP", id, start) }
            do {
                let (_, response) = try await URLSession.shared.upload(for: request, from: data, delegate: PhotoTiming.Probe(id, "meta"))
                let status = (response as? HTTPURLResponse)?.statusCode ?? 0
                PhotoTiming.mark("manifestStatus", id, status)
                return (200..<300).contains(status)
            } catch {
                PhotoTiming.mark("manifestStatus", id, (error as NSError).code)
                return false
            }
            #else
            guard let (_, response) = try? await URLSession.shared.upload(for: request, from: data),
                  let http = response as? HTTPURLResponse else { return false }
            return (200..<300).contains(http.statusCode)
            #endif
        }.value
    }

    private static func publish(_ inventory: Inventory, owner: String, placesOwed: Int?) async -> Bool {
        var body: [String: Any] = ["photos_still_to_upload": inventory.missing,
                                   "visibility": "visible-only-v1"]
        #if WRITTEN_INTERNAL_RECALL
        body["selection"] = PilotPhotoSample.policy
        body["count"] = inventory.count
        #endif
        if let placesOwed, placesOwed > 0 { body["places_still_to_look_up"] = placesOwed }
        if inventory.pages.isEmpty {
            body["photos"] = inventory.flat
        } else {
            body["schema"] = "written-photo-manifest-v2"
            body["owner_id"] = owner
            body["pages"] = inventory.pages
            body["count"] = inventory.count
        }
        let defaults = UserDefaults.standard
        guard let canonical = try? JSONSerialization.data(withJSONObject: body, options: [.sortedKeys]) else { return false }
        let fingerprint = digest(canonical)
        if defaults.string(forKey: rootKey(owner)) == fingerprint { return true }
        body["written_at"] = ISO8601DateFormatter().string(from: Date())
        guard let data = try? JSONSerialization.data(withJSONObject: body, options: [.sortedKeys]),
              await sendJSON(data, name: "manifest.json", owner: owner) else { return false }
        defaults.set(fingerprint, forKey: rootKey(owner))
        return true
    }

    /// Captured, saved from elsewhere, or a screenshot — the three natures the
    /// policy names.
    private static func kind(_ asset: PHAsset) -> String {
        if asset.mediaSubtypes.contains(.photoScreenshot) { return "screenshot" }
        let resources = PHAssetResource.assetResources(for: asset)
        let original = resources.first { $0.type == .photo }?.originalFilename.uppercased() ?? ""
        return original.hasPrefix("IMG_") ? "captured" : "saved"
    }

    private static let hex = Array("0123456789abcdef".utf8)

    static func fileName(for identifier: String) -> String { hash(identifier) + ".jpg" }

    private static func hash(_ identifier: String) -> String {
        let digest = SHA256.hash(data: Data(identifier.utf8))
        var bytes = [UInt8]()
        bytes.reserveCapacity(32)
        for byte in digest.prefix(16) {
            bytes.append(hex[Int(byte >> 4)])
            bytes.append(hex[Int(byte & 15)])
        }
        return String(decoding: bytes, as: UTF8.self)
    }

#if DEBUG
    // Same key as the tester manifest. The local export has no upload path.
    static func ownerPhotoIdentity(_ asset: PHAsset) -> [String: Any] {
        ["file": "\(hash(asset.localIdentifier)).jpg", "kind": kind(asset)]
    }
#endif

    private static func jpeg(_ asset: PHAsset) async -> Data? {
        #if DEBUG && WRITTEN_PHOTO_TIMING
        let id = PhotoTiming.item ?? PhotoTiming.nextID()
        guard let image = await PhotoTiming.measureAsync("photoKit", id, {
            await PhotoImageRequest.image(asset, edge: edge, mode: .aspectFit)
        }) else { return nil }
        return PhotoTiming.measure("encode", id) { image.jpegData(compressionQuality: 0.72) }
        #else
        guard let image = await PhotoImageRequest.image(asset, edge: edge, mode: .aspectFit) else { return nil }
        return image.jpegData(compressionQuality: 0.72)
        #endif
    }
}
