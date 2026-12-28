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

    private static func uploadedKey(_ owner: String) -> String {
        let suffix = UserDefaults.standard.string(forKey: "library-spool.\(owner)") ?? ""
        return "library-photos-uploaded.\(owner)\(suffix)"
    }
    private static func rootKey(_ owner: String) -> String { "library-manifest-digest.\(owner)" }
    private static func generationKey(_ owner: String) -> String { "library-photo-generation.\(owner)" }
    private static func visionKey(_ owner: String) -> String { "library-vision-owed.\(owner)" }

    private static func currentScope(owner: String) -> Bool {
        guard let generation = UserDefaults.standard.string(forKey: generationKey(owner)) else { return false }
        #if WRITTEN_CAMPUS_STUDENT
        return CampusPhotos.load(owner: owner, generation: generation) != nil
        #elseif WRITTEN_INTERNAL_RECALL
        return generation.hasPrefix(PhotoManifest.policy + ":")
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
        #if WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS
        if defaults.string(forKey: generationKey(owner))?.hasPrefix("review-only:") == true { return false }
        #endif
        #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
        return didImportHere && !currentScope(owner: owner)
        #else
        return defaults.bool(forKey: visionKey(owner)) || (didImportHere && !currentScope(owner: owner))
        #endif
    }

    static func finishVision(owner: String) {
        UserDefaults.standard.removeObject(forKey: visionKey(owner))
    }

    private static func owedKey(_ owner: String) -> String { "library-photos-owed.\(owner)" }
    #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
    /// Freeze receipts before reading any metadata. Uploads can continue
    /// throughout staging without entering this investigation.
    static func readyManifest(owner: String, stage: PhotoManifest.Stage) async throws -> [String: Any] {
        let empty = PhotoManifest.ready([])
        guard !Task.isCancelled, AccountScope.current == owner, PhotosDistiller.hasAccess,
              currentScope(owner: owner), let generation = UserDefaults.standard.string(forKey: generationKey(owner))
        else { return empty }
        let key = uploadedKey(owner)
        let confirmed = receipts(key: key)
        var remaining = confirmed.keys.lazy.filter { $0.hasSuffix(".jpg") }.count
        guard remaining > 0 else { return empty }
        func checkScope() throws {
            guard !Task.isCancelled, AccountScope.current == owner, PhotosDistiller.hasAccess,
                  generation == UserDefaults.standard.string(forKey: generationKey(owner)),
                  key == uploadedKey(owner), !SyncService.hasPendingDisconnect(owner: owner)
            else { throw CancellationError() }
        }
        let assets = inventoryAssets(owner: owner)
        let metadata = Metadata(owner: owner)
        let manifest = try await PhotoManifest.snapshot(assetCount: assets.count, rows: { indices in
            try checkScope()
            // Stop touching PhotoKit once all receipts match.
            guard remaining > 0 else { return [] }
            return autoreleasepool {
                #if WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS
                return assets.visible(indices).compactMap { asset -> PhotoManifest.Row? in
                    let item = object(asset, receipts: confirmed)
                    guard item.confirmed else { return nil }
                    remaining -= 1
                    return metadata.row(asset, item: item)
                }
                #else
                let candidates = indices.compactMap { index -> PHAsset? in
                    let asset = assets.object(at: index)
                    let item = object(asset, receipts: confirmed)
                    guard item.confirmed else { return nil }
                    remaining -= 1
                    return asset
                }
                return PhotosDistiller.visibleBatch(candidates).compactMap { asset -> PhotoManifest.Row? in
                    let item = object(asset, receipts: confirmed)
                    guard item.confirmed else { return nil }
                    return metadata.row(asset, item: item)
                }
                #endif
            }
        }, stage: { id, page, rows in
            try checkScope()
            try await stage(id, page, rows)
        })
        try checkScope()
        return manifest
    }
    #endif

    private actor Gate {
        private var running: (owner: String, generation: String?, queue: PhotoTransferQueue, task: Task<Void, Never>)?
        private var erasing: Set<String> = []
        private var retryAfterUnlock = false

        func run(owner: String, afterUnlock: Bool) async {
            #if DEBUG && WRITTEN_PHOTO_TIMING
            if PhotoTiming.frozenSample { return }
            #endif
            #if DEBUG && WRITTEN_PHOTO_TIMING && WRITTEN_PHOTO_SAMPLE
            guard PhotoTiming.sampleRemaining > 0 else { return }
            #endif
            guard !erasing.contains(owner), !SyncService.hasPendingDisconnect(owner: owner),
                  UserDefaults.standard.object(forKey: owedKey(owner)) as? Bool != false else { return }
            if let running {
                if running.owner == owner {
                    if running.generation != UserDefaults.standard.string(forKey: generationKey(owner)) {
                        running.task.cancel()
                    } else {
                        // Unlock can race an earlier unreadable PhotoKit
                        // request. Revisit skipped rows once if still owed.
                        if afterUnlock { retryAfterUnlock = true }
                        running.queue.changed()
                    }
                    return
                }
                guard AccountScope.current == owner else { return }
                running.task.cancel()
            }
            // A new import can supersede a pass while iCloud is delivering
            // an asset. Complete the latest inventory before declaring idle.
            repeat {
                retryAfterUnlock = false
                let generation = UserDefaults.standard.string(forKey: generationKey(owner))
                let queue = PhotoTransferQueue()
                let task = Task { await uploadIfEligible(owner: owner, queue: queue) }
                running = (owner, generation, queue, task)
                await task.value
                guard running?.queue === queue else { return }
                running = nil
                if !retryAfterUnlock && generation == UserDefaults.standard.string(forKey: generationKey(owner)) { break }
            } while !erasing.contains(owner) && AccountScope.current == owner
                && !SyncService.hasPendingDisconnect(owner: owner) && UserDefaults.standard.bool(forKey: owedKey(owner))
            await BackgroundUploads.shared.finishHandoff()
        }

        func stopForErasure(owner: String) -> Bool {
            guard erasing.insert(owner).inserted else { return false }
            UserDefaults.standard.set(false, forKey: owedKey(owner))
            if let running, running.owner == owner {
                running.task.cancel()
                self.running = nil
            }
            return true
        }

        func finishErasure(owner: String) { erasing.remove(owner) }
    }
    private static let gate = Gate()

    /// Foreground, unlock and a system transfer wake all join one producer.
    @discardableResult
    static func resumeIfOwed(afterUnlock: Bool = false) -> Bool {
        guard let owner = SupabaseAuth.storedUserID, !SyncService.hasPendingDisconnect(owner: owner) else { return false }
        #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
        guard currentScope(owner: owner) else { return false }
        // A profile picture or a different account's permission is not a library import.
        guard UserDefaults.standard.bool(forKey: owedKey(owner)) else { return false }
        #else
        guard UserDefaults.standard.object(forKey: owedKey(owner)) as? Bool != false else { return false }
        #endif
        Task.detached(priority: .utility) { await gate.run(owner: owner, afterUnlock: afterUnlock) }
        return true
    }

    private static func inventoryAssets(owner: String) -> PhotosDistiller.Inventory {
        #if WRITTEN_CAMPUS_STUDENT
        let generation = UserDefaults.standard.string(forKey: generationKey(owner))
        return .selected(CampusPhotos.load(owner: owner, generation: generation))
        #else
        return .images()
        #endif
    }

    #if WRITTEN_CAMPUS_STUDENT
    #if WRITTEN_CAMPUS_ANCHORS
    /// Recheck the active generation without repeatedly decoding the full
    /// consented inventory for each thumbnail callback.
    static func anchorIsCurrent(owner: String, selection: UUID) -> Bool {
        !Task.isCancelled && AccountScope.current == owner && SupabaseAuth.storedUserID == owner
            && !SyncService.hasPendingDisconnect(owner: owner) && PhotosDistiller.hasAccess
            && ["selected-v1:", "review-only:"].contains { prefix in
                UserDefaults.standard.string(forKey: generationKey(owner)) == prefix + selection.uuidString
            }
    }

    #endif

    @discardableResult
    static func startAfterImport(owner: String, selection: CampusPhotos) -> UUID? {
        guard !Task.isCancelled, AccountScope.current == owner, SupabaseAuth.storedUserID == owner,
              !SyncService.hasPendingDisconnect(owner: owner), PhotosDistiller.hasAccess else { return nil }
        let nonce = UUID()
        #if WRITTEN_CAMPUS_ANCHORS
        let generation = (selection.allowsUpload ? "selected-v1:" : "review-only:") + nonce.uuidString
        #else
        let generation = "selected-v1:" + nonce.uuidString
        #endif
        // Change generation even without uploads, invalidating prior work.
        // The activity summary and review do not authorize JPEG transfers.
        UserDefaults.standard.set(generation, forKey: generationKey(owner))
        selection.save(owner: owner, generation: generation)
        #if WRITTEN_CAMPUS_ANCHORS
        if !selection.allowsUpload {
            UserDefaults.standard.set(false, forKey: owedKey(owner))
            return nonce
        }
        #endif
        UserDefaults.standard.set(true, forKey: owedKey(owner))
        resumeIfOwed()
        return nonce
    }
    #else
    static func startAfterImport(owner: String, resuming: Bool) {
        guard SupabaseAuth.storedUserID == owner, !SyncService.hasPendingDisconnect(owner: owner) else { return }
        // Foregrounding resumes both the upload and local Vision. Join the
        // existing upload without invalidating its in-progress inventory.
        // Explicit imports and first-time upgrades still start a fresh pass.
        if resuming, UserDefaults.standard.bool(forKey: owedKey(owner)),
           currentScope(owner: owner) {
            resumeIfOwed()
            return
        }
        #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
        let generation = PhotoManifest.policy + ":" + UUID().uuidString
        #else
        let generation = UUID().uuidString
        #endif
        UserDefaults.standard.set(generation, forKey: generationKey(owner))
        #if !WRITTEN_INTERNAL_RECALL && !WRITTEN_CAMPUS_STUDENT
        UserDefaults.standard.set(true, forKey: visionKey(owner))
        #endif
        UserDefaults.standard.set(true, forKey: owedKey(owner))
        resumeIfOwed()
    }
    #endif

    static func erase(
        owner: String,
        reset: @MainActor () async -> String?
    ) async -> (resetFailure: String?, photoFailure: String?) {
        guard AccountScope.current == owner, await gate.stopForErasure(owner: owner) else {
            return ("Couldn’t pause photo uploads. Try disconnecting again.", nil)
        }
        #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
        await InternalImport.shared.beginErasure(owner: owner)
        #endif
        let key = uploadedKey(owner)
        Task {
            await BackgroundUploads.shared.cancelUploads(withPrefixes: ["library-photos|\(key)|", "library-manifest|\(key)|"])
        }
        let failure = await reset()
        let localFailure = failure == nil ? eraseStoppedUploads(owner: owner, key: key) : nil
        #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
        await InternalImport.shared.finishErasure(owner: owner)
        #endif
        await gate.finishErasure(owner: owner)
        return (failure, localFailure)
    }

    private static func eraseStoppedUploads(owner: String, key: String) -> String? {
        #if WRITTEN_CAMPUS_STUDENT
        CampusPhotos.forget(owner: owner)
        #endif
        #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
        UserDefaults.standard.removeObject(forKey: "library-photos-pending.\(owner)")
        UserDefaults.standard.removeObject(forKey: "library-final-manifest.\(key)")
        #endif
        UserDefaults.standard.set(false, forKey: owedKey(owner))
        UserDefaults.standard.removeObject(forKey: rootKey(owner))
        UserDefaults.standard.removeObject(forKey: generationKey(owner))
        UserDefaults.standard.removeObject(forKey: visionKey(owner))
        PhotoPlaces.forget(owner: owner)
#if DEBUG
        OwnerPhotoLocationExport.forget(owner: owner)
#endif
        do {
            let directory = spool(key)
            if FileManager.default.fileExists(atPath: directory.path) { try FileManager.default.removeItem(at: directory) }
        } catch {
            return "Couldn’t remove queued photos. Try disconnecting again."
        }
        uploadedLock.withLock {
            UserDefaults.standard.removeObject(forKey: key)
            UserDefaults.standard.set("." + UUID().uuidString, forKey: "library-spool.\(owner)")
        }
        return nil
    }

    private static func uploadIfEligible(owner: String, queue: PhotoTransferQueue) async {
    #if DEBUG && WRITTEN_PHOTO_TIMING
        let auth = PhotoTiming.start("eligibility")
    #endif
        listen()
        guard PhotosDistiller.hasAccess else { return }
        // A wake often has only receipts or place names to reconcile. Do
        // that quietly, without announcing another connection to the user.
        let time = await BackgroundTime.begin("photo-inventory")
        defer { Task { @MainActor in time.end() } }
        #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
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
        #if DEBUG && WRITTEN_PHOTO_TIMING
        PhotoTiming.end("eligibility", 0, auth)
        #endif
        await run(userID: owner, queue: queue)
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
                if ok { confirm(key: parts[1], file: parts[2], revision: parts[3]) }
            case "library-photos" where parts.count == 3:
                // Pre-upgrade callbacks lack an asset revision.
                try? FileManager.default.removeItem(at: spool(parts[1]).appendingPathComponent(parts[2] + ".jpg"))
            case "library-manifest" where parts.count == 3:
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
            let parts = key.split(separator: ".")
            guard parts.count >= 2 else { return }
            let owner = String(parts[1])
            guard uploadedKey(owner) == key, UserDefaults.standard.object(forKey: owedKey(owner)) as? Bool != false else { return }
            let directory = spool(key, create: true)
            let staged = directory.appendingPathComponent(revision + "-" + file)
            // iOS may redeliver a completion across session wakes. Only
            // the first successful append retires the staged JPEG.
            guard revision == "page" || FileManager.default.fileExists(atPath: staged.path) else { return }
            let receipts = directory.appendingPathComponent("confirmed")
            let line = Data("\(file) \(revision)\n".utf8)
            do {
                if FileManager.default.fileExists(atPath: receipts.path) {
                    let handle = try FileHandle(forWritingTo: receipts)
                    defer { try? handle.close() }
                    try handle.seekToEnd()
                    try handle.write(contentsOf: line)
                } else {
                    try line.write(to: receipts, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
                }
            } catch { return } // Missing receipt means retry, never assume success.
            if revision != "page" { try? FileManager.default.removeItem(at: staged) }
        }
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
        // A retry must not rotate the storage version of a pinned JPEG.
        if mime == "application/json" { request.setValue("true", forHTTPHeaderField: "x-upsert") }
        return request
    }

    private static func object(_ asset: PHAsset, receipts: [String: String],
                               pending: Set<String> = []) -> PhotoObject {
        PhotoObject(identifier: asset.localIdentifier, modified: asset.modificationDate,
                    receipts: receipts, pending: pending)
    }

    static func matchesStoredCopy(_ request: URLRequest, description: String) async -> Bool {
        let parts = description.components(separatedBy: "|")
        guard parts.count == 4, parts[0] == "library-photos",
              parts[1] == uploadedKey(AccountScope.current), parts[2] == request.url?.lastPathComponent,
              !SyncService.hasPendingDisconnect(owner: AccountScope.current) else { return false }
        let staged = spool(parts[1]).appendingPathComponent(parts[3] + "-" + parts[2])
        return await PhotoObject.matchesStoredCopy(request, file: staged, session: foreground)
    }

    private struct Metadata {
        let places: (CLLocation) -> [String: Any]
        let iso = ISO8601DateFormatter()

        init(owner: String) {
            places = PhotoPlaces.ownerLookup(owner: owner)
        }

        func row(_ asset: PHAsset, item: PhotoObject) -> [String: Any] {
            var entry: [String: Any] = [
                "file": item.file,
                "kind": kind(asset),
                "favourite": asset.isFavorite,
                "pixels": "\(asset.pixelWidth)x\(asset.pixelHeight)",
            ]
            if let created = asset.creationDate { entry["created"] = iso.string(from: created) }
            if let location = asset.location { entry.merge(places(location)) { $1 } }
            return entry
        }
    }

    private struct Inventory {
        var flat: [[String: Any]] = []
        var pages: [[String: Any]] = []
        var locations = PhotoPlaces.Spots()
        var missing = 0
        var count = 0
    }

    private struct UploadScope {
        let owner: String
        let root: String
        let key: String
        let generation: String?

        var current: Bool {
            !Task.isCancelled && AccountScope.current == owner && PhotosDistiller.hasAccess
                && !SyncService.hasPendingDisconnect(owner: owner)
                && UserDefaults.standard.string(forKey: generationKey(owner)) == generation
        }
    }

    private static func sendPages(_ pages: [(String, Data)], scope: UploadScope) async -> Bool {
        await withTaskGroup(of: Bool.self) { group in
            for (name, data) in pages {
                group.addTask {
                    guard await sendJSON(data, name: name, scope: scope) else { return false }
                    confirm(key: scope.key, file: name, revision: "page")
                    return true
                }
            }
            for await success in group where !success { return false }
            return true
        }
    }

    private static func inventory(_ assets: PhotosDistiller.Inventory, scope: UploadScope,
                                  receipts: [String: String], pending: Set<String> = [], collectPlaces: Bool) async -> Inventory? {
        let owner = scope.owner
        var result = Inventory()
        let metadata = Metadata(owner: owner)
        let pageSize = PhotoManifest.pageSize
        var pendingPages = [(String, Data)]()
        // Page boundaries do not alter the order of the consented inventory.
        var start = 0
        while start < assets.count {
            guard scope.current else { return nil }
            let remainder = assets.count % pageSize
            let end = start + (start == 0 && remainder != 0 ? remainder : pageSize)
            #if DEBUG && WRITTEN_PHOTO_TIMING
            let scan = PhotoTiming.start("pageBuild", start)
            #endif
            let rows: [[String: Any]] = autoreleasepool {
                var rows = [[String: Any]]()
                for asset in assets.visible(start..<end) {
                    let item = object(asset, receipts: receipts, pending: pending)
                    if collectPlaces, let location = asset.location { result.locations.add(location) }
                    rows.append(metadata.row(asset, item: item))
                    if !item.confirmed { result.missing += 1 }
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
                        guard await sendPages(pendingPages, scope: scope) else { return nil }
                        pendingPages.removeAll(keepingCapacity: true)
                    }
                }
                result.pages.append(["file": name, "count": rows.count])
            }
        }
        guard await sendPages(pendingPages, scope: scope) else { return nil }
        return result
    }

    private static func run(userID: String, queue: PhotoTransferQueue) async {
        let defaults = UserDefaults.standard
        #if DEBUG && WRITTEN_PHOTO_TIMING
        let pass = PhotoTiming.nextID()
        let passStart = PhotoTiming.start("pass", pass)
        defer { PhotoTiming.end("pass", pass, passStart) }
        #endif
        let generation = defaults.string(forKey: generationKey(userID))
        @Sendable func current() -> Bool {
            !Task.isCancelled && AccountScope.current == userID && PhotosDistiller.hasAccess
                && !SyncService.hasPendingDisconnect(owner: userID)
                && UserDefaults.standard.string(forKey: generationKey(userID)) == generation
        }
        guard let uploadRoot = try? await ImportStorage.root(owner: userID), current() else { return }
        let key = uploadedKey(userID)
        let scope = UploadScope(owner: userID, root: uploadRoot, key: key, generation: generation)
        let prefix = "library-photos|\(key)|"
        // Reconcile only on a new pass. Keep iOS uploads for the same
        // visible asset and revision when recovering a suspended import.
        #if DEBUG && WRITTEN_PHOTO_TIMING
        let settle = PhotoTiming.start("settle", pass)
        #endif
        let assets = inventoryAssets(owner: userID)
        guard current() else { return }
        if assets.count == 0, await !UIApplication.shared.isProtectedDataAvailable { return }
        let pending = Set(await BackgroundUploads.shared.inFlight(prefix: prefix).map { String($0.dropFirst(prefix.count)) })
        var keep = Set<String>()
        if !pending.isEmpty {
            let previous = receipts(key: key)
            for start in stride(from: 0, to: assets.count, by: PhotoManifest.pageSize) {
                guard current() else { return }
                let end = min(start + PhotoManifest.pageSize, assets.count)
                for asset in assets.visible(start..<end) {
                    let item = object(asset, receipts: previous, pending: pending)
                    if !item.confirmed, pending.contains(item.transfer), PhotosDistiller.stillVisible(asset) {
                        keep.insert(prefix + item.transfer)
                    }
                }
                if keep.count == pending.count { break }
            }
        }
        guard current(), await BackgroundUploads.shared.stopStaleUploads(
            withPrefixes: ["library-manifest|\(key)|", prefix], keeping: keep), current() else { return }
        #if DEBUG && WRITTEN_PHOTO_TIMING
        PhotoTiming.end("settle", pass, settle)
        let setup = PhotoTiming.start("setup", pass)
        #endif
        // Snapshot iOS ownership before receipts. A completion between
        // these reads belongs to both sets instead of falling between them.
        let inFlight = Set(await BackgroundUploads.shared.inFlight(tracking: queue, prefix: prefix)
            .map { String($0.dropFirst(prefix.count)) })
        let known = receipts(key: key)
        #if DEBUG && WRITTEN_PHOTO_TIMING
        PhotoTiming.end("setup", pass, setup)
        #endif

        // Large libraries can take many pages to describe. Start sending
        // the first JPEGs while those pages and place names are prepared.
        @Sendable func prepareInventory() async -> (placesOwed: Int, complete: Bool)? {
            #if DEBUG && WRITTEN_PHOTO_TIMING
            let listing = PhotoTiming.start("inventory", pass)
            #endif
            guard var inventory = await Self.inventory(assets, scope: scope, receipts: known, pending: inFlight, collectPlaces: true),
                  current() else { return nil }
            if inventory.count < assets.count, await !UIApplication.shared.isProtectedDataAvailable { return nil }
            #if DEBUG && WRITTEN_PHOTO_TIMING
            PhotoTiming.end("inventory", pass, listing)
            PhotoTiming.mark("missing", pass, inventory.missing)
            PhotoTiming.mark("count", pass, inventory.count)
            #endif
            let locations = inventory.locations
            inventory.locations = PhotoPlaces.Spots()
            if inventory.missing > 0 {
                guard await publish(inventory, scope: scope, placesOwed: nil), current() else { return nil }
            }
            #if DEBUG && WRITTEN_PHOTO_TIMING
            let places = await PhotoTiming.measureAsync("places", pass) {
                await PhotoPlaces.resolve(locations, owner: userID, budget: 120)
            }
            #else
            let places = await PhotoPlaces.resolve(locations, owner: userID, budget: 120)
            #endif
            let complete = inventory.missing == 0 && !places.changed
            if complete {
                guard current(), await publish(inventory, scope: scope, placesOwed: places.remaining) else { return nil }
            }
            return (places.remaining, complete)
        }
        async let preparation = prepareInventory()
        let dir = spool(key, create: true)
        func occupied() -> Int { BackgroundUploads.shared.count(in: queue) }

        // The visible task covers new JPEGs only, through their last
        // acknowledgement. iOS already owns any previously queued files.
        var transferWork: ContinuedWork?
        var requested: [String: String] = [:]
        defer {
            if let transferWork { Task { @MainActor in transferWork.end(success: false) } }
        }
        #if DEBUG && WRITTEN_PHOTO_TIMING
        let transfer = PhotoTiming.start("transfer", pass)
        #endif
        if assets.count > 0 {
            // Only the current window owns PHAsset and JPEG objects. Check
            // credentials regularly, as large iCloud imports can span hours.
            let window = PhotoTransferQueue.window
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
                let page = assets.visible(start..<min(start + window, assets.count))
                let eligible = page.compactMap { asset -> (PHAsset, PhotoObject)? in
                    let item = object(asset, receipts: known, pending: inFlight)
                    guard !item.confirmed, !inFlight.contains(item.transfer) else { return nil }
                    return (asset, item)
                }
                #if DEBUG && WRITTEN_PHOTO_TIMING
                PhotoTiming.end("select", batchID, scan)
                #endif
                guard !eligible.isEmpty else { continue }
                if transferWork == nil {
                    transferWork = await ContinuedWork.begin("photos", title: "Connecting Photos",
                                                             subtitle: "Uploading photos", reportsProgress: true)
                }
                guard let work = transferWork else { return }
                #if DEBUG && WRITTEN_PHOTO_TIMING
                let pending = PhotoTiming.start("checkQueue", batchID)
                #endif
                guard await queue.waitForRoom(eligible.count, occupied: occupied), current() else { return }
                #if DEBUG && WRITTEN_PHOTO_TIMING
                PhotoTiming.end("checkQueue", batchID, pending)
                PhotoTiming.mark("queueLength", batchID, occupied())
                #endif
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
                for (_, item) in batch { requested[item.file] = item.revision }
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
                                      (try? PhotoTiming.measure("write", id, { try jpeg.write(to: file, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication]) })) != nil
                                else { PhotoTiming.mark("unstaged", id); return }
                                #else
                                guard let jpeg = await renderSlots.render(asset),
                                      current(), PhotosDistiller.stillVisible(asset),
                                      (try? jpeg.write(to: file, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])) != nil else { return }
                                #endif
                            }
                            #if DEBUG && WRITTEN_PHOTO_TIMING
                            let direct = await PhotoTiming.measureAsync("main", id) { await work.canTransferDirectly }
                            guard PhotoTiming.measure("validate", id, { current() && PhotosDistiller.stillVisible(asset) }),
                                  let request = Self.request(path: "\(scope.root)/\(item.file)", mime: "image/jpeg", token: token)
                            else { PhotoTiming.mark("skipped", id); return }
                            if direct, !Task.isCancelled,
                               await PhotoTiming.$item.withValue(id, operation: { await sendDirectly(request, file: file) }) {
                                PhotoTiming.measure("confirm", id) { Self.confirm(key: key, file: item.file, revision: item.revision) }
                                return
                            }
                            PhotoTiming.mark("fallback", id, direct ? 1 : 0)
                            #else
                            let direct = await work.canTransferDirectly
                            guard current(), PhotosDistiller.stillVisible(asset),
                                  let request = Self.request(path: "\(scope.root)/\(item.file)", mime: "image/jpeg", token: token)
                            else { return }
                            if direct, !Task.isCancelled, await sendDirectly(request, file: file) {
                                Self.confirm(key: key, file: item.file, revision: item.revision)
                                return
                            }
                            #endif
                            guard current(), !direct || PhotosDistiller.stillVisible(asset) else { return }
                            BackgroundUploads.shared.enqueue(request, file: file,
                                description: prefix + item.transfer, queue: queue)
                        }
                    }
                    let width = await work.canTransferDirectly ? uploadWidth : 4
                    for _ in 0..<width { enqueue() }
                    while await group.next() != nil { enqueue() }
                }
                await work.report(Double(min(start + window, assets.count)) / Double(assets.count))
                // Use the wake to fill both windows before yielding to iOS.
                let pendingCount = occupied()
                if pendingCount > PhotoTransferQueue.capacity - window ||
                    (pendingCount > 0 && start + window >= assets.count) {
                    await BackgroundUploads.shared.finishHandoff()
                }
            }
        }

        guard await queue.waitForRoom(PhotoTransferQueue.capacity, occupied: occupied), current() else { return }
        let confirmed = requested.isEmpty && inFlight.isEmpty ? known : receipts(key: key)
        if let work = transferWork {
            let delivered = requested.allSatisfy { confirmed[$0.key] == $0.value }
            await work.end(success: delivered)
            transferWork = nil
        }
        #if DEBUG && WRITTEN_PHOTO_TIMING
        PhotoTiming.end("transfer", pass, transfer)
        let waitPlaces = PhotoTiming.start("placesWait", pass)
        #endif
        guard let (placesOwed, complete) = await preparation, current() else { return }
        #if DEBUG && WRITTEN_PHOTO_TIMING
        PhotoTiming.end("placesWait", pass, waitPlaces)
        #endif
        if complete && requested.isEmpty && inFlight.isEmpty {
            defaults.set(placesOwed > 0, forKey: owedKey(userID))
            return
        }
        #if DEBUG && WRITTEN_PHOTO_TIMING
        let finish = PhotoTiming.start("finish", pass)
        defer { PhotoTiming.end("finish", pass, finish) }
        #endif
        guard current() else { return }
        // A long import can outlive the snapshot that started it.
        let visible = inventoryAssets(owner: userID)
        guard let final = await Self.inventory(visible, scope: scope, receipts: confirmed, collectPlaces: false),
              current() else { return }
        if final.count < max(assets.count, visible.count), await !UIApplication.shared.isProtectedDataAvailable { return }
        guard await publish(final, scope: scope, placesOwed: placesOwed), current() else { return }
        defaults.set(final.missing > 0 || placesOwed > 0, forKey: owedKey(userID))
    }

    private static func sendDirectly(_ request: URLRequest, file: URL) async -> Bool {
        #if DEBUG && WRITTEN_PHOTO_TIMING
        let id = PhotoTiming.item ?? PhotoTiming.nextID()
        let start = PhotoTiming.start("http", id)
        defer { PhotoTiming.end("http", id, start) }
        let delegate: URLSessionTaskDelegate? = PhotoTiming.Probe(id, "net")
        #else
        let delegate: URLSessionTaskDelegate? = nil
        #endif
        do {
            let (_, response) = try await foreground.upload(for: request, fromFile: file, delegate: delegate)
            let status = (response as? HTTPURLResponse)?.statusCode ?? 0
            #if DEBUG && WRITTEN_PHOTO_TIMING
            PhotoTiming.mark("status", id, status)
            #endif
            if PhotoObject.isConflict(status) {
                return await PhotoObject.matchesStoredCopy(request, file: file, session: foreground)
            }
            return (200..<300).contains(status)
        } catch {
            #if DEBUG && WRITTEN_PHOTO_TIMING
            PhotoTiming.mark("status", id, (error as NSError).code)
            #endif
            return false
        }
    }

    private static func digest(_ bytes: Data) -> String {
        SHA256.hash(data: bytes).map { String(format: "%02x", $0) }.joined()
    }

    private static func sendJSON(_ data: Data, name: String, scope: UploadScope) async -> Bool {
        guard scope.current, data.count <= 5 * 1024 * 1024,
              let token = await SupabaseAuth.shared.validAccessToken(), scope.current,
              let request = request(path: "\(scope.root)/\(name)", mime: "application/json", token: token) else { return false }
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
    }

    private static func publish(_ inventory: Inventory, scope: UploadScope, placesOwed: Int?) async -> Bool {
        #if DEBUG && WRITTEN_PHOTO_TIMING
        let id = PhotoTiming.nextID()
        let start = PhotoTiming.start("publish", id)
        defer { PhotoTiming.end("publish", id, start) }
        #endif
        let owner = scope.owner
        var body = PhotoManifest.inventory(owner: owner, photos: inventory.flat, pages: inventory.pages,
                                           count: inventory.count, missing: inventory.missing)
        if let placesOwed, placesOwed > 0 { body["places_still_to_look_up"] = placesOwed }
        let defaults = UserDefaults.standard
        guard let canonical = try? JSONSerialization.data(withJSONObject: body, options: [.sortedKeys]) else { return false }
        let fingerprint = digest(canonical)
        if defaults.string(forKey: rootKey(owner)) == fingerprint { return true }
        body["written_at"] = ISO8601DateFormatter().string(from: Date())
        guard let data = try? JSONSerialization.data(withJSONObject: body, options: [.sortedKeys]),
              await sendJSON(data, name: "manifest.json", scope: scope), scope.current else { return false }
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

#if DEBUG
    // Load the receipt index once for the entire private export.
    static func ownerPhotoIdentity(owner: String) -> (PHAsset) -> [String: Any] {
        let confirmed = receipts(key: uploadedKey(owner))
        return { asset in ["file": object(asset, receipts: confirmed).file, "kind": kind(asset)] }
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
        #if WRITTEN_CAMPUS_STUDENT
        #if WRITTEN_CAMPUS_ANCHORS
        let byteLimit = CampusPhotos.reviewJPEGLimit
        #else
        let byteLimit = CampusPhotos.jpegLimit
        #endif
        for quality in [CGFloat(0.72), 0.55, 0.35] {
            if let jpeg = image.jpegData(compressionQuality: quality), jpeg.count <= byteLimit {
                return jpeg
            }
        }
        return nil
        #else
        return image.jpegData(compressionQuality: 0.72)
        #endif
        #endif
    }
}
