import Foundation
import Compression
import CryptoKit
import MusicKit
import MediaPlayer
import EventKit

/// A copy of what each source actually said, before Written made anything of it.
///
/// **The response used to be parsed and dropped.** Every distiller turned an
/// API body into `[DistilledRecord]` — eight columns and a `key=value;key=value`
/// string — and nothing kept the body. `raw_source_records` reads as though it
/// did, and does not: it holds a `SourcePayload` derived *from* the normalised
/// row, one lossy step further on. `SourcePayload+Legacy.swift` names the loss
/// in its own words — `extra` cannot represent a value containing `;` or `=`,
/// "so a track called *Symphony No. 5; II* lost its tail long before this file
/// saw it. Nothing here can recover that."
///
/// This is the standing rule made real: **a change that needs data re-projected
/// is our problem to solve server-side**, and four changes in two days were paid
/// for by asking somebody to open the app. An archive is what makes the next one
/// a query instead of a favour.
///
/// **Two kinds of capture, named differently on purpose.** Five sources speak
/// HTTP and have a body to keep verbatim — YouTube, Google Calendar, Outlook,
/// Spotify and Apple Music through `MusicDataRequest`. The other five are device
/// frameworks with no body at all: `EKEventStore`, `HKHealthStore`, `MPMediaQuery`
/// and `CLLocationManager` return object graphs. Calling a property dump a "raw
/// response" would be the same misnomer this file exists to correct, so
/// ``captureResponse(source:endpoint:request:data:)`` keeps bytes and
/// ``captureObjects(source:kind:objects:)`` keeps a complete serialisation.
///
/// **Explicit at each call site, never an interceptor.** A `URLProtocol` would
/// also catch Supabase, Discovery and the lyrics providers, none of which may be
/// archived. Explicit is also what makes the author of the next source decide
/// rather than inherit.
///
/// Shaped like `PendingPhotoStore`: Application Support rather than Caches
/// because the system may evict a cache whenever it likes and this is unsent
/// work, and one directory per account through `AccountScope`, because a queue
/// flushed into the wrong account uploads somebody else's life.
actor RawArchive {

    static let shared = RawArchive()

    /// The private bucket, alongside `profile-photos` and `chat-media`.
    ///
    /// **Not the vault, and the reason is availability rather than preference.**
    /// `raw_source_records.raw_blob_ref` was designed for exactly this and has
    /// never had a writer — but it is reached through the AWS ingestion Lambda,
    /// which is lapsed. Nothing here writes that column, so when the vault route
    /// returns the two cannot disagree about where a body lives.
    private static let bucket = "raw-source-archives"

    /// Why a capture was refused, kept so a silent archive can be told from an
    /// empty one. **An absent archive and a refused one are different facts**,
    /// and this project has paid for confusing them more than once.
    private(set) var refusals: [String: Int] = [:]

    struct CaptureRun: Sendable {
        fileprivate let id: UUID
        fileprivate let owner: String
        fileprivate let source: ReplayArchiveSource
        fileprivate let startedAt: Date

        fileprivate var key: String {
            ReplayArchiveFormat.runKey(source: source, id: id, startedAt: startedAt)
        }
    }

    struct Shortfall: Equatable, Sendable {
        let endpoint: String
        let reason: String
        let dataTypes: [String]
    }

    private struct Capture {
        let run: CaptureRun
        var received = 0
        var pages: [[String: Any]] = []
    }

    private var captures: [UUID: Capture] = [:]
    private var orderCaptures: [OrderCaptureKey: OrderCapture] = [:]
    private var flushingReplayArchives: Set<String> = []
    private var erasingOwners: Set<String> = []
    private var localReset: [String: UUID] = [:]
    private var activeUploads: [UUID: (owner: String, task: Task<Int?, Never>)] = [:]

    private init() {}

    // MARK: - Where it lands

    private static func archiveURL(for owner: String) throws -> URL {
        let support = try FileManager.default.url(
            for: .applicationSupportDirectory, in: .userDomainMask,
            appropriateFor: nil, create: true
        )
        return support.appendingPathComponent("written-raw-archive-\(owner)", isDirectory: true)
    }

    private static func directory(for owner: String) -> URL? {
        do {
            var directory = try archiveURL(for: owner)
            if !FileManager.default.fileExists(atPath: directory.path) {
                try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            }
            if try directory.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup != true {
                var values = URLResourceValues()
                values.isExcludedFromBackup = true
                try directory.setResourceValues(values)
            }
            return directory
        } catch {
            return nil
        }
    }

    /// The file name carries everything needed to replay it, and no manifest
    /// sits beside it — same argument as `PendingPhotoStore`'s `3.jpg` /
    /// `3.removed`: **a directory listing cannot disagree with itself**, and a
    /// crash between writing a file and writing its manifest entry leaves a
    /// queue naming something that is not there.
    ///
    /// `<source>__<endpoint>__<epoch-millis>.json.gz`, with the endpoint
    /// flattened so a path separator in a URL cannot create a directory.
    private static func name(source: String, endpoint: String, at when: Date) -> String {
        let stamp = Int(when.timeIntervalSince1970 * 1000)
        let flat = endpoint
            .replacingOccurrences(of: "/", with: "-")
            .replacingOccurrences(of: "__", with: "-")
            .prefix(80)
        return "\(source)__\(flat)__\(stamp).json.gz"
    }

    // MARK: - Capture

    func beginRun(source: ReplayArchiveSource, expectedOwner: String? = nil) -> CaptureRun? {
        guard AppConfig.rawArchiveEnabled, let owner = SupabaseAuth.storedUserID,
              expectedOwner == nil || expectedOwner == owner, !erasingOwners.contains(owner)
        else { return nil }
        let run = CaptureRun(id: UUID(), owner: owner, source: source, startedAt: Date())
        captures[run.id] = Capture(run: run)
        return run
    }

    @discardableResult
    func capturePage(
        _ run: CaptureRun, request: URLRequest, data: Data, httpStatus: Int? = nil,
        bodyFiltered: Bool = false
    ) -> Bool {
        let endpoint = request.url?.path ?? ""
        let hash = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
        var envelope: [String: Any] = [
            "schema": "written-raw-capture-v1",
            "kind": "http_response",
            "url": request.url?.absoluteString ?? "",
            "method": request.httpMethod ?? "GET",
            "body_bytes": data.count,
            "body_sha256": hash,
        ]
        envelope["http_status"] = httpStatus
        if bodyFiltered { envelope["body_filtered"] = true }
        if let text = String(data: data, encoding: .utf8), Data(text.utf8) == data {
            envelope["body_utf8"] = text
        } else {
            envelope["body_base64"] = data.base64EncodedString()
        }
        return recordReplayPage(run, endpoint: endpoint, envelope: envelope,
                                details: ["body_sha256": hash, "body_bytes": data.count])
    }

    func captureDuolingo(owner: String, request: URLRequest, data: Data, httpStatus: Int, bodyFiltered: Bool) -> Bool {
        guard !Task.isCancelled, let run = beginRun(source: .duolingo, expectedOwner: owner) else { return false }
        let saved = capturePage(run, request: request, data: data, httpStatus: httpStatus, bodyFiltered: bodyFiltered)
        return finishRun(run, shortfalls: []) && saved
    }

    func captureStreamingActivity(_ run: CaptureRun, path: String, text: String) -> Bool {
        guard ReplayArchiveSource.streamingActivity.contains(run.source) else { return false }
        let data = Data(text.utf8)
        let hash = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
        return recordReplayPage(run, endpoint: path, envelope: [
            "schema": "written-raw-capture-v1",
            "kind": "web_activity_markup",
            "body_utf8": text,
            "body_bytes": data.count,
            "body_sha256": hash,
        ], details: ["body_bytes": data.count, "body_sha256": hash])
    }

    /// Stages a page of framework objects encoded where the framework was queried.
    func captureFrameworkPage(_ run: CaptureRun, endpoint: String, data: Data) -> Bool {
        guard let envelope = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              envelope["kind"] as? String == "framework_objects",
              envelope["source"] as? String == run.source.rawValue,
              envelope["endpoint"] as? String == endpoint,
              let objects = envelope["objects"] as? [[String: Any]],
              envelope["object_count"] as? Int == objects.count else {
            count("not_encodable:\(run.source.rawValue)")
            return false
        }
        return recordReplayPage(run, endpoint: endpoint, envelope: envelope, details: ["object_count": objects.count])
    }

    private func recordReplayPage(
        _ run: CaptureRun, endpoint: String, envelope fields: [String: Any], details: [String: Any]
    ) -> Bool {
        guard AccountScope.current == run.owner, var capture = captures[run.id] else { return false }
        capture.received += 1
        defer { captures[run.id] = capture }

        let filename = ReplayArchiveFormat.pageName(runKey: run.key, number: capture.received)
        var envelope = fields
        envelope["source"] = run.source.rawValue
        envelope["endpoint"] = endpoint
        envelope["captured_at"] = ISO8601DateFormatter().string(from: Date())
        envelope["capture_run_id"] = run.id.uuidString
        envelope["page_number"] = capture.received
        let saved = stageReplay(envelope, filename: filename, source: run.source)
        if saved {
            var metadata = details
            metadata["object"] = filename
            metadata["endpoint"] = endpoint
            capture.pages.append(metadata)
        }
        if run.source != .appleMusic && capture.received.isMultiple(of: 10) {
            Task(priority: .utility) { await self.flushReplayArchives() }
        }
        return saved
    }

    /// A manifest is staged only when all endpoint results are known. A run
    /// interrupted before this step can still upload the pages it did receive.
    @discardableResult
    func finishRun(
        _ run: CaptureRun,
        shortfalls: [Shortfall],
        subscriptionState: String? = nil,
        observedObjects: [String: Int]? = nil,
        requestedWindow: DateInterval? = nil
    ) -> Bool {
        guard let capture = captures.removeValue(forKey: run.id),
              AccountScope.current == run.owner
        else { return false }
        let formatter = ISO8601DateFormatter()
        let allPagesStaged = capture.pages.count == capture.received
        let sourceSlug = run.source.rawValue.replacingOccurrences(of: "_", with: "-")
        var manifest: [String: Any] = [
            "schema": "written-\(sourceSlug)-capture-v1",
            "source": run.source.rawValue,
            "capture_run_id": run.id.uuidString,
            "started_at": formatter.string(from: run.startedAt),
            "finished_at": formatter.string(from: Date()),
            "capture_status": shortfalls.isEmpty && allPagesStaged ? "complete" : "partial",
            "responses_received": capture.received,
            "responses_archived": capture.pages.count,
            "pages": capture.pages,
            "shortfalls": shortfalls.map { [
                "endpoint": $0.endpoint, "reason": $0.reason, "data_types": $0.dataTypes,
            ] },
        ]
        manifest["subscription_state"] = subscriptionState
        manifest["objects_observed"] = observedObjects
        if let requestedWindow {
            manifest["requested_window"] = [
                "start": formatter.string(from: requestedWindow.start),
                "end": formatter.string(from: requestedWindow.end),
            ]
        }
        let saved = stageReplay(manifest, filename: ReplayArchiveFormat.manifestName(runKey: run.key),
                                source: run.source)
        return saved && allPagesStaged
    }

    private func stageReplay(
        _ envelope: [String: Any], filename: String, source: ReplayArchiveSource, owner: String? = nil
    ) -> Bool {
        guard let json = try? JSONSerialization.data(withJSONObject: envelope, options: [.sortedKeys]),
              let compressed = ReplayArchiveFormat.gzip(json)
        else {
            count("not_encodable:\(source.rawValue)")
            return false
        }
        // The Storage bucket limit in migration 0327 applies per object.
        guard compressed.count <= 64 * 1024 * 1024 else {
            count("over_object_limit:\(source.rawValue)")
            return false
        }
        return stage(compressed, filename: filename, source: source.rawValue,
                     owner: owner, enforceSpoolLimit: !source.isActivityExport && source != .duolingo)
    }

    enum ActivityExportError: LocalizedError {
        case unavailable
        case chooseCSV
        case emptyFile

        var errorDescription: String? {
            switch self {
            case .unavailable: return "Written couldn’t prepare this file for upload. Check that you’re signed in and try again."
            case .chooseCSV: return "Choose a CSV file."
            case .emptyFile: return "This CSV is empty. Choose a file with your activity."
            }
        }
    }

    struct ActivityReceipt: Sendable {
        fileprivate let owner: String
        fileprivate let manifest: String
    }

    struct OrderArchiveStatus: Codable, Equatable, Sendable {
        let manifest: String
        let count: Int
        let coverage: AmazonOrderSnapshot.Coverage
        var saved = false
        var petCount: Int? = nil
        var portraitCount: Int? = nil
        var portraitFailures: Int? = nil

        func isForRun(_ id: UUID, source: OrderHistorySource) -> Bool {
            let runKey = ReplayArchiveFormat.runKey(source: source.archiveSource, id: id, startedAt: .now)
            return manifest == ReplayArchiveFormat.manifestName(runKey: runKey)
        }
    }

    private struct OrderCheckpoint: Codable {
        let id: UUID
        var count: Int
        var bytes: UInt64
        var coverage: AmazonOrderSnapshot.Coverage?
        var petCount: Int? = nil
        var portraits: [OrderPortrait]? = nil
        var portraitFailures: Int? = nil
    }

    private struct OrderPortrait: Codable {
        let filename: String
        let petRecordID: [String]
        let petName: String
        let contentType: String
    }

    private struct OrderCaptureKey: Hashable {
        let owner: String
        let source: OrderHistorySource
    }

    private struct OrderCapture {
        let id: UUID
        var seen: Set<[String]> = []
    }

    private struct OrderFiles {
        let csv: URL
        let checkpoint: URL
        let status: URL
        let portraits: URL

        init?(owner: String, source: OrderHistorySource) {
            guard let directory = RawArchive.directory(for: owner) else { return nil }
            csv = directory.appendingPathComponent("\(source.rawValue)-pending.csv")
            checkpoint = directory.appendingPathComponent("\(source.rawValue)-checkpoint.json")
            status = directory.appendingPathComponent("\(source.rawValue)-latest.json")
            portraits = directory.appendingPathComponent("\(source.rawValue)-pending-portraits", isDirectory: true)
        }

        func removeCheckpoint() {
            try? FileManager.default.removeItem(at: checkpoint)
            try? FileManager.default.removeItem(at: csv)
            try? FileManager.default.removeItem(at: portraits)
        }
    }

    static let orderArchiveChanged = Notification.Name("written.orders.archive.changed")

    private func orderFiles(owner: String, source: OrderHistorySource) throws -> OrderFiles {
        try Task.checkCancellation()
        guard AppConfig.rawArchiveEnabled, AppConfig.internalAPIReplayEnabled,
              SupabaseAuth.storedUserID == owner, !erasingOwners.contains(owner),
              let files = OrderFiles(owner: owner, source: source) else { throw ActivityExportError.unavailable }
        return files
    }

    func beginOrders(owner: String, source: OrderHistorySource) throws -> UUID {
        let files = try orderFiles(owner: owner, source: source)
        guard orderCaptures[OrderCaptureKey(owner: owner, source: source)] == nil else { throw ActivityExportError.unavailable }
        try recoverOrders(owner: owner, source: source)
        let id = UUID()
        let header = Data(AmazonOrderSnapshot.csvHeader(for: source).utf8)
        try header.write(to: files.csv, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        try writeArchiveMetadata(OrderCheckpoint(id: id, count: 0, bytes: UInt64(header.count)),
                                to: files.checkpoint)
        orderCaptures[OrderCaptureKey(owner: owner, source: source)] = OrderCapture(id: id)
        return id
    }

    func appendOrders(
        _ orders: [AmazonOrderSnapshot.Purchase], run: UUID, owner: String, source: OrderHistorySource
    ) throws -> [AmazonOrderSnapshot.Purchase] {
        let files = try orderFiles(owner: owner, source: source)
        guard var active = orderCaptures[OrderCaptureKey(owner: owner, source: source)], active.id == run,
              let checkpoint = try readOrderCheckpoint(files), checkpoint.id == run else {
            throw ActivityExportError.unavailable
        }
        let fresh = orders.filter { active.seen.insert($0.id).inserted }
        guard !fresh.isEmpty else { return [] }

        let bytes = Data(fresh.map { $0.csvRow(for: source) }.joined().utf8)
        let file = try FileHandle(forWritingTo: files.csv)
        defer { try? file.close() }
        try file.truncate(atOffset: checkpoint.bytes)
        try file.seek(toOffset: checkpoint.bytes)
        try file.write(contentsOf: bytes)
        try file.synchronize()

        var updated = checkpoint
        if source.includesPetProfiles {
            for (index, pet) in fresh.enumerated() where pet.isPet && pet.portraitURL != nil {
                guard let portrait = pet.portrait else {
                    updated.portraitFailures = (updated.portraitFailures ?? 0) + 1
                    continue
                }
                let filename = "\(checkpoint.count + index + 1).image"
                try FileManager.default.createDirectory(at: files.portraits, withIntermediateDirectories: true)
                try portrait.bytes.write(to: files.portraits.appendingPathComponent(filename),
                                         options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
                updated.portraits = (updated.portraits ?? []) + [
                    OrderPortrait(filename: filename, petRecordID: pet.id, petName: pet.title, contentType: portrait.contentType)
                ]
            }
        }
        updated.count += fresh.count
        if source.includesPetProfiles { updated.petCount = (updated.petCount ?? 0) + fresh.filter(\.isPet).count }
        updated.bytes += UInt64(bytes.count)
        try writeArchiveMetadata(updated, to: files.checkpoint)
        orderCaptures[OrderCaptureKey(owner: owner, source: source)] = active
        return fresh.map(\.withoutPortrait)
    }

    func finishOrders(
        run: UUID, owner: String, source: OrderHistorySource, coverage: AmazonOrderSnapshot.Coverage, expectedCount: Int? = nil
    ) throws {
        let files = try orderFiles(owner: owner, source: source)
        guard orderCaptures[OrderCaptureKey(owner: owner, source: source)]?.id == run else { throw ActivityExportError.unavailable }
        defer { orderCaptures.removeValue(forKey: OrderCaptureKey(owner: owner, source: source)) }
        guard var checkpoint = try readOrderCheckpoint(files), checkpoint.id == run else {
            throw ActivityExportError.unavailable
        }
        if let expectedCount, checkpoint.count != expectedCount {
            throw ActivityExportError.unavailable
        }
        checkpoint.coverage = coverage
        try writeArchiveMetadata(checkpoint, to: files.checkpoint)
        try archiveOrderCheckpoint(checkpoint, files: files, owner: owner, source: source)
    }

    func interruptOrders(run: UUID, owner: String, source: OrderHistorySource) throws {
        guard SupabaseAuth.storedUserID == owner, !erasingOwners.contains(owner),
              let files = OrderFiles(owner: owner, source: source),
              try readOrderCheckpoint(files)?.id == run else { return }
        orderCaptures.removeValue(forKey: OrderCaptureKey(owner: owner, source: source))
        try recoverOrders(owner: owner, source: source)
    }

    private func recoverOrders(owner: String, source: OrderHistorySource) throws {
        guard orderCaptures[OrderCaptureKey(owner: owner, source: source)] == nil, let files = OrderFiles(owner: owner, source: source),
              let checkpoint = try readOrderCheckpoint(files) else { return }
        if checkpoint.coverage == nil, checkpoint.count == 0 {
            files.removeCheckpoint()
        } else {
            try archiveOrderCheckpoint(checkpoint, files: files, owner: owner, source: source)
        }
    }

    private func archiveOrderCheckpoint(_ checkpoint: OrderCheckpoint, files: OrderFiles, owner: String, source: OrderHistorySource) throws {
        let coverage = checkpoint.coverage ?? .interrupted
        let runKey = ReplayArchiveFormat.runKey(source: source.archiveSource, id: checkpoint.id, startedAt: .now)
        let manifest = ReplayArchiveFormat.manifestName(runKey: runKey)
        if orderArchiveStatus(for: owner, source: source)?.manifest == manifest {
            files.removeCheckpoint()
            return
        }

        // A process may have died between staging the manifest and writing its receipt.
        // Reuse the same object names when recovering that capture.
        if !staged(for: owner).contains(where: { $0.lastPathComponent == manifest }) {
            let file = try FileHandle(forWritingTo: files.csv)
            defer { try? file.close() }
            // Drop a write interrupted before committing its checkpoint.
            guard try file.seekToEnd() >= checkpoint.bytes else { throw ActivityExportError.unavailable }
            try file.truncate(atOffset: checkpoint.bytes)
            let portraits = (checkpoint.portraits ?? []).map { ($0, files.portraits.appendingPathComponent($0.filename)) }
            _ = try stageActivityCSV(files.csv, source: source.archiveSource, owner: owner,
                                     coverage: coverage.rawValue, runID: checkpoint.id,
                                     portraits: portraits, portraitFailures: checkpoint.portraitFailures ?? 0)
        }
        let status = OrderArchiveStatus(manifest: manifest, count: checkpoint.count, coverage: coverage,
                                        petCount: checkpoint.petCount, portraitCount: checkpoint.portraits?.count,
                                        portraitFailures: checkpoint.portraitFailures)
        try writeArchiveMetadata(status, to: files.status)
        files.removeCheckpoint()
        NotificationCenter.default.post(name: Self.orderArchiveChanged, object: nil)
    }

    func orderArchiveStatus(for owner: String, source: OrderHistorySource) -> OrderArchiveStatus? {
        guard SupabaseAuth.storedUserID == owner, !erasingOwners.contains(owner),
              let files = OrderFiles(owner: owner, source: source), let data = try? Data(contentsOf: files.status) else { return nil }
        return try? JSONDecoder().decode(OrderArchiveStatus.self, from: data)
    }

    private func confirmOrderUpload(_ manifest: String, owner: String, source: OrderHistorySource) throws {
        guard var status = orderArchiveStatus(for: owner, source: source), status.manifest == manifest,
              let files = OrderFiles(owner: owner, source: source) else { return }
        status.saved = true
        try writeArchiveMetadata(status, to: files.status)
        NotificationCenter.default.post(name: Self.orderArchiveChanged, object: nil)
    }

    private func readOrderCheckpoint(_ files: OrderFiles) throws -> OrderCheckpoint? {
        guard FileManager.default.fileExists(atPath: files.checkpoint.path) else { return nil }
        return try JSONDecoder().decode(OrderCheckpoint.self, from: Data(contentsOf: files.checkpoint))
    }

    private func writeArchiveMetadata<T: Encodable>(_ metadata: T, to file: URL) throws {
        try JSONEncoder().encode(metadata).write(to: file, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }

    private struct NetflixArchiveStatus: Codable {
        let manifest: String
        let capturedAt: Date
        var saved = false
    }

    private static let netflixIncomingSuffix = "__incoming.csv"
    static let netflixArchiveChanged = Notification.Name("written.netflix.archive.changed")

    func stageNetflixDownload(_ download: URL, owner: String) throws -> ActivityReceipt {
        try Task.checkCancellation()
        guard AppConfig.rawArchiveEnabled, AppConfig.internalAPIReplayEnabled,
              SupabaseAuth.storedUserID == owner, !erasingOwners.contains(owner),
              let directory = Self.directory(for: owner) else { throw ActivityExportError.unavailable }
        try NetflixCSVDownload.validate(download)
        let id = UUID()
        let capturedAt = Date()
        let key = ReplayArchiveFormat.runKey(source: .netflixExport, id: id, startedAt: capturedAt)
        let manifest = ReplayArchiveFormat.manifestName(runKey: key)
        let incoming = directory.appendingPathComponent(key + Self.netflixIncomingSuffix)
        let file = try FileHandle(forWritingTo: download)
        defer { try? file.close() }
        try file.synchronize()
        try FileManager.default.setAttributes([
            .protectionKey: FileProtectionType.completeUntilFirstUserAuthentication,
            .modificationDate: capturedAt,
        ], ofItemAtPath: download.path)
        try FileManager.default.moveItem(at: download, to: incoming)

        // The intact file is recoverable even if iOS stops this process during
        // compression. Its filename fixes the archive ID across every retry.
        do {
            try saveNetflixStatus(.init(manifest: manifest, capturedAt: capturedAt), in: directory)
            try archiveNetflixDownload(incoming, owner: owner, id: id, manifest: manifest)
        } catch {
            count("netflix_archive_preparation_pending")
        }
        return ActivityReceipt(owner: owner, manifest: manifest)
    }

    func netflixDownloadIsSaved(_ receipt: ActivityReceipt) throws -> Bool {
        guard AccountScope.current == receipt.owner, !erasingOwners.contains(receipt.owner) else {
            throw CancellationError()
        }
        guard let directory = Self.directory(for: receipt.owner), let status = netflixStatus(in: directory) else {
            return false
        }
        return status.manifest == receipt.manifest && status.saved
    }

    private func netflixStatus(in directory: URL) -> NetflixArchiveStatus? {
        guard let data = try? Data(contentsOf: directory.appendingPathComponent("netflix-latest.json")) else { return nil }
        return try? JSONDecoder().decode(NetflixArchiveStatus.self, from: data)
    }

    private func saveNetflixStatus(_ status: NetflixArchiveStatus, in directory: URL) throws {
        try writeArchiveMetadata(status, to: directory.appendingPathComponent("netflix-latest.json"))
        NotificationCenter.default.post(name: Self.netflixArchiveChanged, object: nil)
    }

    private func confirmNetflixUpload(_ manifest: String, owner: String) throws {
        guard SupabaseAuth.storedUserID == owner, !erasingOwners.contains(owner),
              let directory = Self.directory(for: owner), var status = netflixStatus(in: directory),
              status.manifest == manifest else { return }
        status.saved = true
        try saveNetflixStatus(status, in: directory)
    }

    private func netflixDownloads(in directory: URL) -> [URL] {
        let files = (try? FileManager.default.contentsOfDirectory(at: directory,
                                                                includingPropertiesForKeys: [.contentModificationDateKey])) ?? []
        return files.filter {
            $0.lastPathComponent.hasPrefix(ReplayArchiveSource.netflixExport.filenamePrefix)
                && $0.lastPathComponent.hasSuffix(Self.netflixIncomingSuffix)
        }
    }

    private func recoverNetflixDownloads(owner: String) {
        guard let directory = Self.directory(for: owner) else { return }
        for incoming in netflixDownloads(in: directory) {
            let key = String(incoming.lastPathComponent.dropLast(Self.netflixIncomingSuffix.count))
            let rawID = String(key.dropFirst(ReplayArchiveSource.netflixExport.filenamePrefix.count))
            guard let id = UUID(uuidString: rawID) else { continue }
            let manifest = ReplayArchiveFormat.manifestName(runKey: key)
            let capturedAt = (try? incoming.resourceValues(forKeys: [.contentModificationDateKey]))?.contentModificationDate
                ?? .distantPast
            do {
                let last = netflixStatus(in: directory)
                if last?.manifest == manifest, last?.saved == true {
                    try FileManager.default.removeItem(at: incoming)
                    continue
                }
                if last == nil || capturedAt > (last?.capturedAt ?? .distantPast) {
                    try saveNetflixStatus(.init(manifest: manifest, capturedAt: capturedAt), in: directory)
                }
                try archiveNetflixDownload(incoming, owner: owner, id: id, manifest: manifest)
            } catch {
                count("netflix_archive_preparation_pending")
            }
        }
    }

    private func archiveNetflixDownload(_ incoming: URL, owner: String, id: UUID, manifest: String) throws {
        let manifestURL = incoming.deletingLastPathComponent().appendingPathComponent(manifest)
        if !FileManager.default.fileExists(atPath: manifestURL.path) {
            _ = try stageActivityCSV(incoming, source: .netflixExport, owner: owner, runID: id)
        }
        try FileManager.default.removeItem(at: incoming)
    }

    func stageActivityCSV(
        _ url: URL, source: ReplayArchiveSource, owner: String, coverage: String? = nil, runID: UUID = UUID()
    ) throws -> ActivityReceipt {
        try stageActivityCSV(url, source: source, owner: owner, coverage: coverage, runID: runID,
                             portraits: [], portraitFailures: 0)
    }

    private func stageActivityCSV(
        _ url: URL, source: ReplayArchiveSource, owner: String, coverage: String?, runID: UUID,
        portraits: [(OrderPortrait, URL)], portraitFailures: Int
    ) throws -> ActivityReceipt {
        guard url.pathExtension.lowercased() == "csv" else { throw ActivityExportError.chooseCSV }
        try Task.checkCancellation()
        guard source.isActivityExport, AppConfig.rawArchiveEnabled, AppConfig.internalAPIReplayEnabled,
              SupabaseAuth.storedUserID == owner, !erasingOwners.contains(owner) else {
            throw ActivityExportError.unavailable
        }
        let run = CaptureRun(id: runID, owner: owner, source: source, startedAt: Date())
        let manifestName = ReplayArchiveFormat.manifestName(runKey: run.key)
        var complete = false
        defer {
            if !complete {
                removeActivityRun(run)
            }
        }

        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        let file = try FileHandle(forReadingFrom: url)
        defer { try? file.close() }
        var digest = SHA256()
        var byteCount: Int64 = 0
        var pageCount = 0
        while let part = try file.read(upToCount: 1024 * 1024), !part.isEmpty {
            try Task.checkCancellation()
            pageCount += 1
            let page: [String: Any] = [
                "kind": "activity_csv_part",
                "source": source.rawValue,
                "capture_run_id": run.id.uuidString,
                "page_number": pageCount,
                "offset": byteCount,
                "body_bytes": part.count,
                "body_sha256": Self.activityChecksum(SHA256.hash(data: part)),
                "body_base64": part.base64EncodedString(),
            ]
            guard stageReplay(page, filename: ReplayArchiveFormat.pageName(runKey: run.key, number: pageCount),
                              source: source, owner: owner) else { throw ActivityExportError.unavailable }
            digest.update(data: part)
            byteCount += Int64(part.count)
        }
        guard byteCount > 0 else { throw ActivityExportError.emptyFile }
        try Task.checkCancellation()
        var manifest: [String: Any] = [
            "schema": "written-activity-csv-v1",
            "capture_status": "complete",
            "source": source.rawValue,
            "capture_run_id": run.id.uuidString,
            "finished_at": ISO8601DateFormatter().string(from: Date()),
            "page_count": pageCount,
            "original_file": [
                "content_type": "text/csv", "bytes": byteCount, "sha256": Self.activityChecksum(digest.finalize()),
            ],
        ]
        if let orderSource = OrderHistorySource.allCases.first(where: { $0.archiveSource == source }) {
            manifest["provenance"] = orderSource.archiveProvenance
            manifest["history_coverage"] = coverage
            if orderSource.includesPetProfiles {
                var portraitMetadata: [[String: Any]] = []
                for (portrait, url) in portraits {
                    portraitMetadata.append(try stagePortrait(portrait, file: url, run: run, pageCount: &pageCount))
                }
                manifest["pet_portraits"] = portraitMetadata
                manifest["pet_portrait_failures"] = portraitFailures
            }
        }
        guard stageReplay(manifest, filename: manifestName, source: source, owner: owner) else {
            throw ActivityExportError.unavailable
        }
        complete = true
        return ActivityReceipt(owner: owner, manifest: manifestName)
    }

    private func stagePortrait(_ portrait: OrderPortrait, file url: URL, run: CaptureRun,
                               pageCount: inout Int) throws -> [String: Any] {
        let file = try FileHandle(forReadingFrom: url)
        defer { try? file.close() }
        let firstPage = pageCount + 1
        var bytes: Int64 = 0
        var digest = SHA256()
        while let part = try file.read(upToCount: 1024 * 1024), !part.isEmpty {
            try Task.checkCancellation()
            pageCount += 1
            let page: [String: Any] = [
                "kind": "pet_portrait_part", "source": run.source.rawValue,
                "capture_run_id": run.id.uuidString, "page_number": pageCount, "offset": bytes,
                "body_bytes": part.count, "body_sha256": Self.activityChecksum(SHA256.hash(data: part)),
                "body_base64": part.base64EncodedString(),
            ]
            guard stageReplay(page, filename: ReplayArchiveFormat.pageName(runKey: run.key, number: pageCount),
                              source: run.source, owner: run.owner) else { throw ActivityExportError.unavailable }
            digest.update(data: part)
            bytes += Int64(part.count)
        }
        guard bytes > 0 else { throw ActivityExportError.unavailable }
        return [
            "pet_record_id": portrait.petRecordID, "pet_name": portrait.petName, "content_type": portrait.contentType,
            "first_page": firstPage, "page_count": pageCount - firstPage + 1,
            "bytes": bytes, "sha256": Self.activityChecksum(digest.finalize()),
        ]
    }

    private static func activityChecksum(_ digest: SHA256.Digest) -> String {
        digest.map { String(format: "%02x", $0) }.joined()
    }

    private func removeActivityRun(_ run: CaptureRun) {
        let prefix = run.key + "__"
        for file in staged(for: run.owner) where file.lastPathComponent.hasPrefix(prefix) {
            try? FileManager.default.removeItem(at: file)
        }
    }

    func activityExportIsQueued(_ receipt: ActivityReceipt) throws -> Bool {
        guard AccountScope.current == receipt.owner, !erasingOwners.contains(receipt.owner) else {
            throw CancellationError()
        }
        return staged(for: receipt.owner).contains { $0.lastPathComponent == receipt.manifest }
    }

    /// One HTTP response, exactly as it arrived.
    ///
    /// **Never throws and never fails a distillation.** An archive is worth less
    /// than the reading it is an archive of; a write error is counted in
    /// ``refusals`` and swallowed, on the same reasoning that makes
    /// `CALENDAR_CLASSIFIER_ARN` unset a deliberate off switch rather than an
    /// error.
    ///
    /// The request's URL is kept because a body is uninterpretable without the
    /// question that produced it — which `part=` was asked for, which `$select`,
    /// which page token. Headers are not kept: they carry the bearer token.
    func captureResponse(
        source: String,
        endpoint: String,
        request: URLRequest,
        data: Data
    ) async {
        guard AppConfig.rawArchiveEnabled else { return }
        let envelope: [String: Any] = [
            "schema": "written-raw-capture-v1",
            "kind": "http_response",
            "source": source,
            "endpoint": endpoint,
            // The query is the question; without it a page of fifty videos does
            // not say which fifty were asked for.
            "url": request.url?.absoluteString ?? endpoint,
            "method": request.httpMethod ?? "GET",
            "captured_at": ISO8601DateFormatter().string(from: Date()),
            "body_utf8": String(data: data, encoding: .utf8) ?? "",
            "body_bytes": data.count
        ]
        guard JSONSerialization.isValidJSONObject(envelope),
              let json = try? JSONSerialization.data(
                withJSONObject: envelope, options: [.sortedKeys]
              ) else {
            count("not_encodable:\(source)")
            return
        }
        await write(json, source: source, endpoint: endpoint)
    }

    /// One framework query, serialised whole.
    ///
    /// `objects` is what the caller read off the framework — every property it
    /// exposes, not the subset the distiller uses. That difference is the entire
    /// point: a field no distiller reads today is precisely the field a
    /// re-projection will want, and it is the one thing this archive can keep
    /// that `DistilledRecord` cannot.
    ///
    /// **The local-only refusals are applied before serialising, not after.**
    /// `health/biological_sex` never leaves the device — a protected
    /// characteristic, with `public.users.sex` already meaning the gender
    /// somebody *chose*. An archive that captured it and filtered on upload
    /// would put it in a file on disk that the Settings export then ships.
    /// **Takes bytes, not a dictionary, and that is a concurrency requirement
    /// rather than a style.** `[String: Any]` is not `Sendable`, so handing one
    /// across an actor boundary is a data race the compiler is right to refuse.
    /// `RawArchiveSerialiser.envelope` builds and encodes on the caller's side —
    /// which is also where the framework objects already live and where they
    /// must not escape to.
    func captureEncoded(source: String, endpoint: String, payload: Data) async {
        guard AppConfig.rawArchiveEnabled else { return }
        await write(payload, source: source, endpoint: endpoint)
    }

    // MARK: - Writing

    private func write(_ json: Data, source: String, endpoint: String) async {
        guard let squeezed = Self.gzip(json) else {
            count("not_compressible:\(source)")
            return
        }
        _ = stage(squeezed, filename: Self.name(source: source, endpoint: endpoint, at: Date()), source: source)
    }

    private func stage(
        _ bytes: Data, filename: String, source: String, owner expectedOwner: String? = nil,
        enforceSpoolLimit: Bool = true
    ) -> Bool {
        let owner = AccountScope.current
        guard expectedOwner == nil || expectedOwner == owner,
              !erasingOwners.contains(owner), let directory = Self.directory(for: owner) else {
            count("no_directory")
            return false
        }
        // **Refuse past the ceiling; never delete to make room.** Choosing
        // which of somebody's data to drop is not a decision a size limit
        // should be making, and a silently-pruned archive is worse than one
        // that stopped and said so.
        if enforceSpoolLimit {
            let queued = staged().filter { !ReplayArchiveFormat.isActivityExportObject($0.lastPathComponent) }
            if queued.reduce(0, { $0 + Self.fileSize($1) }) + bytes.count > AppConfig.rawArchiveMaxBytes {
                count("over_ceiling:\(source)")
                return false
            }
        }
        let url = directory.appendingPathComponent(filename)
        do {
            try bytes.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
            return true
        } catch {
            count("write_failed:\(source)")
            return false
        }
    }

    private func count(_ reason: String) {
        refusals[reason, default: 0] += 1
    }

    /// zlib through `Compression`, because a raw JSON archive is mostly repeated
    /// keys and compresses by roughly an order of magnitude. Returns nil rather
    /// than the original bytes on failure: an uncompressed file with a `.gz`
    /// name is worse than no file, since whatever reads the directory later will
    /// trust the extension.
    private static func gzip(_ data: Data) -> Data? {
        guard !data.isEmpty else { return nil }
        let capacity = max(data.count, 64)
        var output = Data(count: capacity)
        let written = output.withUnsafeMutableBytes { destination -> Int in
            guard let destinationBase = destination.bindMemory(to: UInt8.self).baseAddress
            else { return 0 }
            return data.withUnsafeBytes { source -> Int in
                guard let sourceBase = source.bindMemory(to: UInt8.self).baseAddress
                else { return 0 }
                return compression_encode_buffer(
                    destinationBase, capacity, sourceBase, data.count, nil, COMPRESSION_ZLIB
                )
            }
        }
        guard written > 0 else { return nil }
        return output.prefix(written)
    }

    // MARK: - Reading, for the export and the upload queue

    /// Every archived file for this account, newest last.
    func staged() -> [URL] { staged(for: AccountScope.current) }

    private func staged(for owner: String) -> [URL] {
        guard let directory = Self.directory(for: owner),
              let entries = try? FileManager.default.contentsOfDirectory(
                at: directory, includingPropertiesForKeys: nil
              ) else { return [] }
        return entries.filter { $0.pathExtension == "gz" }.sorted {
            $0.lastPathComponent < $1.lastPathComponent
        }
    }

    /// What the archive currently occupies, in bytes.
    ///
    /// **Reported rather than assumed.** An archive nobody sized is one that
    /// surprises somebody at five hundred users.
    func stagedBytes() -> Int {
        staged().reduce(0) { $0 + Self.fileSize($1) }
    }

    private static func fileSize(_ url: URL) -> Int {
        (try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? 0
    }

    // MARK: - Sending

    /// Upload everything staged, and delete each file only once it landed.
    ///
    /// **Delete-after-success, never before**, which is the property that makes
    /// the queue survive a bad connection: a file removed on a hopeful upload
    /// is a piece of somebody's data that no longer exists anywhere. Same shape
    /// as `PendingPhotoStore` — the disk is the queue and the queue outlives
    /// the app.
    ///
    /// Returns how many objects landed and how many were left for next time.
    @discardableResult
    func flush() async -> (sent: Int, remaining: Int) {
        let owner = AccountScope.current
        let reset = localReset[owner]
        guard !SyncService.hasPendingDisconnect(owner: owner) else { return (0, 0) }
        await flushReplayArchives()
        guard AccountScope.current == owner, reset == localReset[owner] else { return (0, 0) }
        let staged = staged(for: owner).filter { file in
            ReplayArchiveSource(filename: file.lastPathComponent) == nil
        }
        guard !staged.isEmpty else { return (0, 0) }
        guard let root = try? await ImportStorage.root(owner: owner),
              let token = await SupabaseAuth.shared.validAccessToken(),
              let userID = await SupabaseAuth.shared.userID, owner == userID, AccountScope.current == owner else {
            // **Not signed in is not a failure to record against the data.**
            // The files stay; the next launch tries again.
            count("not_signed_in")
            return (0, staged.count)
        }

        var sent = 0
        for file in staged {
            guard reset == localReset[owner] else { break }
            let path = "\(root)/\(file.lastPathComponent)"
            guard let url = URL(
                string: "\(AppConfig.supabaseURL.absoluteString)/storage/v1/object/\(Self.bucket)/\(path)"
            ) else {
                count("bad_upload_url")
                continue
            }
            var request = URLRequest(url: url)
            request.httpMethod = "POST"
            request.setValue(AppConfig.supabaseAnonKey, forHTTPHeaderField: "apikey")
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
            request.setValue("application/gzip", forHTTPHeaderField: "Content-Type")
            // The name carries a millisecond stamp, so a re-upload of the same
            // capture is the same object rather than a duplicate.
            request.setValue("true", forHTTPHeaderField: "x-upsert")
            guard let status = await upload(request, file: file, owner: owner), (200..<300).contains(status)
            else {
                count("upload_refused")
                continue
            }
            guard reset == localReset[owner] else { break }
            try? FileManager.default.removeItem(at: file)
            sent += 1
        }
        return (sent, staged.count - sent)
    }

    #if WRITTEN_INTERNAL_RECALL
    /// The source summary can arrive before its replay pages and manifest.
    func finishImports(owner: String) async -> PersonalityImportWindow.UploadState {
        guard AppConfig.rawArchiveEnabled else { return .ready }
        guard !Task.isCancelled, AccountScope.current == owner, !erasingOwners.contains(owner) else { return .blocked }
        if flushingReplayArchives.contains(owner) { return .transferring }
        await flushReplayArchives()
        guard !Task.isCancelled, AccountScope.current == owner, !erasingOwners.contains(owner) else { return .blocked }
        if flushingReplayArchives.contains(owner) { return .transferring }
        let unsent = staged(for: owner).contains { permittedReplaySource(for: $0) != nil }
        return unsent ? .blocked : .ready
    }
    #endif

    /// Retry from disk on launch, after collection, and when the network returns.
    /// A manifest follows every acknowledged page, including pages sent in an earlier session.
    func flushReplayArchives() async {
        guard AppConfig.rawArchiveEnabled, let owner = SupabaseAuth.storedUserID,
              !SyncService.hasPendingDisconnect(owner: owner),
              flushingReplayArchives.insert(owner).inserted else { return }
        let reset = localReset[owner]
        defer { flushingReplayArchives.remove(owner) }

        pruneUnfinishedActivityExports(owner: owner)
        if AppConfig.internalAPIReplayEnabled, !erasingOwners.contains(owner) {
            recoverNetflixDownloads(owner: owner)
            for orderSource in OrderHistorySource.allCases {
                do {
                    try recoverOrders(owner: owner, source: orderSource)
                } catch {
                    count("\(orderSource.rawValue)_checkpoint_recovery_failed")
                }
            }
        }
        guard !erasingOwners.contains(owner),
              staged(for: owner).contains(where: { permittedReplaySource(for: $0) != nil }),
              await SupabaseAuth.shared.currentUserID() == owner,
              let root = try? await ImportStorage.root(owner: owner),
              let token = await SupabaseAuth.shared.validAccessToken(), AccountScope.current == owner
        else { return }

        let directory = AppConfig.supabaseURL.appendingPathComponent("storage/v1/object")
            .appendingPathComponent(Self.bucket).appendingPathComponent(root)
        var attempted: Set<String> = []
        while !Task.isCancelled, AccountScope.current == owner, !erasingOwners.contains(owner), reset == localReset[owner] {
            let files = staged(for: owner)
            let pending = Set(files.map(\.lastPathComponent))
            guard let file = files.first(where: {
                let name = $0.lastPathComponent
                return !attempted.contains(name) && permittedReplaySource(for: $0) != nil
                    && ReplayArchiveFormat.canUpload(name, withPending: pending)
            }), let source = permittedReplaySource(for: file) else { return }
            let name = file.lastPathComponent
            attempted.insert(name)
            var request = URLRequest(url: directory.appendingPathComponent(name), timeoutInterval: 30)
            request.httpMethod = "POST"
            request.setValue(AppConfig.supabaseAnonKey, forHTTPHeaderField: "apikey")
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
            request.setValue("application/gzip", forHTTPHeaderField: "Content-Type")
            request.setValue("true", forHTTPHeaderField: "x-upsert")

            guard let status = await upload(request, file: file, owner: owner) else {
                count("upload_refused:\(source.rawValue)")
                return
            }
            guard reset == localReset[owner] else { return }
            if !(200..<300).contains(status) {
                count("upload_refused:\(source.rawValue)")
                if [401, 403, 429].contains(status) || status >= 500 { return }
                continue
            }
            do {
                if name.hasSuffix("__manifest.json.gz") {
                    if let orderSource = OrderHistorySource.allCases.first(where: { $0.archiveSource == source }) {
                        try confirmOrderUpload(name, owner: owner, source: orderSource)
                    }
                    if source == .netflixExport { try confirmNetflixUpload(name, owner: owner) }
                }
                try FileManager.default.removeItem(at: file)
            } catch {
                count("staged_cleanup_failed:\(source.rawValue)")
            }
        }
    }

    private func permittedReplaySource(for file: URL) -> ReplayArchiveSource? {
        let name = file.lastPathComponent
        if let source = ReplayArchiveSource.activityExports.first(where: { ReplayArchiveFormat.isRunObject(name, source: $0) }) {
            return source
        }
        if name.hasPrefix(ReplayArchiveSource.appleMusic.filenamePrefix) {
            return MusicAuthorization.currentStatus == .authorized ? .appleMusic : nil
        }
        if name.hasPrefix(ReplayArchiveSource.applePodcasts.filenamePrefix) {
            return MPMediaLibrary.authorizationStatus() == .authorized ? .applePodcasts : nil
        }
        if name.hasPrefix(ReplayArchiveSource.appleCalendar.filenamePrefix) {
            let status = EKEventStore.authorizationStatus(for: .event)
            if #available(iOS 17.0, *) { return status == .fullAccess ? .appleCalendar : nil }
            return status == .authorized ? .appleCalendar : nil
        }
        // Old remote calendar files were captured without field and privacy
        // filters. Only newly scoped runs enter this upload queue.
        if ReplayArchiveFormat.isRunObject(name, source: .googleCalendar) { return .googleCalendar }
        if ReplayArchiveFormat.isRunObject(name, source: .outlookCalendar) { return .outlookCalendar }
        if ReplayArchiveFormat.isRunObject(name, source: .duolingo) { return .duolingo }
        if let source = ReplayArchiveSource.streamingActivity.first(where: { ReplayArchiveFormat.isRunObject(name, source: $0) }) {
            return source
        }
        return ReplayArchiveSource(filename: name) == .youtube ? .youtube : nil
    }

    /// A file only becomes eligible for upload once its complete manifest
    /// exists. Remove parts left behind when iOS interrupted the local staging.
    private func pruneUnfinishedActivityExports(owner: String) {
        let files = staged(for: owner)
        let pending = Set(files.map(\.lastPathComponent))
        for file in files {
            if let manifest = ReplayArchiveFormat.activityManifest(for: file.lastPathComponent),
               !pending.contains(manifest) {
                try? FileManager.default.removeItem(at: file)
            }
        }
    }

    private func upload(_ request: URLRequest, file: URL, owner: String) async -> Int? {
        guard AccountScope.current == owner, !erasingOwners.contains(owner),
              !SyncService.hasPendingDisconnect(owner: owner),
              FileManager.default.fileExists(atPath: file.path)
        else { return nil }
        let uploadID = UUID()
        let task = Task {
            let result = try? await URLSession.shared.upload(for: request, fromFile: file)
            return (result?.1 as? HTTPURLResponse)?.statusCode
        }
        activeUploads[uploadID] = (owner, task)
        defer { activeUploads.removeValue(forKey: uploadID) }
        return await task.value
    }

    /// The accepted reset already retired all cloud files. Drop local files
    /// immediately and invalidate suspended flushes before allowing a reconnect.
    func discardLocalImports(owner: String) -> String? {
        localReset[owner] = UUID()
        for upload in activeUploads.values where upload.owner == owner {
            upload.task.cancel()
        }
        forget(owner: owner)
        do {
            try FileManager.default.removeItem(at: Self.archiveURL(for: owner))
        } catch CocoaError.fileNoSuchFile {
            return nil
        } catch {
            return "Couldn’t remove the archive queued on this device. Try disconnecting again."
        }
        return nil
    }

    /// Single-source erasure stays limited to the active folder.
    func eraseCurrentAccount(source: ReplayArchiveSource) async -> String? {
        guard let owner = SupabaseAuth.storedUserID, let root = try? await ImportStorage.root(owner: owner) else {
            return "Sign in to erase the cloud archive."
        }
        guard erasingOwners.insert(owner).inserted else { return "Archive erasure is already running." }
        defer { erasingOwners.remove(owner) }

        let uploads = activeUploads.values.filter { $0.owner == owner }.map(\.task)
        forget(owner: owner, source: source)
        for task in uploads {
            // An in-flight request may have committed even when removed locally.
            // Wait for it to settle before listing the server's objects.
            _ = await task.value
        }
        return await Self.eraseStorageObjects(owner: owner, root: root, filenamePrefix: source.filenamePrefix)
    }

    private static func eraseStorageObjects(owner: String, root: String, filenamePrefix: String) async -> String? {
        guard await SupabaseAuth.shared.currentUserID() == owner,
              let token = await SupabaseAuth.shared.validAccessToken(), AccountScope.current == owner
        else { return "Could not authenticate the archive erasure." }

        let base = AppConfig.supabaseURL.appendingPathComponent("storage/v1/object")
        let listURL = base.appendingPathComponent("list").appendingPathComponent(bucket)
        let deleteURL = base.appendingPathComponent(bucket)
        var previous: Set<String> = []
        var offset = 0
        while AccountScope.current == owner {
            do {
                let body = try await storageJSON(url: listURL, method: "POST", token: token,
                                                 payload: ["prefix": "\(root)/", "limit": 100, "offset": offset,
                                                           "sortBy": ["column": "name", "order": "asc"]])
                guard let objects = try JSONSerialization.jsonObject(with: body) as? [[String: Any]] else {
                    return "Could not read the archived object list."
                }
                if objects.isEmpty { return nil }
                let keys = Set(objects.compactMap { object -> String? in
                    guard let name = object["name"] as? String, !name.isEmpty, !name.contains("/"),
                          object["id"] is String
                    else { return nil }
                    return "\(root)/\(name)"
                })
                guard keys.count == objects.count else {
                    return "Could not verify the archived object list."
                }
                let matchingKeys = keys.filter { $0.hasPrefix("\(root)/\(filenamePrefix)") }
                if matchingKeys.isEmpty {
                    if objects.count < 100 { return nil }
                    offset += objects.count
                    continue
                }
                guard matchingKeys != previous else {
                    return "Could not verify that the archived objects were erased."
                }
                _ = try await storageJSON(url: deleteURL, method: "DELETE", token: token,
                                          payload: ["prefixes": matchingKeys.sorted()])
                previous = matchingKeys
            } catch {
                return "The archive storage service refused erasure. Try disconnecting again."
            }
        }
        return "The account changed while the cloud archive was being erased."
    }

    private static func storageJSON(url: URL, method: String, token: String, payload: [String: Any]) async throws -> Data {
        var request = URLRequest(url: url, timeoutInterval: 30)
        request.httpMethod = method
        request.setValue(AppConfig.supabaseAnonKey, forHTTPHeaderField: "apikey")
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONSerialization.data(withJSONObject: payload)
        let (data, response) = try await URLSession.shared.data(for: request)
        guard (200..<300).contains((response as? HTTPURLResponse)?.statusCode ?? 0) else {
            throw URLError(.badServerResponse)
        }
        return data
    }

    /// Erase this account's archive. Called by *Disconnect all*, by account
    /// deletion, and by sign-out — **a deletion control names every place or it
    /// is not finished**, and this is a third place beside `public` and the
    /// vault.
    func forget(owner: String = AccountScope.current, source: ReplayArchiveSource? = nil) {
        captures = captures.filter { _, capture in
            capture.run.owner != owner || (source != nil && capture.run.source != source)
        }
        for url in staged(for: owner) {
            if source == nil || url.lastPathComponent.hasPrefix(source?.filenamePrefix ?? "") {
                try? FileManager.default.removeItem(at: url)
            }
        }
        for orderSource in OrderHistorySource.allCases where source == nil || source == orderSource.archiveSource {
            orderCaptures.removeValue(forKey: OrderCaptureKey(owner: owner, source: orderSource))
            if let files = OrderFiles(owner: owner, source: orderSource) {
                files.removeCheckpoint()
                try? FileManager.default.removeItem(at: files.status)
            }
        }
        if source == nil || source == .netflixExport, let directory = Self.directory(for: owner) {
            for download in netflixDownloads(in: directory) { try? FileManager.default.removeItem(at: download) }
            try? FileManager.default.removeItem(at: directory.appendingPathComponent("netflix-latest.json"))
        }
        if source == nil { refusals = [:] }
    }
}
