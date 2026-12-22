import CoreLocation
import CryptoKit
import Foundation
import Photos
import UIKit
import Vision

/// Local labels and uploads use the same visible inventory. A missing Vision
/// label does not remove the original image from the upload.
struct PhotosDistiller {
    enum PhotosError: LocalizedError {
        case denied
        case empty

        var errorDescription: String? {
            switch self {
            case .denied:
                return "Written can't see your photos. Allow access in Settings → Written → Photos, then connect again."
            case .empty:
                return "No photos to read. If you chose “Limited Access”, select some photos, then connect again."
            }
        }
    }

    static func visibleOptions() -> PHFetchOptions {
        let options = PHFetchOptions()
        options.includeHiddenAssets = false
        return options
    }

    static func options(newestFirst: Bool = true) -> PHFetchOptions {
        let options = visibleOptions()
        options.includeAllBurstAssets = true
        options.sortDescriptors = [NSSortDescriptor(key: "creationDate", ascending: !newestFirst)]
        return options
    }

    /// The original lazy fetch remains available outside the internal pilot.
    struct Inventory {
        let library: PHFetchResult<PHAsset>
        var indices: [Int]? = nil
        var count: Int { indices?.count ?? library.count }

        func object(at position: Int) -> PHAsset {
            library.object(at: indices?[position] ?? position)
        }

        static func images(newestFirst: Bool = true) -> Self {
            let library = PHAsset.fetchAssets(with: .image, options: PhotosDistiller.options(newestFirst: newestFirst))
            #if WRITTEN_INTERNAL_RECALL
            var metadata = [PilotPhotoSample.Asset]()
            metadata.reserveCapacity(library.count)
            library.enumerateObjects { asset, _, _ in
                metadata.append(.init(id: asset.localIdentifier, created: asset.creationDate, hidden: asset.isHidden))
            }
            let selected = PilotPhotoSample.indices(metadata)
            return Self(library: library, indices: newestFirst ? Array(selected.reversed()) : selected)
            #else
            return Self(library: library)
            #endif
        }
    }

    // Fetch results are snapshots. Check current membership again before
    // trusting cached labels, upload receipts or a JPEG staged before hiding.
    static func visibleBatch(_ assets: [PHAsset]) -> [PHAsset] {
        let ids = assets.filter { !$0.isHidden }.map(\.localIdentifier)
        guard !ids.isEmpty, hasAccess else { return [] }
        let options = visibleOptions()
        options.includeAllBurstAssets = true
        let live = PHAsset.fetchAssets(withLocalIdentifiers: ids, options: options)
        var byID = [String: PHAsset]()
        live.enumerateObjects { asset, _, _ in
            if !asset.isHidden { byID[asset.localIdentifier] = asset }
        }
        // PhotoKit does not promise to return assets in identifier order.
        return ids.compactMap { byID[$0] }
    }

    static func stillVisible(_ asset: PHAsset) -> Bool {
        !visibleBatch([asset]).isEmpty
    }

    static var hasAccess: Bool {
        let status = PHPhotoLibrary.authorizationStatus(for: .readWrite)
        return status == .authorized || status == .limited
    }

    static func inventoryRecord(count: Int) -> DistilledRecord {
        DistilledRecord(
            source: "photos", dataType: "photo_summary", itemID: "library",
            name: "Photo library", creator: "", detail: "\(count) photos",
            extra: "images=\(count);analysed=0;pending=\(count)", collectedAt: Date())
    }

    func distill(owner: String, replacing: Bool = false,
                 inventoryReady: @MainActor (Int) throws -> Void) async throws -> [DistilledRecord] {
        let status = await PHPhotoLibrary.requestAuthorization(for: .readWrite)
        guard status == .authorized || status == .limited else { throw PhotosError.denied }
        // Oldest first keeps completed local batches stable when new photos
        // arrive. The JPEG stream independently starts from the newest end.
        let images = Inventory.images(newestFirst: false)
        #if !WRITTEN_INTERNAL_RECALL
        guard images.count > 0 || replacing else { throw PhotosError.empty }
        #endif
        try Task.checkCancellation()
        try await inventoryReady(images.count)

        var totals = Totals()
        let directory = LibraryPhotoUploader.visionDirectory(owner: owner)
        var retained = Set<String>()
        let width = 64
        for start in stride(from: 0, to: images.count, by: width) {
            try Task.checkCancellation()
            guard AccountScope.current == owner, Self.hasAccess else { throw PhotosError.denied }
            let batch = Self.visibleBatch((start..<min(start + width, images.count)).map { images.object(at: $0) })
            guard !batch.isEmpty else { continue }
            let key = batch.map { "\($0.localIdentifier)|\($0.modificationDate?.timeIntervalSince1970 ?? 0)" }
                .joined(separator: "\n")
            let name = SHA256.hash(data: Data(key.utf8)).map { String(format: "%02x", $0) }.joined()
            let file = directory.appendingPathComponent(name)
            retained.insert(name)
            let cached = (try? Data(contentsOf: file)).flatMap { try? JSONDecoder().decode([Analysis].self, from: $0) }
            let results: [Analysis?]
            if let cached, cached.count == batch.count {
                results = cached.map { Optional($0) }
            } else {
                results = await Self.analyse(batch)
                try Task.checkCancellation()
                guard AccountScope.current == owner else { throw CancellationError() }
                // A failed iCloud download must remain retriable.
                if results.allSatisfy({ $0 != nil }), let data = try? JSONEncoder().encode(results) {
                    try? data.write(to: file, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
                }
            }
            let remaining = Set(Self.visibleBatch(batch).map(\.localIdentifier))
            for (asset, analysis) in zip(batch, results) where remaining.contains(asset.localIdentifier) {
                if let analysis { totals.add(analysis, date: asset.creationDate) }
            }
        }
        try Task.checkCancellation()
        guard AccountScope.current == owner, Self.hasAccess else { throw PhotosError.denied }
        let files = (try? FileManager.default.contentsOfDirectory(at: directory, includingPropertiesForKeys: nil)) ?? []
        for file in files where !retained.contains(file.lastPathComponent) && !Task.isCancelled {
            try? FileManager.default.removeItem(at: file)
        }
        #if WRITTEN_INTERNAL_RECALL
        let summary = images
        #else
        let summary = Inventory(library: PHAsset.fetchAssets(with: Self.options()))
        #endif
        return Self.records(totals, imageCount: images.count, library: summary, collectedAt: Date())
    }

    // MARK: - Looking at the photos

    struct Analysis: Codable {
        var labels: [String: Float] = [:]
        var animals: Set<String> = []
    }

    /// Four at a time: Vision is happy to run in parallel, and the thumbnails
    /// are small enough that this is bounded by the classifier, not memory.
    private static func analyse(_ assets: [PHAsset]) async -> [Analysis?] {
        var results = [Analysis?](repeating: nil, count: assets.count)
        let width = 4
        var next = 0
        await withTaskGroup(of: (Int, Analysis?).self) { group in
            func enqueue() {
                guard !Task.isCancelled, next < assets.count else { return }
                let index = next
                next += 1
                group.addTask { (index, await analyse(assets[index])) }
            }
            for _ in 0..<width { enqueue() }
            while let (index, analysis) = await group.next() {
                results[index] = analysis
                enqueue()
            }
        }
        return results
    }

    private static func analyse(_ asset: PHAsset) async -> Analysis? {
        #if DEBUG && WRITTEN_PHOTO_TIMING
        let item = PhotoTiming.nextID()
        let read = PhotoTiming.start("vision_thumbnail", item)
        let thumbnailImage = await PhotoTiming.$item.withValue(item) { await thumbnail(asset) }
        PhotoTiming.end("vision_thumbnail", item, read)
        guard let cg = thumbnailImage?.cgImage else { return nil }
        #else
        guard let image = await thumbnail(asset), let cg = image.cgImage else { return nil }
        #endif
        let classify = VNClassifyImageRequest()
        let animals = VNRecognizeAnimalsRequest()
        #if targetEnvironment(simulator)
        // The simulator cannot create Vision's neural context ("Failed to
        // create espresso context") and fails every photo; the CPU path runs.
        // Devices keep the Neural Engine.
        classify.usesCPUOnly = true
        animals.usesCPUOnly = true
        #endif
        let handler = VNImageRequestHandler(cgImage: cg, orientation: .up)
        do {
            #if DEBUG && WRITTEN_PHOTO_TIMING
            let start = PhotoTiming.start("vision_handler", item)
            defer { PhotoTiming.end("vision_handler", item, start) }
            #endif
            try handler.perform([classify, animals])
        } catch {
            #if DEBUG && WRITTEN_PHOTO_TIMING
            PhotoTiming.mark("vision_error", item, (error as NSError).code)
            #endif
            return nil
        }

        var analysis = Analysis()
        for observation in classify.results ?? [] where observation.confidence >= minimumConfidence {
            analysis.labels[observation.identifier] = observation.confidence
        }
        for observation in animals.results ?? [] {
            for label in observation.labels where label.confidence >= minimumConfidence {
                analysis.animals.insert(label.identifier.lowercased())
            }
        }
        return analysis
    }

    /// Vision's classification confidences are calibrated; at 0.5 a label is
    /// more likely right than not, which is the bar for counting a photo
    /// toward it.
    private static let minimumConfidence: Float = 0.5

    private static func thumbnail(_ asset: PHAsset) async -> UIImage? {
        await PhotoImageRequest.image(asset, edge: 360, mode: .aspectFill)
    }

    // MARK: - Summaries

    private static let monthFormatter: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM"
        return f
    }()

    private struct Tally { var count = 0, confidence: Float = 0, first: Date?, last: Date? }

    private struct Totals {
        var analysed = 0
        var labels: [String: Tally] = [:]
        var animals: [String: Tally] = [:]

        mutating func add(_ analysis: Analysis, date: Date?) {
            analysed += 1
            func bump(_ t: inout Tally, _ c: Float) {
                t.count += 1
                t.confidence += c
                if let date {
                    t.first = min(t.first ?? date, date)
                    t.last = max(t.last ?? date, date)
                }
            }
            for (label, confidence) in analysis.labels { bump(&labels[label, default: Tally()], confidence) }
            for animal in analysis.animals { bump(&animals[animal, default: Tally()], 1) }
        }
    }

    private static func records(_ totals: Totals, imageCount: Int, library: Inventory,
                                collectedAt: Date) -> [DistilledRecord] {
        var records: [DistilledRecord] = []
        let total = max(totals.analysed, 1)
        let selected = library.indices.map { positions in
            Set(positions.map { library.library.object(at: $0).localIdentifier })
        }
        let scope = selected.map { ids in
            let files = ids.map { LibraryPhotoUploader.fileName(for: $0) }.sorted().joined(separator: "\n")
            let digest = SHA256.hash(data: Data(files.utf8)).map { String(format: "%02x", $0) }.joined()
            return ";photo_inventory=" + digest
        } ?? ""
        func row(_ type: String, _ key: String, _ t: Tally) -> DistilledRecord {
            let share = Double(t.count) / Double(total)
            var extra = "photos=\(t.count);share=\(String(format: "%.4f", share))"
            extra += ";confidence=\(String(format: "%.2f", t.confidence / Float(max(t.count, 1))))"
            if let first = t.first { extra += ";first=\(monthFormatter.string(from: first))" }
            if let last = t.last { extra += ";last=\(monthFormatter.string(from: last))" }
            return DistilledRecord(
                source: "photos", dataType: type, itemID: key,
                name: key.replacingOccurrences(of: "_", with: " "),
                creator: "", detail: "\(t.count) photo\(t.count == 1 ? "" : "s")",
                extra: extra + scope, collectedAt: collectedAt)
        }
        // Sorted, so `Array.sort`'s instability cannot reorder ties between
        // distillations of the same library.
        for (key, tally) in totals.labels.sorted(by: { $0.key < $1.key }) { records.append(row("photo_label", key, tally)) }
        for (key, tally) in totals.animals.sorted(by: { $0.key < $1.key }) { records.append(row("photo_animal", key, tally)) }

        // In the pilot, only albums represented in the selected set contribute.
        let albumOptions = visibleOptions()
        func countInAlbum(_ album: PHAssetCollection) -> Int {
            let members = PHAsset.fetchAssets(in: album, options: albumOptions)
            guard let selected else { return members.count }
            var count = 0
            members.enumerateObjects { asset, _, _ in
                if !asset.isHidden && selected.contains(asset.localIdentifier) { count += 1 }
            }
            return count
        }
        // The user's own albums: names they chose, and how big each is.
        let albums = PHAssetCollection.fetchAssetCollections(with: .album, subtype: .albumRegular, options: nil)
        albums.enumerateObjects { album, _, _ in
            let count = countInAlbum(album)
            guard count > 0 else { return }
            records.append(DistilledRecord(
                source: "photos", dataType: "album", itemID: album.localIdentifier,
                name: album.localizedTitle ?? "Album", creator: "",
                detail: "\(count) item\(count == 1 ? "" : "s")",
                extra: "count=\(count)" + scope, collectedAt: collectedAt))
        }

        // One row of library totals.
        var videos = 0, live = 0, screenshots = 0, panoramas = 0, portraits = 0
        var favourites = 0, located = 0
        var places = Set<String>(), years = [Int: Int](), hours = [Int](repeating: 0, count: 24)
        let calendar = Calendar.current
        for index in 0..<library.count {
            let asset = library.object(at: index)
            guard !asset.isHidden else { continue }
            if asset.mediaType == .video { videos += 1 }
            if asset.mediaSubtypes.contains(.photoLive) { live += 1 }
            if asset.mediaSubtypes.contains(.photoScreenshot) { screenshots += 1 }
            if asset.mediaSubtypes.contains(.photoPanorama) { panoramas += 1 }
            if asset.mediaSubtypes.contains(.photoDepthEffect) { portraits += 1 }
            if asset.isFavorite { favourites += 1 }
            if let location = asset.location {
                located += 1
                // ~11 km cells, counted and then forgotten: how many distinct
                // places, never which.
                let c = location.coordinate
                places.insert("\(Int((c.latitude * 10).rounded())):\(Int((c.longitude * 10).rounded()))")
            }
            if let date = asset.creationDate {
                years[calendar.component(.year, from: date), default: 0] += 1
                hours[calendar.component(.hour, from: date)] += 1
            }
        }
        let selfies = PHAssetCollection.fetchAssetCollections(
            with: .smartAlbum, subtype: .smartAlbumSelfPortraits, options: nil
        ).firstObject.map(countInAlbum) ?? 0
        let perYear = years.keys.sorted().map { "\($0):\(years[$0]!)" }.joined(separator: ",")
        var summary = "library_items=\(library.count);analysed=\(totals.analysed);videos=\(videos)"
        summary += ";unclassified=\(imageCount - totals.analysed)"
        summary += ";live_photos=\(live);screenshots=\(screenshots);panoramas=\(panoramas)"
        summary += ";portraits=\(portraits);selfies=\(selfies);favourites=\(favourites)"
        summary += ";with_location=\(located);distinct_places_11km=\(places.count)"
        summary += ";per_year=\(perYear);per_hour=\(hours.map(String.init).joined(separator: ","))"
        records.append(DistilledRecord(
            source: "photos", dataType: "photo_summary", itemID: "library",
            name: "Photo library", creator: "",
            detail: "\(totals.analysed) photos looked at",
            extra: summary + scope, collectedAt: collectedAt))
        return records
    }
}

/// An iCloud request can outlive a task, or deliver a preview before its
/// final result. Complete once, and cancel PhotoKit on sign-out/erasure.
final class PhotoImageRequest: @unchecked Sendable {
    private let lock = NSLock()
    private var id: PHImageRequestID?
    private var continuation: CheckedContinuation<UIImage?, Never>?
    private var finished = false

    #if DEBUG && WRITTEN_PHOTO_TIMING
    // Task locals need to be captured before PhotoKit takes over the callbacks.
    private let item = PhotoTiming.item ?? PhotoTiming.nextID()
    private var source = "upload"
    private var progressCount = 0
    private var cloudStart: UInt64?

    // The observed interval is nested inside the PhotoKit request. PhotoKit
    // does not tell us precisely when it first began fetching the resource.
    private func progress(_ fraction: Double, error: Error?) {
        lock.withLock {
            guard !finished else { return }
            if progressCount == 0 { cloudStart = PhotoTiming.start(source + "_icloud", item) }
            progressCount += 1
            if let error { PhotoTiming.mark(source + "_icloud_error", item, (error as NSError).code) }
            if let start = cloudStart, fraction >= 1 || error != nil {
                PhotoTiming.end(source + "_icloud", item, start)
                cloudStart = nil
            }
        }
    }

    // Called with lock held, once for the result that wins the cancellation race.
    private func recordResult(_ image: UIImage?, info: [AnyHashable: Any]?, cancelled: Bool) {
        if let start = cloudStart {
            PhotoTiming.end(source + "_icloud", item, start)
            PhotoTiming.mark(source + "_icloud_fallback", item)
        }
        if progressCount > 0 { PhotoTiming.mark(source + "_progress_count", item, progressCount) }
        var flags = 0
        if info?[PHImageResultIsInCloudKey] as? Bool == true { flags |= 1 }
        if info?[PHImageCancelledKey] as? Bool == true { flags |= 2 }
        if info?[PHImageErrorKey] != nil { flags |= 4 }
        if info?[PHImageResultIsDegradedKey] as? Bool == true { flags |= 8 }
        if image == nil { flags |= 16 }
        if cancelled { flags |= 32 }
        if progressCount > 0 { flags |= 64 }
        PhotoTiming.mark(source + "_photo_flags", item, flags)
        if let error = info?[PHImageErrorKey] as? NSError {
            PhotoTiming.mark(source + "_photo_error", item, error.code)
        }
    }
    #endif

    static func image(_ asset: PHAsset, edge: CGFloat, mode: PHImageContentMode) async -> UIImage? {
        guard !asset.isHidden else { return nil }
        let request = PhotoImageRequest()
        #if DEBUG && WRITTEN_PHOTO_TIMING
        request.source = mode == .aspectFill ? "vision" : "upload"
        #endif
        return await withTaskCancellationHandler {
            await withCheckedContinuation { continuation in
                let start = request.lock.withLock {
                    guard !request.finished else { return false }
                    request.continuation = continuation
                    return true
                }
                guard start else { continuation.resume(returning: nil); return }
                let options = PHImageRequestOptions()
                options.deliveryMode = .highQualityFormat
                options.resizeMode = .fast
                options.isNetworkAccessAllowed = true
                #if DEBUG && WRITTEN_PHOTO_TIMING
                options.progressHandler = { fraction, error, _, _ in
                    request.progress(fraction, error: error)
                }
                #endif
                let id = PHImageManager.default().requestImage(
                    for: asset, targetSize: CGSize(width: edge, height: edge),
                    contentMode: mode, options: options
                ) { image, info in
                    let failed = info?[PHImageErrorKey] != nil || info?[PHImageCancelledKey] as? Bool == true
                    if !failed, info?[PHImageResultIsDegradedKey] as? Bool == true {
                        #if DEBUG && WRITTEN_PHOTO_TIMING
                        request.lock.withLock {
                            if !request.finished { PhotoTiming.mark(request.source + "_degraded", request.item) }
                        }
                        #endif
                        return
                    }
                    request.finish(failed ? nil : image, info: info)
                }
                let shouldCancel = request.lock.withLock {
                    request.id = id
                    return request.finished
                }
                if shouldCancel { PHImageManager.default().cancelImageRequest(id) }
            }
        } onCancel: {
            request.finish(nil, cancelled: true)
            if let id = request.lock.withLock({ request.id }) {
                PHImageManager.default().cancelImageRequest(id)
            }
        }
    }

    private func finish(_ image: UIImage?, info: [AnyHashable: Any]? = nil, cancelled: Bool = false) {
        let waiting = lock.withLock {
            #if DEBUG && WRITTEN_PHOTO_TIMING
            if !finished { recordResult(image, info: info, cancelled: cancelled) }
            #endif
            finished = true
            defer { continuation = nil }
            return continuation
        }
        waiting?.resume(returning: image)
    }
}
