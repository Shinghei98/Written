import Foundation

enum NetflixCSVDownload {
    enum DownloadError: LocalizedError {
        case invalidExport

        var errorDescription: String? { "Netflix did not return a viewing-history CSV." }
    }

    /// Reuse the exact GET selected in the signed-in profile. Other controls
    /// may generate a CSV in the browser and are kept on WebKit's download path.
    static func canHandOff(_ request: URLRequest, from page: URL?) -> Bool {
        guard let url = request.url, let host = url.host?.lowercased(),
              NetflixViewingHistoryPage.isExportURL(url), NetflixViewingHistoryPage.isViewingActivity(page),
              host == page?.host?.lowercased(), request.httpMethod == "GET",
              request.httpBody == nil, request.httpBodyStream == nil else { return false }
        return true
    }

    static func download(from url: URL, cookies: [HTTPCookie], userAgent: String) async throws -> URL {
        guard NetflixViewingHistoryPage.isExportURL(url), let host = url.host?.lowercased(), !userAgent.isEmpty else {
            throw DownloadError.invalidExport
        }
        let allowsURL: @Sendable (URL) -> Bool = {
            $0.host?.lowercased() == host && NetflixViewingHistoryPage.isExportURL($0)
        }
        guard let session = TransientWebSession.make(
            cookies: cookies, domains: [host, "netflix.com"], allowsURL: allowsURL
        ) else { throw DownloadError.invalidExport }
        defer { session.invalidateAndCancel() }
        var request = URLRequest(url: url, timeoutInterval: 30)
        request.setValue(userAgent, forHTTPHeaderField: "User-Agent")
        request.setValue("text/csv,application/octet-stream;q=0.9,*/*;q=0.5", forHTTPHeaderField: "Accept")
        let (temporary, response) = try await session.download(for: request)
        defer { try? FileManager.default.removeItem(at: temporary) }
        try Task.checkCancellation()
        guard response.url.map(allowsURL) == true, isCSV(response) else { throw DownloadError.invalidExport }
        try validate(temporary)
        let file = try stagingDestination()
        do {
            try FileManager.default.moveItem(at: temporary, to: file)
            try FileManager.default.setAttributes([.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication],
                                                  ofItemAtPath: file.path)
            return file
        } catch {
            try? FileManager.default.removeItem(at: file.deletingLastPathComponent())
            throw error
        }
    }

    static func stagingDestination() throws -> URL {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false,
                                               attributes: [.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication])
        return directory.appendingPathComponent("NetflixViewingHistory.csv")
    }

    static func isCSV(_ response: URLResponse, filename: String? = nil) -> Bool {
        if let http = response as? HTTPURLResponse, !(200..<300).contains(http.statusCode) { return false }
        switch response.mimeType?.lowercased() {
        case "text/csv", "application/csv", "text/comma-separated-values": return true
        case "application/octet-stream", "application/vnd.ms-excel", "text/plain", nil:
            let name = filename ?? response.suggestedFilename ?? ""
            return (name as NSString).pathExtension.lowercased() == "csv"
        default: return false
        }
    }

    /// Netflix's export has a two-column header. Check just that header so
    /// a login or error page mislabeled as CSV cannot become an archive.
    static func validate(_ url: URL) throws {
        let file = try FileHandle(forReadingFrom: url)
        defer { try? file.close() }
        guard let prefix = try file.read(upToCount: 4096), !prefix.isEmpty else {
            throw DownloadError.invalidExport
        }
        let text: String
        if prefix.starts(with: [0xff, 0xfe]) || prefix.starts(with: [0xfe, 0xff]) {
            let littleEndian = prefix.first == 0xff
            let bytes = [UInt8](prefix.dropFirst(2))
            let units = stride(from: 0, to: bytes.count - bytes.count % 2, by: 2).map { offset in
                let first = UInt16(bytes[offset])
                let second = UInt16(bytes[offset + 1])
                return littleEndian ? first | (second << 8) : (first << 8) | second
            }
            text = String(decoding: units, as: UTF16.self)
        } else {
            text = String(decoding: prefix, as: UTF8.self)
        }
        let header = (text.split(omittingEmptySubsequences: false, whereSeparator: \.isNewline).first ?? "")
            .trimmingCharacters(in: CharacterSet.whitespaces.union(CharacterSet(charactersIn: "\u{feff}")))
        let fields = #/(?:"[^"<>\x00]+"|[^,";\x00<>]+)\s*[,;]\s*(?:"[^"<>\x00]+"|[^,";\x00<>]+)/#
        guard !header.hasPrefix("{"), !header.hasPrefix("["),
              header.wholeMatch(of: fields) != nil else { throw DownloadError.invalidExport }
    }
}
