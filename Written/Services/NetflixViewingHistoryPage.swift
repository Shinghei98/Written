import Foundation

enum NetflixViewingHistoryPage {
    static let url = URL(string: "https://www.netflix.com/settings/viewing-history")!
    private static let paths = ["/viewingactivity", "/settings/viewed", "/settings/viewing-history"]

    static func isNetflix(_ url: URL?) -> Bool {
        guard let url, url.scheme == "https", url.user == nil, url.password == nil,
              url.port == nil || url.port == 443, let host = url.host?.lowercased() else { return false }
        return host == "netflix.com" || host.hasSuffix(".netflix.com")
    }

    static func isViewingActivity(_ url: URL?) -> Bool {
        guard let url, isNetflix(url) else { return false }
        return paths.contains { url.path == $0 || url.path.hasPrefix($0 + "/") }
    }

    static func isExportURL(_ url: URL?) -> Bool {
        isNetflix(url) && url?.path == "/viewingactivitycsv"
    }

    static func isDownloadOrigin(_ url: URL?) -> Bool {
        guard let url else { return false }
        if url.scheme == "blob" {
            return isNetflix(URL(string: String(url.absoluteString.dropFirst("blob:".count))))
        }
        return isNetflix(url)
    }

    static let script = #"""
    (() => {
        const paths = \#(paths);
        const labels = new Set([
            "download all", "descargar todo", "baixar tudo", "tout télécharger",
            "alle herunterladen", "scarica tutto", "tümünü indir",
            "全部下载", "全部下載", "すべてダウンロード", "모두 다운로드",
            "ladda ner alla", "alles downloaden", "pobierz wszystko", "unduh semua",
        ]);
        let started = false;
        const isNetflix = url => url.protocol === "https:"
            && (url.hostname === "netflix.com" || url.hostname.endsWith(".netflix.com"))
            && !url.username && !url.password && (!url.port || url.port === "443");

        function tryDownload() {
            if (started || document.readyState !== "complete" || !isNetflix(location)
                || !paths.some(path => location.pathname === path || location.pathname.startsWith(path + "/"))) {
                return;
            }
            const controls = [...document.querySelectorAll("a[href], button, [role=button]")].filter(control =>
                control.getClientRects().length && getComputedStyle(control).visibility === "visible"
                && !control.closest("[hidden], [inert], [aria-disabled=true], :disabled"));
            const links = controls.filter(control => control instanceof HTMLAnchorElement
                && isNetflix(control) && control.pathname === "/viewingactivitycsv");
            const named = controls.filter(control => {
                if (control instanceof HTMLAnchorElement) {
                    if (!(isNetflix(control) || (control.protocol === "blob:"
                        && control.origin === location.origin))) return false;
                }
                const label = value => (value || "").trim().replace(/\s+/g, " ").toLowerCase();
                return labels.has(label(control.getAttribute("aria-label"))) || labels.has(label(control.textContent))
                    || /(?:^|[-_])download[-_]?all(?:$|[-_])/i.test(control.getAttribute("data-uia") || "");
            });
            const matches = links.length ? links : named;
            if (matches.length === 1) {
                started = true;
                observer.disconnect();
                matches[0].click();
            }
        }

        const observer = new MutationObserver(tryDownload);
        observer.observe(document, {
            childList: true, subtree: true, characterData: true, attributes: true,
            attributeFilter: ["aria-disabled", "aria-label", "data-uia", "disabled", "hidden", "href"],
        });
        window.addEventListener("load", tryDownload);
        window.addEventListener("popstate", tryDownload);
        tryDownload();
    })();
    """#
}
