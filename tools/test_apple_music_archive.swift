import Foundation

/// Runs without a MusicKit entitlement or live network. Compile with
/// AppleMusicPages.swift and AppleMusicArchiveFormat.swift.
@main
enum TestAppleMusicArchive {
    static func main() async throws {
        try await followsEveryPage()
        try await rejectsInvalidLinks()
        try await preservesMalformedBody()
        try checksGzipAndManifestOrder()
        print("Apple Music archive checks passed")
    }

    private static let path = "/v1/me/library/songs?limit=100&include=catalog"

    private static func followsEveryPage() async throws {
        var sent: [Data] = []
        var captured: [Data] = []
        let items = try await AppleMusicPages.read(path: path) { request in
            let components = URLComponents(url: request.url!, resolvingAgainstBaseURL: false)!
            let fields = Dictionary(uniqueKeysWithValues: (components.queryItems ?? []).map { ($0.name, $0.value) })
            precondition(fields["include"] == "catalog" && fields["limit"] == "100")
            let index = sent.count
            var json: [String: Any] = ["data": [["id": "fixture-\(index)"]]]
            if index < 11 { json["next"] = "?offset=\((index + 1) * 100)" }
            let body = try JSONSerialization.data(withJSONObject: json)
            sent.append(body)
            return body
        } capture: { _, body in
            captured.append(body)
        }
        precondition(items.count == 12 && sent == captured)
    }

    private static func rejectsInvalidLinks() async throws {
        for (link, expected) in [
            ("https://example.com/v1/me/library/songs", AppleMusicPages.Failure.invalidContinuation),
            ("/v1/me/library/artists", .invalidContinuation),
            ("?include=catalog&limit=100", .repeatedContinuation),
        ] {
            var requests = 0
            do {
                _ = try await AppleMusicPages.read(path: path) { _ in
                    requests += 1
                    return try JSONSerialization.data(withJSONObject: ["data": [], "next": link])
                } capture: { _, _ in }
                preconditionFailure("bad continuation was accepted")
            } catch let failure as AppleMusicPages.Failure {
                precondition(failure == expected && requests == 1)
            }
        }
    }

    private static func preservesMalformedBody() async throws {
        let original = Data("[\"離線\"]".utf8)
        var saved: Data?
        do {
            _ = try await AppleMusicPages.read(path: path) { _ in original } capture: { _, body in saved = body }
            preconditionFailure("missing response object accepted")
        } catch AppleMusicPages.Failure.invalidResponse {
            precondition(saved == original)
        }
    }

    private static func checksGzipAndManifestOrder() throws {
        let runID = UUID()
        let page = AppleMusicArchiveFormat.pageName(runID: runID, number: 1)
        let unrelated = AppleMusicArchiveFormat.pageName(runID: UUID(), number: 1)
        let manifest = AppleMusicArchiveFormat.manifestName(runID: runID)
        precondition(AppleMusicArchiveFormat.canUpload(page, withPending: [page, manifest]))
        precondition(!AppleMusicArchiveFormat.canUpload(manifest, withPending: [page, manifest]))
        precondition(AppleMusicArchiveFormat.canUpload(manifest, withPending: [manifest, unrelated]))

        let body = Data("{\"data\":[{\"attributes\":{\"name\":\"夜曲 🎵\"}}]}\n".utf8)
        guard let compressed = AppleMusicArchiveFormat.gzip(body) else { preconditionFailure("gzip failed") }
        let file = FileManager.default.temporaryDirectory.appendingPathComponent("\(runID).json.gz")
        defer { try? FileManager.default.removeItem(at: file) }
        try compressed.write(to: file)
        let process = Process()
        let output = Pipe()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/gzip")
        process.arguments = ["-dc", file.path]
        process.standardOutput = output
        try process.run()
        let roundTrip = output.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        precondition(process.terminationStatus == 0 && roundTrip == body)
    }
}
