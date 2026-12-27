import CryptoKit
import Foundation

/// Storage keys are immutable across edits. The receipt file keeps its
/// original "filename revision" format, including pre-upgrade entries.
struct PhotoObject {
    let file: String
    let revision: String
    let confirmed: Bool
    var transfer: String { "\(file)|\(revision)" }

    init(identifier: String, modified: Date?, receipts: [String: String], pending: Set<String> = []) {
        let revision = String((modified?.timeIntervalSince1970 ?? 0).bitPattern, radix: 16)
        self.revision = revision
        let legacy = Self.name(identifier)
        if receipts[legacy] == revision {
            file = legacy
        } else {
            let versioned = Self.name(identifier + "\u{0}" + revision)
            // Only adopt a matching old task if it cannot replace a
            // confirmed object. New transfers always use versioned keys.
            if !pending.isEmpty, receipts[legacy] == nil, receipts[versioned] == nil,
               pending.contains("\(legacy)|\(revision)"), !pending.contains("\(versioned)|\(revision)") {
                file = legacy
            } else {
                file = versioned
            }
        }
        confirmed = receipts[file] == revision
    }

    private static let hex = Array("0123456789abcdef".utf8)

    private static func name(_ input: String) -> String {
        let digest = SHA256.hash(data: Data(input.utf8))
        var bytes = [UInt8]()
        bytes.reserveCapacity(32)
        for byte in digest.prefix(16) {
            bytes.append(hex[Int(byte >> 4)])
            bytes.append(hex[Int(byte & 15)])
        }
        return String(decoding: bytes, as: UTF8.self) + ".jpg"
    }

    static func isConflict(_ status: Int) -> Bool { status == 400 || status == 409 }

    /// A lost acknowledgement can leave the object present with no local
    /// receipt. Never overwrite it or treat an error alone as success.
    static func matchesStoredCopy(_ request: URLRequest, file: URL, session: URLSession) async -> Bool {
        guard !Task.isCancelled, let bytes = try? Data(contentsOf: file), !bytes.isEmpty,
              let url = request.url, let auth = request.value(forHTTPHeaderField: "Authorization") else { return false }
        var read = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 10)
        read.setValue(auth, forHTTPHeaderField: "Authorization")
        read.setValue(request.value(forHTTPHeaderField: "apikey"), forHTTPHeaderField: "apikey")
        guard let (body, response) = try? await session.data(for: read),
              (response as? HTTPURLResponse)?.statusCode == 200 else { return false }
        return body == bytes
    }
}

enum PhotoManifest {
    static let policy = "visible-library-v1"
    static let visibility = "visible-only-v1"
    static let pageSize = 500
    typealias Row = [String: Any]
    typealias Stage = (UUID, Int, [Row]) async throws -> Void

    static func inventory(owner: String, photos: [Row], pages: [Row], count: Int, missing: Int) -> Row {
        var body: Row = ["visibility": visibility, "photos_still_to_upload": missing]
        #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
        body["selection"] = policy
        body["count"] = count
        #endif
        if pages.isEmpty {
            body["photos"] = photos
        } else {
            body["schema"] = "written-photo-manifest-v2"
            body["owner_id"] = owner
            body["pages"] = pages
            body["count"] = count
        }
        return body
    }

    static func ready(_ photos: [Row]) -> Row {
        ["selection": policy, "visibility": visibility, "photos_still_to_upload": 0,
         "count": photos.count, "photos": photos]
    }

    /// Pack only confirmed rows. Small snapshots take one request. For
    /// larger ones, only the final descriptor can start an investigation.
    static func snapshot(assetCount: Int, rows: (Range<Int>) throws -> [Row], stage: Stage) async throws -> Row {
        let id = UUID()
        var page = 0
        var buffer: [Row] = []
        for start in stride(from: 0, to: assetCount, by: pageSize) {
            try Task.checkCancellation()
            buffer += try rows(start..<min(start + pageSize, assetCount))
            if buffer.count > pageSize {
                try await stage(id, page, Array(buffer.prefix(pageSize)))
                buffer.removeFirst(pageSize)
                page += 1
            }
        }
        guard page > 0 else { return ready(buffer) }
        try Task.checkCancellation()
        try await stage(id, page, buffer)
        return ["selection": policy, "visibility": visibility, "snapshot_id": id.uuidString.lowercased(),
                "count": page * pageSize + buffer.count, "page_count": page + 1]
    }
}
