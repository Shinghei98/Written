import SwiftUI
import WebKit

/// Downloads only the export offered by Netflix's viewing-activity page.
struct NetflixViewingHistoryBrowser: UIViewRepresentable {
    let onDownloading: () -> Void
    let onDownload: (URL, ContinuedWork?) -> Void
    let onFailure: () -> Void

    func makeCoordinator() -> Coordinator {
        Coordinator(onDownloading: onDownloading, onDownload: onDownload, onFailure: onFailure)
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
        let onDownloading: () -> Void
        let onDownload: (URL, ContinuedWork?) -> Void
        let onFailure: () -> Void
        private var download: WKDownload?
        private var destination: URL?
        private var nativeTask: Task<Void, Never>?
        private var attemptedNative = false
        private var fallbackURL: URL?
        private var work: ContinuedWork?
        private var finished = false
        private var mainNavigationFromActivity = false

        init(
            onDownloading: @escaping () -> Void,
            onDownload: @escaping (URL, ContinuedWork?) -> Void,
            onFailure: @escaping () -> Void
        ) {
            self.onDownloading = onDownloading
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
            let retryingInBrowser = fallbackURL != nil && url == fallbackURL
            if retryingInBrowser || (mainNavigationFromActivity &&
                NetflixViewingHistoryPage.isDownloadOrigin(url) &&
                (action.shouldPerformDownload || NetflixViewingHistoryPage.isExportURL(url))) {
                guard !finished, nativeTask == nil, download == nil else {
                    decisionHandler(.cancel)
                    return
                }
                fallbackURL = nil
                if #available(iOS 26, *), !attemptedNative,
                   NetflixCSVDownload.canHandOff(action.request, from: sourceURL), let url {
                    decisionHandler(.cancel)
                    startNativeDownload(url, originalRequest: action.request, in: webView)
                } else {
                    beginDownload()
                    decisionHandler(.download)
                }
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
               (isOfficialExport || fromViewingActivity), NetflixCSVDownload.isCSV(response) {
                guard !finished, nativeTask == nil, download == nil else {
                    decisionHandler(.cancel)
                    return
                }
                beginDownload()
                decisionHandler(.download)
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

        private func startNativeDownload(_ url: URL, originalRequest: URLRequest, in webView: WKWebView) {
            attemptedNative = true
            beginDownload()
            nativeTask = Task { [weak self, weak webView] in
                guard let self, let webView else { return }
                do {
                    let cookies = await webView.configuration.websiteDataStore.httpCookieStore.allCookies()
                    try Task.checkCancellation()
                    let userAgent = try await webView.evaluateJavaScript("navigator.userAgent") as? String ?? ""
                    let file = try await NetflixCSVDownload.download(from: url, cookies: cookies, userAgent: userAgent)
                    guard !finished, !Task.isCancelled else {
                        try? FileManager.default.removeItem(at: file.deletingLastPathComponent())
                        return
                    }
                    nativeTask = nil
                    downloaded(file)
                } catch {
                    guard !finished, !Task.isCancelled else { return }
                    if UIApplication.shared.applicationState != .active {
                        work?.report(0.1, subtitle: "Open Written to finish the Netflix download")
                        if UIApplication.shared.applicationState != .active {
                            for await _ in NotificationCenter.default.notifications(named: UIApplication.didBecomeActiveNotification) {
                                break
                            }
                        }
                    }
                    guard !finished, !Task.isCancelled else { return }
                    nativeTask = nil
                    fallbackURL = url
                    work?.report(0.15, subtitle: "Waiting for the Netflix CSV")
                    webView.load(originalRequest)
                }
            }
        }

        private func beginDownload() {
            guard work == nil else { return }
            work = ContinuedWork.begin(
                "netflix", title: "Importing Netflix history", subtitle: "Downloading the viewing-history CSV",
                reportsProgress: true, continues: UIApplication.shared.applicationState == .active
            ) { [weak self] in
                guard let self, !self.finished else { return }
                self.fail()
            }
            work?.report(0.1)
            onDownloading()
        }

        private func accept(_ download: WKDownload) {
            guard self.download == nil, nativeTask == nil, !finished else {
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
                  NetflixCSVDownload.isCSV(response, filename: suggestedFilename)
            else {
                completionHandler(nil)
                if self.download === download { fail() }
                return
            }
            do {
                let file = try NetflixCSVDownload.stagingDestination()
                destination = file
                completionHandler(file)
            } catch {
                completionHandler(nil)
                fail()
            }
        }

        func downloadDidFinish(_ download: WKDownload) {
            guard self.download === download, let destination else { return }
            self.destination = nil
            self.download = nil
            downloaded(destination)
        }

        private func downloaded(_ file: URL) {
            finished = true
            let activeWork = work
            work = nil
            activeWork?.report(0.75, subtitle: "Preparing the CSV")
            onDownload(file, activeWork)
        }

        func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
            if self.download === download { fail() }
        }

        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
            let failure = error as NSError
            if failure.domain == NSURLErrorDomain, failure.code != NSURLErrorCancelled,
               download == nil, nativeTask == nil, !finished { fail() }
        }

        private func fail() {
            cancel()
            onFailure()
        }

        func cancel() {
            finished = true
            nativeTask?.cancel()
            nativeTask = nil
            work?.end(success: false)
            work = nil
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
