// swiftc -D WRITTEN_INTERNAL_RECALL Written/Services/PhotoManifest.swift tools/test_photo_manifest.swift -o /tmp/photo-manifest
import Foundation

@main enum PhotoManifestTests {
    typealias Row = PhotoManifest.Row

    private final class ObjectStore: URLProtocol {
        override class func canInit(with request: URLRequest) -> Bool { true }
        override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
        override func startLoading() {
            precondition(request.httpMethod == "GET" && request.value(forHTTPHeaderField: "x-upsert") == nil)
            precondition(request.value(forHTTPHeaderField: "Authorization") == "Bearer synthetic")
            let url = request.url!
            let status = url.lastPathComponent == "missing" ? 404 : 200
            let response = HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: nil)!
            client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: Data([0xff, 0xd8, 0xff, 0xd9]))
            client?.urlProtocolDidFinishLoading(self)
        }
        override func stopLoading() {}
    }

    static func checkRevisions() async throws {
        let id = "same-photo/L0/001"
        let legacy = "712c558500bca95ddeb4b5267333dd9b.jpg"
        let first = Date(timeIntervalSince1970: 1)
        let next = Date(timeIntervalSince1970: 2)
        let new = PhotoObject(identifier: id, modified: first, receipts: [:])
        precondition(new.file == "935fb144d5a9984064e898827966d4e0.jpg" && !new.confirmed)
        let oldReceipt = [legacy: new.revision]
        let old = PhotoObject(identifier: id, modified: first, receipts: oldReceipt)
        precondition(old.file == legacy && old.confirmed)
        let adopted = PhotoObject(identifier: id, modified: first, receipts: [:], pending: [old.transfer])
        precondition(adopted.transfer == old.transfer && !adopted.confirmed)
        let edited = PhotoObject(identifier: id, modified: next, receipts: oldReceipt, pending: [old.transfer])
        precondition(edited.file == "9290a24e008b3f6f204b4f1a726fcd1e.jpg" && !edited.confirmed)
        let newer = PhotoObject(identifier: id, modified: next, receipts: [new.file: new.revision])
        precondition(newer.transfer == edited.transfer && !newer.confirmed)
        let stale = PhotoObject(identifier: id, modified: next, receipts: oldReceipt, pending: [legacy + "|" + edited.revision])
        precondition(stale.transfer == edited.transfer)
        let receipts = [legacy: new.revision, edited.file: edited.revision]
        let retry = PhotoObject(identifier: id, modified: next, receipts: receipts)
        precondition(retry.confirmed && retry.transfer == edited.transfer)
        precondition(PhotoObject(identifier: id, modified: first, receipts: receipts).file == legacy)
        precondition(PhotoObject(identifier: id, modified: nil, receipts: receipts).file != legacy)
        precondition(PhotoObject(identifier: id + "x", modified: next, receipts: receipts).file != edited.file)

        precondition(PhotoObject.isConflict(400) && PhotoObject.isConflict(409) && !PhotoObject.isConflict(503))
        let configuration = URLSessionConfiguration.ephemeral
        configuration.protocolClasses = [ObjectStore.self]
        let session = URLSession(configuration: configuration)
        let path = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { session.invalidateAndCancel(); try? FileManager.default.removeItem(at: path) }
        var request = URLRequest(url: URL(string: "https://example.invalid/object")!)
        request.httpMethod = "POST"
        request.setValue("Bearer synthetic", forHTTPHeaderField: "Authorization")
        try Data([0xff, 0xd8, 0xff, 0xd9]).write(to: path)
        let equal = await PhotoObject.matchesStoredCopy(request, file: path, session: session)
        request.url = URL(string: "https://example.invalid/missing")!
        let missing = await PhotoObject.matchesStoredCopy(request, file: path, session: session)
        request.url = URL(string: "https://example.invalid/object")!
        try Data([0xff, 0xd8, 0x00, 0xd9]).write(to: path)
        let changed = await PhotoObject.matchesStoredCopy(request, file: path, session: session)
        precondition(equal && !missing && !changed)
        print("Revision-specific names, legacy receipts, in-flight adoption and conflict checks passed.")
    }

    static func check(_ count: Int, step: Int = 1) async throws {
        let total = count * step
        let confirmed = Set(stride(from: 0, to: total, by: step))
        var staged = [Int]()
        var ids = Set<UUID>()
        var pages = 0
        let snapshot = try await PhotoManifest.snapshot(assetCount: total, rows: { range in
            precondition(range.count <= 500)
            return range.filter(confirmed.contains).map { ["id": $0] }
        }, stage: { id, page, rows in
            precondition(page == pages && !rows.isEmpty && rows.count <= 500)
            precondition(staged.count == page * 500)
            ids.insert(id)
            staged += rows.map { $0["id"] as! Int }
            pages += 1
        })
        precondition(JSONSerialization.isValidJSONObject(snapshot))
        precondition(snapshot["count"] as? Int == count)
        precondition(snapshot["selection"] as? String == "visible-library-v1")
        precondition(snapshot["visibility"] as? String == "visible-only-v1")
        if count <= 500 {
            precondition(ids.isEmpty && snapshot["snapshot_id"] == nil)
            precondition(snapshot["photos_still_to_upload"] as? Int == 0)
            staged = (snapshot["photos"] as! [Row]).map { $0["id"] as! Int }
        } else {
            precondition(ids.count == 1 && snapshot["photos"] == nil)
            precondition(snapshot["snapshot_id"] as? String == ids.first!.uuidString.lowercased())
            precondition(snapshot["page_count"] as? Int == pages && pages == (count + 499) / 500)
        }
        precondition(staged == confirmed.sorted())
    }

    static func main() async throws {
        try await checkRevisions()
        for n in [0, 1, 128, 499, 500, 501, 1_000, 1_025, 5_000, 5_001, 50_000] {
            try await check(n)
            try await check(n, step: 3)
        }
        let inventory = PhotoManifest.inventory(owner: "owner", photos: [], pages: [["count": 1], ["count": 500]],
                                                count: 501, missing: 372)
        precondition(inventory["photos"] == nil && inventory["count"] as? Int == 501)
        precondition(inventory["photos_still_to_upload"] as? Int == 372)
        precondition((inventory["pages"] as? [Row])?.count == 2)
        let flat = PhotoManifest.inventory(owner: "owner", photos: [["id": 1]], pages: [], count: 1, missing: 0)
        precondition(flat["pages"] == nil && (flat["photos"] as? [Row])?.count == 1)

        // A page failure must never turn a truncated snapshot into a request.
        do {
            _ = try await PhotoManifest.snapshot(assetCount: 1_250, rows: { $0.map { ["id": $0] } },
                                                  stage: { _, page, _ in
                if page == 1 { throw CancellationError() }
            })
            preconditionFailure("Unexpectedly finalized a partial snapshot")
        } catch is CancellationError {}
        print("Full and sparse photo snapshots from 0 through 50,000, inventories and interruption passed.")
    }
}
