import CoreLocation
import CryptoKit
import Photos
import UIKit

/// **Library photo copies, for internal testers only** (owner, 2026-11-28,
/// option B). After an Apple Photos distillation, a downscaled copy (1024 px,
/// JPEG) of each of the most recent `AppConfig.maxPhotosAnalyzed` photos goes
/// to the private `library-photos` bucket at `<user_id>/<hash>.jpg`, with a
/// `manifest.json` beside them saying what each one is.
///
/// - **Only collaborators.** `api.am_collaborator()` is asked first and the
///   storage policy asks again on every write (`0488`), so a real user's
///   library can never upload; a "could not ask" uploads nothing.
/// - **Never coordinates, never faces.** The manifest carries the date, the
///   kind of photo, its size and **where it was taken as names** — city,
///   neighbourhood, country and the nearest venue (owner, 2026-11-29; see
///   `PhotoPlaces`). The JPEG is re-encoded, so its own GPS is gone; no
///   recognition is run.
/// - **Once per photo.** Uploaded hashes are remembered per account, so a
///   re-distill sends only what is new.
/// - **No deletion yet** (owner: "ignore the delete part for now") — owed
///   before this could ever reach a non-collaborator; `docs/NEXT-STEPS.md`.
///
/// - **Robust to leaving the app** (owner, 2026-11-29). Each copy is
///   rendered once to a file on disk, then handed to the system's background
///   upload queue (`BackgroundUploads`), which keeps sending after the app is
///   suspended or quit. A finished upload deletes its file and records the
///   hash; a failed or cut-off one leaves its file, and the next open re-queues
///   it. Rendering takes the grace time (`BackgroundTime`) and resumes on the
///   next open; no system progress indicator (owner, 2026-11-29). The first version
///   sent from memory and stopped at 698 of 1,500 when the app was left.
///
/// Runs detached after the distillation, so the watering never waits on it.
enum LibraryPhotoUploader {
    private static let bucket = "library-photos"
    private static let edge: CGFloat = 1024

    private static var uploadedKey: String { AccountScope.key("library-photos-uploaded") }
    /// Set while photos or places are still owed, so opening Written resumes
    /// the run (`resumeIfOwed`) — iOS suspends a run the moment the app is left,
    /// which stopped the first one at 698 of 1,500 (measured 2026-11-29).
    private static var owedKey: String { AccountScope.key("library-photos-owed") }

    private actor Gate {
        var running = false
        func enter() -> Bool { if running { return false }; running = true; return true }
        func leave() { running = false }
    }
    private static let gate = Gate()

    /// Called on every foreground: carries on an unfinished run, nothing else.
    static func resumeIfOwed() {
        // Never asked yet (an install from before the flag) counts as owed
        // once; a non-collaborator's run then sets it false for good.
        let flag = UserDefaults.standard.object(forKey: owedKey) as? Bool
        guard flag ?? true else { return }
        Task.detached(priority: .utility) { await runIfCollaborator() }
    }

    static func runIfCollaborator() async {
        guard await gate.enter() else { return }
        // A little time after the app is left, so a run is not cut mid-batch.
        // **The expiration handler is not optional** (see
        // `DistillViewModel.beginPhotoBackgroundTask`): time running out with
        // none takes the app down. It ends the task; `resumeIfOwed` picks the
        // rest up on the next open.
        listen()
        // **Who first, then the progress indicator** — every real user's phone
        // runs this check, and none of them may see "Preparing your photos".
        guard let userID = await SupabaseAuth.shared.currentUserID(),
              let token = await SupabaseAuth.shared.validAccessToken(),
              let rows = try? await PostgREST.callFunction("am_collaborator") else {
            await gate.leave(); return
        }
        guard rows.first?["value"] as? Bool == true else {
            UserDefaults.standard.set(false, forKey: owedKey)
            await gate.leave(); return
        }
        let time = await MainActor.run { BackgroundTime.begin("library-photos") }
        await run(userID: userID, token: token)
        await gate.leave()
        await MainActor.run { time.end() }
    }

    // MARK: The queue on disk

    private static let uploadedLock = NSLock()
    private static var listening = false

    /// Where rendered copies wait for the system to send them — Application
    /// Support (not Caches, which iOS may empty mid-queue), not backed up.
    private static func spool(_ uploadedKey: String) -> URL {
        var dir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("library-photos-spool", isDirectory: true)
            .appendingPathComponent(uploadedKey, isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try? dir.setResourceValues(values)
        return dir
    }

    /// Hears every finished upload — including those finishing while the app
    /// was away, delivered when iOS wakes it. Safe to call repeatedly.
    static func listen() {
        uploadedLock.lock()
        defer { uploadedLock.unlock() }
        guard !listening else { return }
        listening = true
        BackgroundUploads.shared.onFinish { description, ok in
            // "library-photos|<uploaded key>|<hash>" or
            // "library-manifest|<uploaded key>|<file name>" — names, never
            // absolute paths: iOS moves the app's container on update, and a
            // path stored before it would point nowhere afterwards.
            let parts = description.components(separatedBy: "|")
            switch parts.first {
            case "library-photos" where parts.count == 3:
                guard ok else { return }            // the file stays; next open re-queues
                confirm(key: parts[1], hash: parts[2])
            case "library-manifest" where parts.count == 3:
                try? FileManager.default.removeItem(at: spool(parts[1]).appendingPathComponent(parts[2]))
            default:
                break
            }
        }
    }

    /// The server has it: record the hash and delete the waiting file.
    private static func confirm(key: String, hash: String) {
        uploadedLock.lock()
        var set = Set(UserDefaults.standard.stringArray(forKey: key) ?? [])
        set.insert(hash)
        UserDefaults.standard.set(Array(set), forKey: key)
        uploadedLock.unlock()
        try? FileManager.default.removeItem(at: spool(key).appendingPathComponent("\(hash).jpg"))
    }

    private static func isOnScreen() async -> Bool {
        await MainActor.run { UIApplication.shared.applicationState == .active }
    }

    private static func uploadedSet() -> Set<String> {
        uploadedLock.lock(); defer { uploadedLock.unlock() }
        return Set(UserDefaults.standard.stringArray(forKey: uploadedKey) ?? [])
    }

    private static func request(path: String, mime: String, token: String) -> URLRequest? {
        // A string, never `appendingPathComponent`, which escapes the `/` and
        // leaves `storage.foldername` no owner to find (see `PhotoService`).
        guard let url = URL(string: "\(AppConfig.supabaseURL.absoluteString)/storage/v1/object/\(bucket)/\(path)") else {
            return nil
        }
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.setValue(AppConfig.supabaseAnonKey, forHTTPHeaderField: "apikey")
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue(mime, forHTTPHeaderField: "Content-Type")
        request.setValue("true", forHTTPHeaderField: "x-upsert")
        return request
    }

    private static func run(userID: String, token: String) async {

        let uploaded = uploadedSet()
        let options = PHFetchOptions()
        options.sortDescriptors = [NSSortDescriptor(key: "creationDate", ascending: false)]
        options.fetchLimit = AppConfig.maxPhotosAnalyzed
        let assets = PHAsset.fetchAssets(with: .image, options: options)
        var all: [PHAsset] = []
        assets.enumerateObjects { asset, _, _ in all.append(asset) }

        var manifest: [[String: Any]] = []
        var located: [(index: Int, location: CLLocation)] = []
        var pending: [(PHAsset, String)] = []
        let iso = ISO8601DateFormatter()
        for asset in all {
            let hash = Self.hash(asset.localIdentifier)
            var entry: [String: Any] = [
                "file": "\(hash).jpg",
                "kind": Self.kind(asset),
                "favourite": asset.isFavorite,
                "pixels": "\(asset.pixelWidth)x\(asset.pixelHeight)",
            ]
            if let created = asset.creationDate { entry["created"] = iso.string(from: created) }
            // Where, as names (city, neighbourhood, nearest venue) — never the
            // coordinate; see `PhotoPlaces`.
            if let location = asset.location {
                located.append((manifest.count, location))
                entry.merge(PhotoPlaces.fields(for: location)) { $1 }
            }
            manifest.append(entry)
            if !uploaded.contains(hash) { pending.append((asset, hash)) }
        }
        UserDefaults.standard.set(true, forKey: owedKey)

        // **Manifest first, then places, then pictures** — the order of what
        // matters most (owner: location), and a run cut short by iOS still
        // leaves a manifest; the first one wrote it only at the end and left
        // none at all.
        await putManifest(manifest, userID: userID, token: token)
        var owed = 0
        if !located.isEmpty {
            owed = await PhotoPlaces.resolve(located.map(\.location), budget: 120)
            for (index, location) in located {
                manifest[index].merge(PhotoPlaces.fields(for: location)) { $1 }
            }
            await putManifest(manifest, userID: userID, token: token, placesOwed: owed)
        }

        // **Render to disk, then hand to the system.** What the system already
        // holds is skipped, and a file already rendered is not rendered again,
        // so a resumed run picks up exactly where the last one stopped.
        // **Fast while on screen, robust when not** (measured 2026-11-29: the
        // system queue sent ~15 a minute, the app itself ~7 a second). On
        // screen, queued-but-unstarted uploads are taken back and sent
        // directly from their files; the moment the app is left, whatever
        // remains goes to the system queue, which carries on without it.
        let key = uploadedKey
        let dir = spool(key)
        if await isOnScreen() { await BackgroundUploads.shared.reclaim(prefix: "library-photos|") }
        let held = await BackgroundUploads.shared.inFlight()
        let todo = pending.filter { !held.contains(Self.description(key: key, hash: $0.1)) }
        var index = 0
        while index < todo.count {
            let batch = todo[index..<min(index + 4, todo.count)]
            await withTaskGroup(of: Void.self) { group in
                for (asset, hash) in batch {
                    group.addTask {
                        let file = dir.appendingPathComponent("\(hash).jpg")
                        if !FileManager.default.fileExists(atPath: file.path) {
                            guard let jpeg = await Self.jpeg(asset) else { return }
                            guard (try? jpeg.write(to: file, options: .atomic)) != nil else { return }
                        }
                        guard let request = Self.request(path: "\(userID)/\(hash).jpg", mime: "image/jpeg", token: token) else { return }
                        if await Self.isOnScreen(),
                           let (_, response) = try? await URLSession.shared.upload(for: request, fromFile: file),
                           (200..<300).contains((response as? HTTPURLResponse)?.statusCode ?? 0) {
                            Self.confirm(key: key, hash: hash)
                            return
                        }
                        // Off screen, or the direct send failed: the system queue.
                        BackgroundUploads.shared.enqueue(request, file: file,
                                                         description: Self.description(key: key, hash: hash))
                    }
                }
            }
            index += batch.count
        }

        // Still owed: anything the server has not confirmed (queued ones
        // included — they confirm through `listen`, possibly while away).
        let confirmed = uploadedSet()
        let photosOwed = pending.filter { !confirmed.contains($0.1) }.count
        await putManifest(manifest, userID: userID, token: token, placesOwed: owed, photosOwed: photosOwed)
        UserDefaults.standard.set(photosOwed > 0 || owed > 0, forKey: owedKey)
    }

    private static func description(key: String, hash: String) -> String {
        "library-photos|\(key)|\(hash)"
    }

    private static func putManifest(_ manifest: [[String: Any]], userID: String, token: String,
                                    placesOwed: Int? = nil, photosOwed: Int? = nil) async {
        var body: [String: Any] = ["photos": manifest, "written_at": ISO8601DateFormatter().string(from: Date())]
        if let placesOwed { body["places_still_to_look_up"] = placesOwed }
        if let photosOwed { body["photos_still_to_upload"] = photosOwed }
        // Through the background queue too, one file per write (the system
        // reads the file when it sends, so it must not be overwritten).
        guard let data = try? JSONSerialization.data(withJSONObject: body, options: [.sortedKeys]),
              let request = request(path: "\(userID)/manifest.json", mime: "application/json", token: token) else { return }
        let name = "manifest-\(UUID().uuidString).json"
        let file = spool(uploadedKey).appendingPathComponent(name)
        guard (try? data.write(to: file, options: .atomic)) != nil else { return }
        BackgroundUploads.shared.enqueue(request, file: file, description: "library-manifest|\(uploadedKey)|\(name)")
    }

    /// Captured, saved from elsewhere, or a screenshot — the three natures the
    /// policy names.
    private static func kind(_ asset: PHAsset) -> String {
        if asset.mediaSubtypes.contains(.photoScreenshot) { return "screenshot" }
        let resources = PHAssetResource.assetResources(for: asset)
        let original = resources.first { $0.type == .photo }?.originalFilename.uppercased() ?? ""
        return original.hasPrefix("IMG_") ? "captured" : "saved"
    }

    private static func hash(_ identifier: String) -> String {
        SHA256.hash(data: Data(identifier.utf8)).map { String(format: "%02x", $0) }.joined().prefix(32).lowercased()
    }

    private static func jpeg(_ asset: PHAsset) async -> Data? {
        let options = PHImageRequestOptions()
        options.deliveryMode = .highQualityFormat
        options.resizeMode = .fast
        options.isNetworkAccessAllowed = true
        options.isSynchronous = false
        return await withCheckedContinuation { continuation in
            var resumed = false
            PHImageManager.default().requestImage(
                for: asset, targetSize: CGSize(width: edge, height: edge),
                contentMode: .aspectFit, options: options
            ) { image, info in
                // Degraded previews arrive first; wait for the real one.
                if (info?[PHImageResultIsDegradedKey] as? Bool) == true { return }
                guard !resumed else { return }
                resumed = true
                continuation.resume(returning: image?.jpegData(compressionQuality: 0.72))
            }
        }
    }
}
