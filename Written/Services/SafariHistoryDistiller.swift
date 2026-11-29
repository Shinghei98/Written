import Compression
import SafariServices
import UIKit
import UniformTypeIdentifiers

/// **Safari — Lifestyle's third source** (owner, 2026-11-28).
///
/// iOS gives no app a way to read Safari's history. What it gives (iOS 18.2+)
/// is Safari's own **Export Browsing Data**, and (iOS 26+) an API that opens
/// that screen (`SFSafariSettings.openExportBrowsingDataSettings`); below 26
/// Written names the path instead. So connecting is:
/// Written opens Safari's Export, the person exports History to Files, comes
/// back, and Written offers the file picker at once. A few taps, no password,
/// nothing read that the person did not export themselves.
///
/// - The export is a **ZIP** (or a `History*.json` already unpacked); the
///   reader below opens it on the phone — iOS ships no unzip — and parses any
///   list of entries carrying a `url`, tolerant of the field names, since the
///   schema is not documented.
/// - **Query strings and fragments are dropped** before anything is kept:
///   they are where sign-in tokens, searches and session ids live. Local and
///   private addresses are dropped whole.
/// - What a site *is* is for the ontology to decide later, never guessed here.
struct SafariHistoryDistiller {
    enum SafariError: LocalizedError {
        case cancelled
        case unsupported
        case noHistory
        case unreadable(String)

        var errorDescription: String? {
            switch self {
            case .cancelled: return "Choosing the Safari export was cancelled."
            case .unsupported: return "Exporting Safari history needs iOS 18.2 or later."
            case .noHistory: return "That export has no Safari history in it. Choose History when exporting."
            case .unreadable(let why): return "Couldn't read that Safari export (\(why))."
            }
        }
    }

    /// The most-visited pages kept; every site is kept regardless.
    static let maxPages = 5_000

    /// **The system's transfer first** (`SafariBrowserImport`, iOS 26.4+):
    /// pick Safari, approve, back in Written — no file. The export file below
    /// is the fallback when the system refuses or the phone is older.
    @MainActor
    func distill() async throws -> [DistilledRecord] {
        if #available(iOS 26.4, *), await SafariBrowserImport.request() {
            guard let token = await SafariImportBroker.shared.awaitToken() else { throw SafariError.cancelled }
            return try await SafariBrowserImport.records(token: token, collectedAt: Date())
        }
        // A test build says why the system refused, so a phone test settles
        // whether the transfer needs an entitlement this app lacks.
        if BuildKind.isBeta, let why = SafariImportBroker.shared.lastRequestError {
            await Self.tell(title: "Safari transfer unavailable", message: "\(why)\n\nUsing Safari's export instead.")
        }
        return try await distillFromExport()
    }

    @MainActor
    private static func tell(title: String, message: String) async {
        await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
            let alert = UIAlertController(title: title, message: message, preferredStyle: .alert)
            alert.addAction(UIAlertAction(title: "OK", style: .default) { _ in continuation.resume() })
            guard let presenter = WebHistoryImporter.topViewController() else { continuation.resume(); return }
            presenter.present(alert, animated: true)
        }
    }

    /// A transfer Safari started on its own side, delivered with no one asking.
    @MainActor
    func distill(token: UUID) async throws -> [DistilledRecord] {
        guard #available(iOS 26.4, *) else { throw SafariError.unsupported }
        return try await SafariBrowserImport.records(token: token, collectedAt: Date())
    }

    @MainActor
    private func distillFromExport() async throws -> [DistilledRecord] {
        guard #available(iOS 18.2, *) else { throw SafariError.unsupported }
        // Safari's Export screen first; the picker as soon as the person is back.
        if #available(iOS 26.0, *) {
            try? await SFSafariSettings.openExportBrowsingDataSettings()
            await Self.waitUntilActiveAgain()
        } else {
            try await Self.explainExport()
        }
        let url = try await SafariExportPicker.pick()
        let data = try Self.readSecurityScoped(url)
        let histories = try Self.historyJSONs(in: data, name: url.lastPathComponent)
        return try Self.records(from: histories, collectedAt: Date())
    }

    // MARK: Coming back from Settings

    /// **Polled, never listened for.** Settings can take the screen before a
    /// listener is attached, so waiting for "resigned" then "active" could miss
    /// both and sit on a ten-minute fallback while the watering spun. The
    /// application state cannot be missed: wait (briefly) for Written to leave
    /// the screen, then for it to be back.
    @MainActor
    private static func waitUntilActiveAgain() async {
        let app = UIApplication.shared
        for _ in 0..<30 where app.applicationState == .active {
            try? await Task.sleep(nanoseconds: 100_000_000)
        }
        while app.applicationState != .active {
            try? await Task.sleep(nanoseconds: 250_000_000)
        }
        try? await Task.sleep(nanoseconds: 400_000_000)
    }

    /// Below iOS 26 no app can open that screen, so say where it is.
    @MainActor
    private static func explainExport() async throws {
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
            let alert = UIAlertController(
                title: "Export your Safari history",
                message: "In Settings, open Apps › Safari › Export, choose History, and save it to Files. Then come back and choose that file.",
                preferredStyle: .alert)
            alert.addAction(UIAlertAction(title: "Cancel", style: .cancel) { _ in continuation.resume(throwing: SafariError.cancelled) })
            alert.addAction(UIAlertAction(title: "Choose File", style: .default) { _ in continuation.resume() })
            guard let presenter = WebHistoryImporter.topViewController() else {
                continuation.resume(throwing: SafariError.unreadable("no window"))
                return
            }
            presenter.present(alert, animated: true)
        }
    }

    private static func readSecurityScoped(_ url: URL) throws -> Data {
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        do { return try Data(contentsOf: url) } catch { throw SafariError.unreadable("couldn't open the file") }
    }

    // MARK: The export

    /// Every history JSON in the export: the file itself, or each
    /// `History*.json` inside the ZIP (one per Safari profile).
    static func historyJSONs(in data: Data, name: String) throws -> [Data] {
        if data.starts(with: [0x50, 0x4B, 0x03, 0x04]) {
            let entries = try ZipReader.entries(data)
            let histories = entries.filter {
                let file = ($0.name as NSString).lastPathComponent.lowercased()
                return file.hasSuffix(".json") && file.contains("history")
            }
            guard !histories.isEmpty else { throw SafariError.noHistory }
            return try histories.map { try ZipReader.contents(of: $0, in: data) }
        }
        return [data]
    }

    private struct Visit { var title: String; var visits: Int; var last: Date? }

    static func records(from histories: [Data], collectedAt: Date) throws -> [DistilledRecord] {
        var pages: [String: Visit] = [:]
        for json in histories {
            guard let object = try? JSONSerialization.jsonObject(with: json) else {
                throw SafariError.unreadable("not JSON")
            }
            for entry in Self.entries(in: object) {
                guard let raw = entry["url"] as? String, let page = Self.clean(raw) else { continue }
                let visits = (entry["visit_count"] as? Int) ?? (entry["visitCount"] as? Int) ?? 1
                let last = Self.date(entry)
                var v = pages[page] ?? Visit(title: "", visits: 0, last: nil)
                v.visits += visits
                if let title = entry["title"] as? String, !title.isEmpty { v.title = title }
                if let last, last > (v.last ?? .distantPast) { v.last = last }
                pages[page] = v
            }
        }
        guard !pages.isEmpty else { throw SafariError.noHistory }

        let month = DateFormatter()
        month.locale = Locale(identifier: "en_US_POSIX")
        month.dateFormat = "MMM yyyy"
        let iso = ISO8601DateFormatter()

        var sites: [String: (visits: Int, pages: Int, last: Date?)] = [:]
        for (page, v) in pages {
            let host = URL(string: page)?.host ?? page
            var s = sites[host] ?? (0, 0, nil)
            s.visits += v.visits
            s.pages += 1
            if let last = v.last, last > (s.last ?? .distantPast) { s.last = last }
            sites[host] = s
        }

        var records: [DistilledRecord] = []
        for (host, s) in sites.sorted(by: { $0.value.visits != $1.value.visits ? $0.value.visits > $1.value.visits : $0.key < $1.key }) {
            var extra = "visits=\(s.visits);pages=\(s.pages)"
            if let last = s.last { extra += ";last_visit=\(iso.string(from: last))" }
            records.append(DistilledRecord(
                source: "safari", dataType: "visited_site", itemID: host, name: host, creator: "",
                detail: "\(s.visits) visit\(s.visits == 1 ? "" : "s")", extra: extra, collectedAt: collectedAt))
        }
        let ranked = pages.sorted { $0.value.visits != $1.value.visits ? $0.value.visits > $1.value.visits : $0.key < $1.key }
        for (page, v) in ranked.prefix(maxPages) {
            let host = URL(string: page)?.host ?? ""
            var extra = "url=\(page.replacingOccurrences(of: ";", with: "%3B").replacingOccurrences(of: "=", with: "%3D"));visits=\(v.visits)"
            if let last = v.last { extra += ";last_visit=\(iso.string(from: last))" }
            records.append(DistilledRecord(
                source: "safari", dataType: "visited_page", itemID: page,
                name: v.title.isEmpty ? host : v.title, creator: host,
                detail: v.last.map { "\(v.visits) visit\(v.visits == 1 ? "" : "s"), last \(month.string(from: $0))" }
                    ?? "\(v.visits) visit\(v.visits == 1 ? "" : "s")",
                extra: extra, collectedAt: collectedAt))
        }
        return records
    }

    /// Any array of objects carrying a `url`, wherever it sits.
    private static func entries(in object: Any) -> [[String: Any]] {
        if let array = object as? [[String: Any]], array.contains(where: { $0["url"] is String }) { return array }
        if let dict = object as? [String: Any] {
            for key in ["history", "History", "items", "entries"] {
                if let found = dict[key].map(entries(in:)), !found.isEmpty { return found }
            }
            return dict.values.flatMap { entries(in: $0) }
        }
        if let array = object as? [Any] { return array.flatMap { entries(in: $0) } }
        return []
    }

    private static func date(_ entry: [String: Any]) -> Date? {
        for key in ["time_usec", "latest_visit_time_usec", "visit_time_usec", "last_visit_time_usec"] {
            if let n = entry[key] as? Double { return Date(timeIntervalSince1970: n / 1_000_000) }
        }
        for key in ["latest_visit_time", "visit_time", "last_visit_time", "lastVisited"] {
            if let n = entry[key] as? Double {
                // Seconds, milliseconds or microseconds since 1970, by size.
                let s = n > 1e14 ? n / 1e6 : (n > 1e11 ? n / 1e3 : n)
                return Date(timeIntervalSince1970: s)
            }
            if let s = entry[key] as? String, let d = ISO8601DateFormatter().date(from: s) { return d }
        }
        return nil
    }

    /// The page without its query or fragment, or nil for anything that is not
    /// a public web page.
    static func clean(_ raw: String) -> String? {
        guard var parts = URLComponents(string: raw), let scheme = parts.scheme?.lowercased(),
              scheme == "http" || scheme == "https", let host = parts.host?.lowercased(), !host.isEmpty else { return nil }
        if host == "localhost" || host.hasSuffix(".local") || host.hasSuffix(".localhost")
            || host.allSatisfy({ $0.isNumber || $0 == "." || $0 == ":" }) || host.contains(":") { return nil }
        parts.query = nil
        parts.fragment = nil
        parts.user = nil
        parts.password = nil
        parts.host = host
        return parts.string
    }
}

// MARK: - Picking the file

@MainActor
private final class SafariExportPicker: NSObject, UIDocumentPickerDelegate {
    private var continuation: CheckedContinuation<URL, Error>?
    private static var current: SafariExportPicker?

    static func pick() async throws -> URL {
        let picker = SafariExportPicker()
        current = picker
        defer { current = nil }
        return try await withCheckedThrowingContinuation { continuation in
            picker.continuation = continuation
            let controller = UIDocumentPickerViewController(forOpeningContentTypes: [.zip, .json], asCopy: true)
            controller.delegate = picker
            controller.allowsMultipleSelection = false
            guard let presenter = WebHistoryImporter.topViewController() else {
                continuation.resume(throwing: SafariHistoryDistiller.SafariError.unreadable("no window"))
                return
            }
            presenter.present(controller, animated: true)
        }
    }

    func documentPicker(_ controller: UIDocumentPickerViewController, didPickDocumentsAt urls: [URL]) {
        if let url = urls.first { continuation?.resume(returning: url) } else {
            continuation?.resume(throwing: SafariHistoryDistiller.SafariError.cancelled)
        }
        continuation = nil
    }

    func documentPickerWasCancelled(_ controller: UIDocumentPickerViewController) {
        continuation?.resume(throwing: SafariHistoryDistiller.SafariError.cancelled)
        continuation = nil
    }
}

// MARK: - A minimal ZIP reader

/// Enough of ZIP to open Safari's export: the central directory, stored and
/// deflated entries (raw DEFLATE through Apple's Compression framework).
enum ZipReader {
    struct Entry { let name: String; let method: UInt16; let compressedSize: Int; let size: Int; let localOffset: Int }

    private static func u16(_ d: Data, _ o: Int) -> Int { Int(d[d.startIndex + o]) | Int(d[d.startIndex + o + 1]) << 8 }
    private static func u32(_ d: Data, _ o: Int) -> Int { u16(d, o) | u16(d, o + 2) << 16 }

    static func entries(_ d: Data) throws -> [Entry] {
        // End of central directory: scan back from the end for its signature.
        guard d.count >= 22 else { throw SafariHistoryDistiller.SafariError.unreadable("not a ZIP") }
        var eocd = -1
        var i = d.count - 22
        while i >= max(0, d.count - 65_557) {
            if u32(d, i) == 0x06054b50 { eocd = i; break }
            i -= 1
        }
        guard eocd >= 0 else { throw SafariHistoryDistiller.SafariError.unreadable("no ZIP directory") }
        let count = u16(d, eocd + 10)
        var p = u32(d, eocd + 16)
        var out: [Entry] = []
        for _ in 0..<count {
            guard p + 46 <= d.count, u32(d, p) == 0x02014b50 else { break }
            let method = UInt16(u16(d, p + 10))
            let csize = u32(d, p + 20), size = u32(d, p + 24)
            let nlen = u16(d, p + 28), xlen = u16(d, p + 30), clen = u16(d, p + 32)
            let local = u32(d, p + 42)
            let nameData = d.subdata(in: (d.startIndex + p + 46)..<(d.startIndex + p + 46 + nlen))
            let name = String(data: nameData, encoding: .utf8) ?? ""
            out.append(Entry(name: name, method: method, compressedSize: csize, size: size, localOffset: local))
            p += 46 + nlen + xlen + clen
        }
        return out
    }

    static func contents(of e: Entry, in d: Data) throws -> Data {
        let o = e.localOffset
        guard o + 30 <= d.count, u32(d, o) == 0x04034b50 else { throw SafariHistoryDistiller.SafariError.unreadable("damaged ZIP") }
        let start = o + 30 + u16(d, o + 26) + u16(d, o + 28)
        guard start + e.compressedSize <= d.count else { throw SafariHistoryDistiller.SafariError.unreadable("damaged ZIP") }
        let body = d.subdata(in: (d.startIndex + start)..<(d.startIndex + start + e.compressedSize))
        switch e.method {
        case 0: return body
        case 8:
            var out = Data(count: max(e.size, 1))
            let written = out.withUnsafeMutableBytes { dst in
                body.withUnsafeBytes { src in
                    compression_decode_buffer(
                        dst.bindMemory(to: UInt8.self).baseAddress!, e.size,
                        src.bindMemory(to: UInt8.self).baseAddress!, body.count, nil, COMPRESSION_ZLIB)
                }
            }
            guard written == e.size else { throw SafariHistoryDistiller.SafariError.unreadable("couldn't unpack") }
            return out
        default:
            throw SafariHistoryDistiller.SafariError.unreadable("unsupported ZIP compression")
        }
    }
}
