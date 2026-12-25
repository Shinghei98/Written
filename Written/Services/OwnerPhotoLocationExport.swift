#if DEBUG
import CoreLocation
import Foundation
import ImageIO
import Photos
import SwiftUI

/// This route replaces RootView on an explicit development launch. No normal
/// distillation, sync, Photos permission request, geocoding or upload occurs.
struct OwnerPhotoLocationView: View {
    private static let flag = "-owner-photo-locations"
    static var requested: Bool { CommandLine.arguments.contains(flag) }

    @State private var message = "Checking the paired account and Photos permission…"
    var body: some View {
        VStack(spacing: 16) {
            Text("Private photo locations").font(.title2.bold())
            Text(message).multilineTextAlignment(.center)
        }
        .padding()
        .task {
            let args = CommandLine.arguments
            guard let index = args.firstIndex(of: Self.flag), index + 1 < args.count,
                  let owner = OwnerPhotoLocation.pairedOwner(args[index + 1], signedIn: SupabaseAuth.storedUserID)
            else { message = "No matching signed-in account."; return }
            UIApplication.shared.isIdleTimerDisabled = true
            defer { UIApplication.shared.isIdleTimerDisabled = false }
            do {
                try await OwnerPhotoLocationExport.run(owner: owner, cloud: args.contains("-owner-photo-icloud"),
                                                       allLocations: args.contains("-owner-all-locations")) {
                    message = $0
                }
            } catch {
                message = "Stopped. Check existing Photos access, the paired account and available storage."
            }
        }
    }
}

enum OwnerPhotoLocationExport {
    private static func url(_ owner: String) -> URL {
        FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("owner-photo-locations-\(owner.lowercased()).json")
    }

    static func forget(owner: String) {
        guard UUID(uuidString: owner) != nil else { return }
        try? FileManager.default.removeItem(at: url(owner))
    }

    private static func check(_ owner: String) throws {
        try Task.checkCancellation()
        let status = PHPhotoLibrary.authorizationStatus(for: .readWrite)
        guard status == .authorized || status == .limited, SupabaseAuth.storedUserID == owner
        else { throw CocoaError(.fileReadNoPermission) }
    }

    static func run(owner: String, cloud: Bool, allLocations: Bool,
                    progress: @MainActor (String) -> Void) async throws {
        try check(owner)
        forget(owner: owner)
        let options = PhotosDistiller.options()
        // Match the complete PhotoKit library behind the location total on
        // explicit request. Only still images can use ImageIO for the second pass.
        let assets = allLocations ? PHAsset.fetchAssets(with: options) :
            PHAsset.fetchAssets(with: .image, options: options)
        guard assets.count > 0 else { throw CocoaError(.fileNoSuchFile) }
        let cached = PhotoPlaces.ownerLookup(owner: owner)
        let identity = LibraryPhotoUploader.ownerPhotoIdentity(owner: owner)
        let iso = ISO8601DateFormatter()
        var rows = [OwnerPhotoLocation.Fields]()
        var imageIndices = [(asset: Int, row: Int)]()
        var fixes = 0, gps = 0
        for index in 0..<assets.count {
            let asset = assets.object(at: index)
            guard !asset.isHidden else { continue }
            var row = identity(asset)
            if asset.mediaType == .image {
                imageIndices.append((index, rows.count))
            } else {
                row["kind"] = asset.mediaType == .video ? "video" : "other"
            }
            row["created"] = asset.creationDate.map(iso.string)
            row["favourite"] = asset.isFavorite
            if let location = asset.location {
                let fields = OwnerPhotoLocation.photoKit(location)
                row["photo_kit"] = fields
                if fields["coordinate"] != nil {
                    fixes += 1
                    let place = cached(location)
                    if !place.isEmpty { row["cached_place_estimate"] = place }
                }
            }
            rows.append(row)
        }
        func checkpoint(_ complete: Bool) throws {
            try check(owner)
            let body: [String: Any] = ["schema": "owner-photo-locations-v1", "photos": rows,
                                       "complete": complete, "written_at": iso.string(from: Date())]
            let data = try JSONSerialization.data(withJSONObject: body, options: [.sortedKeys])
            try data.write(to: url(owner), options: [.atomic, .completeFileProtection])
        }
        try checkpoint(false)
        var remote = [(asset: Int, row: Int)]()
        for pass in 0...(cloud ? 1 : 0) {
            let indexes = pass == 0 ? imageIndices : remote
            for (n, index) in indexes.enumerated() {
                if n % 25 == 0 {
                    try check(owner)
                    await progress("\(fixes) PhotoKit fixes. Checking \(pass == 0 ? "local" : "iCloud") originals · \(n) of \(indexes.count)")
                }
                let asset = assets.object(at: index.asset)
                guard PhotosDistiller.stillVisible(asset) else { throw CocoaError(.fileReadNoPermission) }
                let original = await read(asset, network: pass == 1)
                rows[index.row]["original"] = original
                if original["coordinate"] != nil { gps += 1 }
                if pass == 0, original["status"] as? String == "not_local" { remote.append(index) }
                if (n + 1) % (allLocations ? 500 : 100) == 0 { try checkpoint(false) }
            }
            try checkpoint(false)
        }
        try checkpoint(true)
        await progress("Saved \(rows.count) records in Library/Caches. \(fixes) PhotoKit fixes and \(gps) original GPS fixes. These counts can overlap.")
    }

    // PhotoKit returns one final result for requestImageDataAndOrientation.
    // Read one image at a time and discard its bytes before taking the next.
    private static func read(_ asset: PHAsset, network: Bool) async -> OwnerPhotoLocation.Fields {
        let options = PHImageRequestOptions()
        options.version = .original
        options.deliveryMode = .highQualityFormat
        options.isNetworkAccessAllowed = network
        return await withCheckedContinuation { continuation in
            PHImageManager.default().requestImageDataAndOrientation(for: asset, options: options) { data, _, _, info in
                guard let data else {
                    let inCloud = info?[PHImageResultIsInCloudKey] as? Bool == true
                    continuation.resume(returning: ["status": inCloud && !network ? "not_local" : "unavailable"])
                    return
                }
                let result = autoreleasepool {
                    OwnerPhotoLocation.original(CGImageSourceCreateWithData(data as CFData, nil))
                }
                continuation.resume(returning: result)
            }
        }
    }
}
#endif
