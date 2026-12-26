import CryptoKit
import Foundation

/// A capture has one CSV, followed by zero or more linked pet portraits.
/// The manifest is the last object staged and the last object uploaded.
enum ActivityArchive {
    enum Failure: Error { case emptyCSV, emptyPortrait }

    struct Portrait: Codable {
        let filename: String
        let petRecordID: [String]
        let petName: String
        let contentType: String
    }

    static func stage(csv: URL, source: ReplayArchiveSource, runID: UUID, coverage: String?,
                      portraits: [(Portrait, URL)], portraitFailures: Int,
                      emit: ([String: Any], String) throws -> Void) throws {
        let key = ReplayArchiveFormat.runKey(source: source, id: runID, startedAt: .now)
        var page = 0

        func checksum(_ digest: SHA256.Digest) -> String {
            digest.map { String(format: "%02x", $0) }.joined()
        }

        // Offsets restart per file. Page numbers continue across file boundaries.
        func stageFile(_ url: URL, kind: String) throws -> (bytes: Int64, sha256: String) {
            let file = try FileHandle(forReadingFrom: url)
            defer { try? file.close() }
            var offset: Int64 = 0
            var digest = SHA256()
            while let part = try file.read(upToCount: 1024 * 1024), !part.isEmpty {
                try Task.checkCancellation()
                page += 1
                try emit([
                    "kind": kind, "source": source.rawValue, "capture_run_id": runID.uuidString,
                    "page_number": page, "offset": offset, "body_bytes": part.count,
                    "body_sha256": checksum(SHA256.hash(data: part)), "body_base64": part.base64EncodedString()
                ], ReplayArchiveFormat.pageName(runKey: key, number: page))
                digest.update(data: part)
                offset += Int64(part.count)
            }
            return (offset, checksum(digest.finalize()))
        }

        let original = try stageFile(csv, kind: "activity_csv_part")
        guard original.bytes > 0 else { throw Failure.emptyCSV }
        try Task.checkCancellation()
        var manifest: [String: Any] = [
            "schema": "written-activity-csv-v1", "capture_status": "complete",
            "source": source.rawValue, "capture_run_id": runID.uuidString,
            "finished_at": ISO8601DateFormatter().string(from: Date()),
            // The reader uses this count only for the CSV.
            "page_count": page,
            "original_file": ["content_type": "text/csv", "bytes": original.bytes, "sha256": original.sha256]
        ]
        if let orders = OrderHistorySource.allCases.first(where: { $0.archiveSource == source }) {
            manifest["provenance"] = orders.archiveProvenance
            manifest["history_coverage"] = coverage
            if orders.includesPetProfiles {
                var metadata = [[String: Any]]()
                for (portrait, file) in portraits {
                    let first = page + 1
                    let photo = try stageFile(file, kind: "pet_portrait_part")
                    guard photo.bytes > 0 else { throw Failure.emptyPortrait }
                    metadata.append([
                        "pet_record_id": portrait.petRecordID, "pet_name": portrait.petName,
                        "content_type": portrait.contentType, "first_page": first, "page_count": page - first + 1,
                        "bytes": photo.bytes, "sha256": photo.sha256
                    ])
                }
                manifest["pet_portraits"] = metadata
                manifest["pet_portrait_failures"] = portraitFailures
            }
        }
        try Task.checkCancellation()
        try emit(manifest, ReplayArchiveFormat.manifestName(runKey: key))
    }
}
