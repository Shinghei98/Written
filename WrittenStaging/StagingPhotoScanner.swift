#if DEBUG && WRITTEN_STAGING
import Foundation

/// The walkthrough receives a tally only. Asset identifiers, pixels and
/// modification dates stay inside the scan and are never saved.
struct StagingPhotoScan: Equatable, Sendable {
    let eligible: Int
    let completed: Int
    let elapsed: Duration
    let support: [String: Int]
}

// The student implementation of collect is excluded from Written Staging.
// Use the same bounded producer and deadline, with shuffled PhotoKit indices
// so opening a very large library does not first materialize every PHAsset.
extension CampusPhotoPass {
    static func collect<Output: Sendable>(_ indices: [Int], until deadline: ContinuousClock.Instant,
                         read: @escaping @Sendable (Int) async -> Output?) async throws -> [Output] {
        try Task.checkCancellation()
        guard !indices.isEmpty, ContinuousClock.now < deadline else { return [] }
        let stream = AsyncStream<Output> { sink in
            let timer = Task {
                try await Task.sleep(until: deadline, clock: .continuous)
                sink.finish()
            }
            let producer = Task {
                defer { sink.finish() }
                await withTaskGroup(of: Void.self) { group in
                    for (position, index) in indices.enumerated() {
                        if position >= parallelReads { await group.next() }
                        guard !Task.isCancelled, ContinuousClock.now < deadline else { break }
                        group.addTask {
                            guard !Task.isCancelled, ContinuousClock.now < deadline,
                                  let value = await read(index),
                                  !Task.isCancelled, ContinuousClock.now < deadline else { return }
                            sink.yield(value)
                        }
                    }
                }
            }
            sink.onTermination = { _ in
                producer.cancel()
                timer.cancel()
            }
        }
        var result = [Output]()
        for await row in stream { result.append(row) }
        try Task.checkCancellation()
        return result
    }
}

#if os(iOS)
import Photos
import UIKit
import Vision

enum StagingPhotoScanner {
    enum Failure: LocalizedError {
        case denied, empty

        var errorDescription: String? {
            switch self {
            case .denied: "To run the scan, allow Written Staging to read photos in Settings."
            case .empty: "No visible photos are available. Check which photos you’ve allowed."
            }
        }
    }

    private struct Observation: Sendable {
        let id: String
        let revision: Date?
        let labels: [String]
    }

    private static var permitted: Bool {
        let access = PHPhotoLibrary.authorizationStatus(for: .readWrite)
        return access == .authorized || access == .limited
    }

    private static func options() -> PHFetchOptions {
        let options = PHFetchOptions()
        options.includeHiddenAssets = false
        options.includeAllBurstAssets = true
        return options
    }

    private static func checkAccess() async throws {
        try Task.checkCancellation()
        guard permitted else { throw Failure.denied }
        guard await UIApplication.shared.applicationState != .background else { throw CancellationError() }
    }

    static func scan() async throws -> StagingPhotoScan {
        try Task.checkCancellation()
        _ = await PHPhotoLibrary.requestAuthorization(for: .readWrite)
        try await checkAccess()
        let photos = PHAsset.fetchAssets(with: .image, options: options())
        guard photos.count > 0 else { throw Failure.empty }
        var random = SystemRandomNumberGenerator()
        let order = CampusPhotoPass.shuffled(Array(0..<photos.count), using: &random)
        try await checkAccess()
        let start = ContinuousClock.now
        let cutoff = start.advanced(by: CampusPhotoPass.readWindow)
        let rows = try await CampusPhotoPass.collect(order, until: cutoff) { index -> Observation? in
            guard permitted else { return nil }
            let asset = photos.object(at: index)
            guard !asset.isHidden, asset.mediaType == .image,
                  let image = await Thumbnail.read(asset), !Task.isCancelled,
                  ContinuousClock.now < cutoff, permitted else { return nil }
            let labels = autoreleasepool { classify(image) }
            guard !labels.isEmpty else { return nil }
            return Observation(id: asset.localIdentifier, revision: asset.modificationDate, labels: labels)
        }
        let elapsed = min(CampusPhotoPass.readWindow, start.duration(to: .now))
        try await checkAccess()

        // Revalidate completed observations against the latest permission
        // and asset versions, even if they finished early in the window.
        var counts = [String: Int]()
        var completed = 0
        for start in stride(from: 0, to: rows.count, by: 500) {
            try await checkAccess()
            let page = rows[start..<min(start + 500, rows.count)]
            let batch = Dictionary(uniqueKeysWithValues: page.map { ($0.id, $0) })
            let current = PHAsset.fetchAssets(withLocalIdentifiers: Array(batch.keys), options: options())
            for index in 0..<current.count {
                let asset = current.object(at: index)
                guard !asset.isHidden, asset.mediaType == .image,
                      let row = batch[asset.localIdentifier], row.revision == asset.modificationDate else { continue }
                completed += 1
                StagingPhotoAnchors.observe(row.labels, into: &counts)
            }
        }
        try await checkAccess()
        return StagingPhotoScan(eligible: photos.count, completed: completed, elapsed: elapsed, support: counts)
    }

    // Mirror the student review's Vision requests, confidence threshold
    // and one vote per distinct label, up to four votes per image.
    private static func classify(_ image: CGImage) -> [String] {
        let classify = VNClassifyImageRequest()
        let animals = VNRecognizeAnimalsRequest()
        #if targetEnvironment(simulator)
        classify.usesCPUOnly = true
        animals.usesCPUOnly = true
        #endif
        do {
            try VNImageRequestHandler(cgImage: image, orientation: .up).perform([classify, animals])
        } catch { return [] }
        let animalLabels = (animals.results ?? []).flatMap(\.labels)
            .filter { $0.confidence >= 0.5 }.map { $0.identifier.lowercased() }.sorted()
        let ranked = (classify.results ?? []).filter { $0.confidence >= 0.5 }.sorted {
            $0.confidence == $1.confidence ? $0.identifier < $1.identifier : $0.confidence > $1.confidence
        }.map(\.identifier)
        var labels = [String]()
        for raw in animalLabels + ranked {
            let label = raw.lowercased().replacingOccurrences(of: " ", with: "_")
            guard label.wholeMatch(of: #/[a-z][a-z0-9_]{0,63}/#) != nil, !labels.contains(label) else { continue }
            labels.append(label)
            if labels.count == 4 { break }
        }
        return labels
    }

    /// PhotoKit may invoke a callback before returning an ID. The callback
    /// and cancellation race for exactly one continuation under this lock.
    private final class Thumbnail: @unchecked Sendable {
        private let lock = NSLock()
        private var id: PHImageRequestID?
        private var waiting: CheckedContinuation<CGImage?, Never>?
        private var finished = false

        static func read(_ asset: PHAsset) async -> CGImage? {
            let state = Thumbnail()
            return await withTaskCancellationHandler {
                await withCheckedContinuation { continuation in
                    let start = state.lock.withLock {
                        guard !state.finished else { return false }
                        state.waiting = continuation
                        return true
                    }
                    guard start else { continuation.resume(returning: nil); return }
                    let options = PHImageRequestOptions()
                    options.deliveryMode = .highQualityFormat
                    options.resizeMode = .fast
                    options.isNetworkAccessAllowed = true
                    let id = PHImageManager.default().requestImage(
                        for: asset, targetSize: CGSize(width: 360, height: 360),
                        contentMode: .aspectFill, options: options
                    ) { image, info in
                        let failed = info?[PHImageErrorKey] != nil || info?[PHImageCancelledKey] as? Bool == true
                        if !failed, info?[PHImageResultIsDegradedKey] as? Bool == true { return }
                        state.finish(failed ? nil : image?.cgImage)
                    }
                    let cancel = state.lock.withLock {
                        state.id = id
                        return state.finished
                    }
                    if cancel { PHImageManager.default().cancelImageRequest(id) }
                }
            } onCancel: {
                state.finish(nil)
                if let id = state.lock.withLock({ state.id }) { PHImageManager.default().cancelImageRequest(id) }
            }
        }

        private func finish(_ image: CGImage?) {
            let continuation = lock.withLock {
                finished = true
                defer { waiting = nil }
                return waiting
            }
            continuation?.resume(returning: image)
        }
    }
}
#endif
#endif
