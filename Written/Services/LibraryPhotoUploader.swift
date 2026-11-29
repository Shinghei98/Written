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
///   kind of photo and its size — no location; no recognition is run.
/// - **Once per photo.** Uploaded hashes are remembered per account, so a
///   re-distill sends only what is new.
/// - **No deletion yet** (owner: "ignore the delete part for now") — owed
///   before this could ever reach a non-collaborator; `docs/NEXT-STEPS.md`.
///
/// Runs detached after the distillation, so the watering never waits on it.
enum LibraryPhotoUploader {
    private static let bucket = "library-photos"
    private static let edge: CGFloat = 1024

    private static var uploadedKey: String { AccountScope.key("library-photos-uploaded") }

    static func runIfCollaborator() async {
        guard let userID = await SupabaseAuth.shared.currentUserID(),
              let token = await SupabaseAuth.shared.validAccessToken() else { return }
        guard let rows = try? await PostgREST.callFunction("am_collaborator"),
              rows.first?["value"] as? Bool == true else { return }

        var uploaded = Set(UserDefaults.standard.stringArray(forKey: uploadedKey) ?? [])
        let options = PHFetchOptions()
        options.sortDescriptors = [NSSortDescriptor(key: "creationDate", ascending: false)]
        options.fetchLimit = AppConfig.maxPhotosAnalyzed
        let assets = PHAsset.fetchAssets(with: .image, options: options)
        var all: [PHAsset] = []
        assets.enumerateObjects { asset, _, _ in all.append(asset) }

        var manifest: [[String: Any]] = []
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
            manifest.append(entry)
            if !uploaded.contains(hash) { pending.append((asset, hash)) }
        }

        // Four in flight, like the analysis.
        var index = 0
        while index < pending.count {
            let batch = pending[index..<min(index + 4, pending.count)]
            let done: [String] = await withTaskGroup(of: String?.self) { group in
                for (asset, hash) in batch {
                    group.addTask {
                        guard let jpeg = await Self.jpeg(asset) else { return nil }
                        let ok = await Self.put(jpeg, path: "\(userID)/\(hash).jpg", mime: "image/jpeg", token: token)
                        return ok ? hash : nil
                    }
                }
                var out: [String] = []
                for await hash in group { if let hash { out.append(hash) } }
                return out
            }
            uploaded.formUnion(done)
            UserDefaults.standard.set(Array(uploaded), forKey: uploadedKey)
            index += batch.count
        }

        if let data = try? JSONSerialization.data(withJSONObject: ["photos": manifest], options: [.sortedKeys]) {
            _ = await put(data, path: "\(userID)/manifest.json", mime: "application/json", token: token)
        }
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

    private static func put(_ data: Data, path: String, mime: String, token: String) async -> Bool {
        // A string, never `appendingPathComponent`, which escapes the `/` and
        // leaves `storage.foldername` no owner to find (see `PhotoService`).
        guard let url = URL(string: "\(AppConfig.supabaseURL.absoluteString)/storage/v1/object/\(bucket)/\(path)") else {
            return false
        }
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.setValue(AppConfig.supabaseAnonKey, forHTTPHeaderField: "apikey")
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue(mime, forHTTPHeaderField: "Content-Type")
        request.setValue("true", forHTTPHeaderField: "x-upsert")
        guard let (_, response) = try? await URLSession.shared.upload(for: request, from: data) else { return false }
        return (200..<300).contains((response as? HTTPURLResponse)?.statusCode ?? 0)
    }
}
