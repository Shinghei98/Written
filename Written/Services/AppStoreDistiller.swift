import UIKit

/// **App Store — which popular apps are on this phone** (owner, 2026-11-28):
/// every kind of app, not only games, though it sits in the Games branch.
///
/// iOS has no API that lists installed apps. What it allows is asking whether a
/// particular app could open a link (`canOpenURL`) — **only for the URL schemes
/// this app declares in `LSApplicationQueriesSchemes`, and only fifty of
/// them**. So this checks a fixed list: the fifty apps in
/// `AppStoreProbeList`, picked from the market charts by
/// `tools/app_store_probes.py`. A "yes" means that app is installed; an app
/// outside the list cannot be seen at all, and the rows say so by recording
/// how many were checked.
///
/// On the phone, instant, no permission sheet, no network: nothing is read
/// from the apps themselves, only whether each is present.
struct AppStoreDistiller {
    enum AppStoreError: LocalizedError {
        case noneFound
        var errorDescription: String? {
            "None of the \(AppStoreProbeList.probes.count) popular apps Written can check for are on this phone."
        }
    }

    @MainActor
    func distill() throws -> [DistilledRecord] {
        let collectedAt = Date()
        var records: [DistilledRecord] = []
        for probe in AppStoreProbeList.probes {
            guard let url = URL(string: probe.scheme), UIApplication.shared.canOpenURL(url) else { continue }
            let fields: [String: Any] = [
                "bundle_id": probe.bundleID, "app_store_id": probe.appStoreID,
                "url_scheme": probe.scheme, "sector": probe.sector, "chart_markets": probe.markets,
                "best_chart_rank": probe.bestRank, "scheme_evidence": probe.evidence,
                "checked_of": AppStoreProbeList.probes.count,
            ]
            records.append(DistilledRecord(
                source: "app_store",
                dataType: probe.sector == "Games" ? "installed_game" : "installed_app",
                itemID: probe.bundleID, name: probe.name, creator: probe.sector, detail: "Installed",
                extra: ExtraFields.make(fields), collectedAt: collectedAt))
        }
        guard !records.isEmpty else { throw AppStoreError.noneFound }
        return records
    }
}
