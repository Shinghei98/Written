import SwiftUI
import WebKit

/// Downloads only the export offered by Netflix's viewing-activity page.
struct NetflixViewingHistoryBrowser: UIViewRepresentable {
    let onDownload: (URL) -> Void
    let onFailure: () -> Void

    func makeCoordinator() -> Coordinator {
        Coordinator(onDownload: onDownload, onFailure: onFailure)
    }

    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.mediaTypesRequiringUserActionForPlayback = .all
        config.userContentController.addUserScript(WKUserScript(
            source: NetflixViewingHistoryPage.script, injectionTime: .atDocumentStart,
            forMainFrameOnly: true, in: .world(name: "written-netflix-export")
        ))
        let browser = WKWebView(frame: .zero, configuration: config)
        browser.navigationDelegate = context.coordinator
        browser.load(URLRequest(url: NetflixViewingHistoryPage.url))
        return browser
    }

    func updateUIView(_ browser: WKWebView, context: Context) {}

    static func dismantleUIView(_ browser: WKWebView, coordinator: Coordinator) {
        browser.navigationDelegate = nil
        browser.stopLoading()
        coordinator.cancel()
    }

    @MainActor
    final class Coordinator: NSObject, WKNavigationDelegate, WKDownloadDelegate {
        let onDownload: (URL) -> Void
        let onFailure: () -> Void
        private var download: WKDownload?
        private var destination: URL?
        private var finished = false
        private var mainNavigationFromActivity = false

        init(onDownload: @escaping (URL) -> Void, onFailure: @escaping () -> Void) {
            self.onDownload = onDownload
            self.onFailure = onFailure
        }

        func webView(
            _ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
            decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
        ) {
            if action.targetFrame?.isMainFrame == false {
                decisionHandler(.allow)
                return
            }

            let url = action.request.url
            let sourceURL = action.sourceFrame.request.url
            mainNavigationFromActivity = action.sourceFrame.isMainFrame
                && NetflixViewingHistoryPage.isViewingActivity(sourceURL)
            if mainNavigationFromActivity,
               NetflixViewingHistoryPage.isDownloadOrigin(url),
               action.shouldPerformDownload || NetflixViewingHistoryPage.isExportURL(url) {
                decisionHandler(finished || download != nil ? .cancel : .download)
            } else if NetflixViewingHistoryPage.isNetflix(url) {
                if action.targetFrame == nil, action.navigationType == .linkActivated {
                    webView.load(action.request)
                    decisionHandler(.cancel)
                } else {
                    decisionHandler(.allow)
                }
            } else {
                decisionHandler(.cancel)
            }
        }

        func webView(
            _ webView: WKWebView, decidePolicyFor navigation: WKNavigationResponse,
            decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void
        ) {
            guard navigation.isForMainFrame else {
                decisionHandler(.allow)
                return
            }
            let response = navigation.response
            let isOfficialExport = NetflixViewingHistoryPage.isExportURL(response.url)
            let fromViewingActivity = mainNavigationFromActivity || NetflixViewingHistoryPage.isViewingActivity(webView.url)
            if NetflixViewingHistoryPage.isDownloadOrigin(response.url),
               (isOfficialExport || fromViewingActivity), Self.isCSV(response) {
                decisionHandler(finished || download != nil ? .cancel : .download)
            } else {
                decisionHandler(NetflixViewingHistoryPage.isNetflix(response.url) && navigation.canShowMIMEType
                                ? .allow : .cancel)
            }
        }

        func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
            accept(download)
        }

        func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
            accept(download)
        }

        private func accept(_ download: WKDownload) {
            guard self.download == nil, !finished else {
                download.cancel { _ in }
                return
            }
            self.download = download
            download.delegate = self
        }

        func download(
            _ download: WKDownload, willPerformHTTPRedirection response: HTTPURLResponse,
            newRequest request: URLRequest, decisionHandler: @escaping (WKDownload.RedirectPolicy) -> Void
        ) {
            let allowed = self.download === download && NetflixViewingHistoryPage.isNetflix(request.url)
            decisionHandler(allowed ? .allow : .cancel)
            if !allowed, self.download === download { fail() }
        }

        func download(
            _ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
            completionHandler: @escaping (URL?) -> Void
        ) {
            guard self.download === download, NetflixViewingHistoryPage.isDownloadOrigin(response.url),
                  Self.isCSV(response, filename: suggestedFilename)
            else {
                completionHandler(nil)
                if self.download === download { fail() }
                return
            }
            do {
                let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
                try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false,
                                                       attributes: [.protectionKey: FileProtectionType.complete])
                let file = directory.appendingPathComponent("NetflixViewingHistory.csv")
                destination = file
                completionHandler(file)
            } catch {
                completionHandler(nil)
                fail()
            }
        }

        private static func isCSV(_ response: URLResponse, filename: String? = nil) -> Bool {
            if let http = response as? HTTPURLResponse, !(200..<300).contains(http.statusCode) {
                return false
            }
            switch response.mimeType?.lowercased() {
            case "text/csv", "application/csv", "text/comma-separated-values": return true
            case "application/octet-stream", "application/vnd.ms-excel", "text/plain", nil:
                let name = filename ?? response.suggestedFilename ?? ""
                return (name as NSString).pathExtension.lowercased() == "csv"
            default: return false
            }
        }

        func downloadDidFinish(_ download: WKDownload) {
            guard self.download === download, let destination else { return }
            self.destination = nil
            self.download = nil
            finished = true
            onDownload(destination)
        }

        func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
            if self.download === download { fail() }
        }

        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
            let failure = error as NSError
            if failure.domain == NSURLErrorDomain, failure.code != NSURLErrorCancelled, download == nil, !finished { fail() }
        }

        private func fail() {
            cancel()
            onFailure()
        }

        func cancel() {
            finished = true
            let pending = download
            download = nil
            pending?.delegate = nil
            pending?.cancel { _ in }
            if let destination {
                try? FileManager.default.removeItem(at: destination.deletingLastPathComponent())
                self.destination = nil
            }
        }
    }
}
