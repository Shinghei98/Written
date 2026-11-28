import CoreLocation
import Foundation
import Photos
import UIKit
import Vision

/// **Apple Photos — a second Lifestyle source** (owner, 2026-11-28).
///
/// One system sheet, no login, like Health. What a photo library says about a
/// life is in what it shows — the beach, the trail, the gym, the dog, the plate
/// — so each recent photo is looked at **on the phone** by Vision's scene
/// classifier (`VNClassifyImageRequest`, ~1,300 categories) and its animal
/// detector, at thumbnail size.
///
/// **Only summaries leave the phone, never a photograph or a coordinate** —
/// the same promise Health and Location make, and for the same reason: the raw
/// material is far more identifying than anything the profile needs. What is
/// kept: each label with how many photos carry it and when they span; how
/// many cats and dogs appear; the user's own album names with their counts; and
/// one row of library totals (how many photos, videos, screenshots, selfies,
/// favourites; how many carry a location and how many distinct ~10 km places
/// they come from — the count, not the places). People and Memories are not
/// reachable through PhotoKit at all.
///
/// **A capped sample, not the library**: the most recent
/// `AppConfig.maxPhotosAnalyzed` photos, newest first, since classifying tens
/// of thousands of images would hold the phone for minutes. Photos held only
/// in iCloud are skipped rather than downloaded.
///
/// Pets stays empty for now (owner): cats and dogs found here are Lifestyle
/// facts and do not connect the Pets branch.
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

    func distill() async throws -> [DistilledRecord] {
        let status = await PHPhotoLibrary.requestAuthorization(for: .readWrite)
        guard status == .authorized || status == .limited else { throw PhotosError.denied }

        let options = PHFetchOptions()
        options.sortDescriptors = [NSSortDescriptor(key: "creationDate", ascending: false)]
        options.predicate = NSPredicate(format: "mediaType == %d", PHAssetMediaType.image.rawValue)
        let images = PHAsset.fetchAssets(with: options)
        let everything = PHAsset.fetchAssets(with: nil)
        guard images.count > 0 else { throw PhotosError.empty }

        var sample: [PHAsset] = []
        images.enumerateObjects { asset, index, stop in
            sample.append(asset)
            if index + 1 >= AppConfig.maxPhotosAnalyzed { stop.pointee = true }
        }

        let analyses = await Self.analyse(sample)
        return Self.records(
            sample: sample,
            analyses: analyses,
            library: everything,
            collectedAt: Date()
        )
    }

    // MARK: - Looking at the photos

    struct Analysis {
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
                guard next < assets.count else { return }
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
        guard let image = await thumbnail(asset), let cg = image.cgImage else { return nil }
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
        do { try handler.perform([classify, animals]) } catch { return nil }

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
        await withCheckedContinuation { continuation in
            let options = PHImageRequestOptions()
            options.deliveryMode = .highQualityFormat
            options.resizeMode = .fast
            options.isNetworkAccessAllowed = false
            options.isSynchronous = false
            PHImageManager.default().requestImage(
                for: asset,
                targetSize: CGSize(width: 360, height: 360),
                contentMode: .aspectFill,
                options: options
            ) { image, _ in
                continuation.resume(returning: image)
            }
        }
    }

    // MARK: - Summaries

    private static let monthFormatter: DateFormatter = {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.dateFormat = "yyyy-MM"
        return f
    }()

    static func records(
        sample: [PHAsset],
        analyses: [Analysis?],
        library: PHFetchResult<PHAsset>,
        collectedAt: Date
    ) -> [DistilledRecord] {
        var records: [DistilledRecord] = []
        let analysed = analyses.compactMap { $0 }
        let total = max(analysed.count, 1)

        // Labels and animals: how many photos, how sure on average, and the
        // span of months they come from.
        struct Tally { var count = 0, confidence: Float = 0, first: Date?, last: Date? }
        var labels: [String: Tally] = [:]
        var animals: [String: Tally] = [:]
        for (asset, analysis) in zip(sample, analyses) {
            guard let analysis else { continue }
            let date = asset.creationDate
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
                extra: extra, collectedAt: collectedAt)
        }
        // Sorted, so `Array.sort`'s instability cannot reorder ties between
        // distillations of the same library.
        for (key, tally) in labels.sorted(by: { $0.key < $1.key }) { records.append(row("photo_label", key, tally)) }
        for (key, tally) in animals.sorted(by: { $0.key < $1.key }) { records.append(row("photo_animal", key, tally)) }

        // The user's own albums: names they chose, and how big each is.
        let albums = PHAssetCollection.fetchAssetCollections(with: .album, subtype: .albumRegular, options: nil)
        albums.enumerateObjects { album, _, _ in
            let count = PHAsset.fetchAssets(in: album, options: nil).count
            records.append(DistilledRecord(
                source: "photos", dataType: "album", itemID: album.localIdentifier,
                name: album.localizedTitle ?? "Album", creator: "",
                detail: "\(count) item\(count == 1 ? "" : "s")",
                extra: "count=\(count)", collectedAt: collectedAt))
        }

        // One row of library totals.
        var videos = 0, live = 0, screenshots = 0, panoramas = 0, portraits = 0
        var favourites = 0, located = 0
        var places = Set<String>(), years = [Int: Int](), hours = [Int](repeating: 0, count: 24)
        let calendar = Calendar.current
        library.enumerateObjects { asset, _, _ in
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
        ).firstObject.map { PHAsset.fetchAssets(in: $0, options: nil).count } ?? 0
        let perYear = years.keys.sorted().map { "\($0):\(years[$0]!)" }.joined(separator: ",")
        var summary = "library_items=\(library.count);analysed=\(analysed.count);videos=\(videos)"
        summary += ";live_photos=\(live);screenshots=\(screenshots);panoramas=\(panoramas)"
        summary += ";portraits=\(portraits);selfies=\(selfies);favourites=\(favourites)"
        summary += ";with_location=\(located);distinct_places_11km=\(places.count)"
        summary += ";per_year=\(perYear);per_hour=\(hours.map(String.init).joined(separator: ","))"
        records.append(DistilledRecord(
            source: "photos", dataType: "photo_summary", itemID: "library",
            name: "Photo library", creator: "",
            detail: "\(analysed.count) photos looked at",
            extra: summary, collectedAt: collectedAt))
        return records
    }
}
