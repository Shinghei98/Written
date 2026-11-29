import BrowserKit
import UIKit

/// **Safari's history handed over by the system** (owner, 2026-11-28) —
/// BrowserKit's browser-data exchange, iOS 26.4+. Written asks
/// (`requestImport`), the person picks Safari and approves the transfer in
/// Apple's own flow, and the system returns to Written with an
/// `NSUserActivity` of type `BEBrowserDataExchangeImportActivity` carrying a
/// token; `importBrowserData(token:)` then streams the records. No export
/// file, no Files app, no picker.
///
/// What arrives is what the person approved: history visits (URL, title,
/// last visit, visit count, whether it loaded), bookmarks, reading list and
/// extensions. History goes through the same cleaning as the export route —
/// queries, fragments and private addresses gone before anything is kept.
@available(iOS 26.4, *)
enum SafariBrowserImport {
    /// Asks the system to start an import. Returns false if the system
    /// refused (an entitlement, a region, an unsupported device) — the caller
    /// falls back to the export file.
    @MainActor
    static func request() async -> Bool {
        let manager = BEBrowserDataImportManager(scene: Self.scene)
        do {
            _ = try await manager.requestImport(for: BEImportMetadata(supportForImportFromFiles: false))
            return true
        } catch {
            let ns = error as NSError
            SafariImportBroker.shared.lastRequestError = "\(ns.localizedDescription) [\(ns.domain) \(ns.code)]"
            print("[SafariImport] refused:", ns.domain, ns.code, ns.localizedDescription, ns.userInfo)
            return false
        }
    }

    /// Reads everything the token unlocks into rows.
    @MainActor
    static func records(token: UUID, collectedAt: Date) async throws -> [DistilledRecord] {
        let manager = BEBrowserDataImportManager(scene: Self.scene)
        var visits: [[String: Any]] = []
        var others: [DistilledRecord] = []
        var source = "Safari"
        for try await item in manager.importBrowserData(token: token) {
            if let name = item.sourceApplicationLocalizedName { source = name }
            switch item {
            case let visit as BEBrowserDataHistoryVisit:
                guard visit.loadedSuccessfully else { continue }
                var entry: [String: Any] = [
                    "url": visit.url.absoluteString,
                    "visit_count": Int(visit.visitCount),
                    "latest_visit_time": visit.dateOfLastVisit.timeIntervalSince1970,
                ]
                if let title = visit.title { entry["title"] = title }
                visits.append(entry)
            case let bookmark as BEBrowserDataBookmark:
                guard !bookmark.isFolder, let url = bookmark.url?.absoluteString,
                      let page = SafariHistoryDistiller.clean(url) else { continue }
                others.append(DistilledRecord(
                    source: "safari", dataType: "bookmark", itemID: page,
                    name: bookmark.title.isEmpty ? (URL(string: page)?.host ?? page) : bookmark.title,
                    creator: URL(string: page)?.host ?? "", detail: "Bookmarked",
                    extra: "url=\(escape(page))", collectedAt: collectedAt))
            case let item as BEBrowserDataReadingListItem:
                guard let page = SafariHistoryDistiller.clean(item.url.absoluteString) else { continue }
                others.append(DistilledRecord(
                    source: "safari", dataType: "reading_list", itemID: page,
                    name: item.title.isEmpty ? (URL(string: page)?.host ?? page) : item.title,
                    creator: URL(string: page)?.host ?? "", detail: "On the reading list",
                    extra: "url=\(escape(page))", collectedAt: collectedAt))
            case let ext as BEBrowserDataExtension:
                others.append(DistilledRecord(
                    source: "safari", dataType: "extension", itemID: ext.identifier,
                    name: ext.displayName, creator: ext.developerName, detail: "Safari extension",
                    extra: "store_id=\(ext.storeIdentifier)", collectedAt: collectedAt))
            default:
                continue
            }
        }
        var records: [DistilledRecord] = []
        if !visits.isEmpty {
            let json = try JSONSerialization.data(withJSONObject: ["history": visits])
            records = try SafariHistoryDistiller.records(from: [json], collectedAt: collectedAt)
        }
        records += others
        guard !records.isEmpty else { throw SafariHistoryDistiller.SafariError.noHistory }
        _ = source
        return records
    }

    private static func escape(_ s: String) -> String {
        s.replacingOccurrences(of: ";", with: "%3B").replacingOccurrences(of: "=", with: "%3D")
    }

    @MainActor
    private static var scene: UIWindowScene? {
        UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first
    }
}

/// Carries the import token from the scene's user activity to whoever is
/// waiting for it — or keeps it, if the transfer was started from Safari's
/// side and nobody asked.
@MainActor
final class SafariImportBroker {
    static let shared = SafariImportBroker()
    static let activityType = "BEBrowserDataExchangeImportActivity"

    private var waiting: CheckedContinuation<UUID?, Never>?
    private(set) var unsolicited: UUID?
    var lastRequestError: String?

    func deliver(_ activity: NSUserActivity) {
        let raw = activity.userInfo?["BEBrowserDataExchangeImportToken"]
        let token = (raw as? UUID) ?? (raw as? NSUUID).map { $0 as UUID } ?? (raw as? String).flatMap(UUID.init(uuidString:))
        guard let token else { return }
        if let waiting {
            self.waiting = nil
            waiting.resume(returning: token)
        } else {
            unsolicited = token
        }
    }

    /// Waits for the token, giving up after `timeout` (nil).
    func awaitToken(timeout: UInt64 = 900_000_000_000) async -> UUID? {
        if let token = unsolicited { unsolicited = nil; return token }
        return await withCheckedContinuation { continuation in
            waiting?.resume(returning: nil)
            waiting = continuation
            Task { [weak self] in
                try? await Task.sleep(nanoseconds: timeout)
                guard let self, let waiting = self.waiting else { return }
                self.waiting = nil
                waiting.resume(returning: nil)
            }
        }
    }

    func takeUnsolicited() -> UUID? {
        defer { unsolicited = nil }
        return unsolicited
    }
}
