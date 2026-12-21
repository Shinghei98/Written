import UIKit
import WebKit

/// **Sign in on the service's own page, inside Written, and read the history
/// once** — how Netflix and Crunchyroll connect (owner, 2026-11-28). Neither has
/// a public API (Netflix retired its own in 2014).
///
/// **The first connection is the service's own sign-in page, typed into by the
/// person** (owner, 2026-11-28: "shelf connect shows a netflix sign in sheet,
/// ours doesnt") — not a Written dialog. What they type is noticed by a script
/// in its own content world (`captureScript`) and handed back with the result,
/// so the caller can keep it once the sign-in has *worked*. With a stored login
/// (`StreamingCredentials`, kept on the phone only, like Shelf keeps one —
/// Shelf on its maker's servers), the app types it into the sign-in page
/// itself (`Config.isLoginPage`, `fillScript`), and the page stays visible so
/// a code or a profile picker can be finished by hand.
/// The weekly refresh runs the same flow off screen and gives up quietly on
/// anything it cannot finish alone.
///
/// - **The session is thrown away.** The web view uses a non-persistent data
///   store, so the cookies a sign-in creates live in memory for the length of
///   the run. What persists is the login in the Keychain, never a session.
/// - **What is read is what the person could download themselves**: their own
///   viewing activity, fetched by the page's own session from the service's own
///   endpoints, returned as text and parsed on the phone.
/// - **Only two scripts ever run**: the fill, on the sign-in page, with the
///   login passed as arguments; and the read, on the history page.
@MainActor
final class WebHistoryImporter: NSObject, WKNavigationDelegate {
    struct Config {
        /// Shown above the web view.
        let title: String
        /// Where it opens: the service's sign-in, asked to continue to history.
        let startURL: URL
        /// The service's sign-in page, where a stored login is typed in.
        let isLoginPage: (URL) -> Bool
        /// True on the history page — where the read runs.
        let isReady: (URL) -> Bool
        /// Where to send someone who lands elsewhere. Throws if the provider blocks the import.
        let redirect: (URL) throws -> URL?
        /// An async function body, run on the ready page; returns the history.
        let script: String
        /// The login to type in, if one is stored.
        var login: StreamingCredentials.Login?
        /// False for the weekly refresh: off screen, timed out, silent.
        var presentsUI = true
        /// Shown above the page, saying what happens to what is typed there.
        var notice: String?
        /// The browser the page should believe it is talking to, when the
        /// phone layout cannot be read (Amazon: desktop pages are stable).
        var userAgent: String?
        /// The identity for the hidden read only, set the moment the sheet
        /// closes: sign in on the phone's own layout, read the desktop one.
        var readingUserAgent: String?
        /// For a site whose sign-in page and signed-in home share an address
        /// (Quora's `/`): a script answering true once signed in. While a
        /// sign-in page is showing it is asked every two seconds, and a true
        /// sends the page to `startURL`.
        var signedInProbe: String?
        /// Record the JSON the service's own web app fetches (`responseCaptureScript`),
        /// for services whose history lives in that data rather than on a page.
        var capturesResponses = false
        /// Temporary, visible sign-in and read without login capture or tracing.
        var oneTimeImport = false
        /// Some providers use only browser-session authentication. Keep their form values out of Written.
        var capturesLogin = true
        var allowsMainFrameURL: ((URL) -> Bool)?
        var alternateActionTitle: String?
        /// Keep the signed-in browser visible if the site needs another navigation step.
        var emptyReadPrompt: String?
        var emptyReadRedirect: ((URL) -> URL?)?
        /// Scripts that wait for their own content can start as soon as navigation completes.
        var settleBeforeReading = true
        /// Verify the signed-in document before dismissing the sign-in sheet.
        var readyDocument: String?
        /// Let a verified page close the sheet while the reader waits for the page to settle.
        var dismissWhileSettling = false
        var followUpPage: (url: URL, combine: (String, String) throws -> String)?
        var followUpURLForPage: ((URL) -> URL)?
        var followUpFallback: ((String) throws -> String)?
        var contentMode: WKWebpagePreferences.ContentMode = .recommended
        /// Optional layout for reloading the signed-in history before reading it.
        var readingContentMode: WKWebpagePreferences.ContentMode?
        var scriptArguments: [String: Bool] = [:]
        var usesNativeAmazonReader = false
        var orderProgress: ((AmazonOrderSnapshot.Event) async throws -> Void)?
        var petPortraitSource: OrderHistorySource?
        var orderHistoryPage: URL?
        var petProfilesPage: URL?
    }

    /// What the read returned, and the login the person typed on the page, if
    /// they typed one.
    struct Outcome {
        let text: String
        let typedLogin: StreamingCredentials.Login?
    }

    enum ImportError: LocalizedError {
        case cancelled
        case alternateSelected
        case failed(String)

        var errorDescription: String? {
            switch self {
            case .cancelled: return "Sign-in was cancelled."
            case .alternateSelected: return nil
            case .failed(let message): return message
            }
        }
    }

    private let config: Config
    private var continuation: CheckedContinuation<String, Error>?
    private weak var host: UIViewController?
    private var webView: WKWebView?
    private var running = false
    private var scannedPetProfiles: Bool?
    private var readingPetProfiles = false
    private var initialRead: String?
    private var readTask: Task<Void, Never>?
    private var finished = false
    private var embedded = false
    private var fills = 0
    /// True once the sheet has closed and the read carries on out of sight.
    private var readingHidden = false
    private var readingInAlternateContentMode = false
    private var probing = false
    /// Windows a sign-in page opened (Google's pop-up), laid over it.
    private var popups: [WKWebView] = []
    /// Watches the address itself, not only finished loads — see `urlChanged`.
    private var urlObservation: NSKeyValueObservation?
    private var typedEmail = ""
    private var typedPassword = ""

    private init(config: Config) {
        self.config = config
    }

    /// Runs the flow and returns what the read script returned.
    static func run(_ config: Config, in container: UIView? = nil) async throws -> String {
        try await runCapturing(config, in: container).text
    }

    /// Runs the flow, also returning the login the person typed on the page.
    static func runCapturing(_ config: Config, in container: UIView? = nil) async throws -> Outcome {
        let importer = WebHistoryImporter(config: config)
        let text: String = try await withTaskCancellationHandler {
            try Task.checkCancellation()
            return try await withCheckedThrowingContinuation { continuation in
                importer.continuation = continuation
                importer.start(in: container)
            }
        } onCancel: {
            Task { @MainActor in importer.finish(.failure(CancellationError())) }
        }
        let typed = importer.typedEmail.isEmpty || importer.typedPassword.isEmpty
            ? nil : StreamingCredentials.Login(email: importer.typedEmail, password: importer.typedPassword)
        return Outcome(text: text, typedLogin: typed)
    }

    /// A content world of its own, so the page's scripts can neither see the
    /// capture nor post to its handler.
    private static let captureWorld = WKContentWorld.world(name: "written-login-capture")
    private static let orderProgressWorld = WKContentWorld.world(name: "written-order-progress")
    private static let orderProgressHandler = "writtenOrderProgress"

    /// Notices the email and password fields as the person types and posts
    /// their values to the app — only on the service's sign-in page (checked
    /// again on the app side), only in this world.
    private static let captureScript = """
    (function () {
      function post() {
        const user = document.querySelector('input[name="userLoginId"], input[type="email"], input[name="email"], input[autocomplete="username"], input[name="username"]');
        const pass = document.querySelector('input[type="password"]');
        const message = {};
        if (user && user.value) message.email = user.value;
        if (pass && pass.value) message.password = pass.value;
        if (message.email || message.password) window.webkit.messageHandlers.writtenLogin.postMessage(message);
      }
      document.addEventListener('input', post, true);
      document.addEventListener('change', post, true);
      document.addEventListener('submit', post, true);
      document.addEventListener('click', post, true);
    })();
    """

    /// **What the service's own app loads, kept in the page.** Disney+ shows
    /// its users no history page, yet its web app fetches Continue Watching,
    /// progress and the watchlist as JSON — which is how Trakt and Shelf read
    /// it. Installed at document start in every frame, so the hidden frames the
    /// read renders are captured too. Nothing leaves the page but what the read
    /// script picks out of it.
    private static let responseCaptureScript = """
    (function () {
      if (window.__writtenCaptures) return;
      const store = window.__writtenCaptures = [];
      const wanted = (url) => /api|graphql|explore|content|bookmark|watch|progress|history|continue|profile|collection|hub|page/i.test(url || '');
      function keep(url, text) {
        if (store.length >= 400 || !text || text.length > 3000000) return;
        if (text[0] !== '{' && text[0] !== '[') return;
        store.push({ url: String(url).slice(0, 300), text });
      }
      const realFetch = window.fetch;
      window.fetch = async function (...args) {
        const response = await realFetch.apply(this, args);
        try {
          const url = (args[0] && args[0].url) || args[0];
          if (wanted(url)) response.clone().text().then(t => keep(url, t)).catch(() => {});
        } catch (e) {}
        return response;
      };
      const open = XMLHttpRequest.prototype.open;
      XMLHttpRequest.prototype.open = function (method, url, ...rest) {
        this.__writtenURL = url;
        return open.call(this, method, url, ...rest);
      };
      const send = XMLHttpRequest.prototype.send;
      XMLHttpRequest.prototype.send = function (...args) {
        this.addEventListener('load', () => {
          try { if (wanted(this.__writtenURL) && typeof this.responseText === 'string') keep(this.__writtenURL, this.responseText); } catch (e) {}
        });
        return send.apply(this, args);
      };
    })();
    """

    private func start(in container: UIView?) {
        embedded = container != nil
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()
        configuration.defaultWebpagePreferences.preferredContentMode = config.contentMode
        configuration.preferences.javaScriptCanOpenWindowsAutomatically = true
        // Keep web sign-in pages from autoplaying video.
        configuration.mediaTypesRequiringUserActionForPlayback = .all
        if config.capturesResponses {
            configuration.userContentController.addUserScript(WKUserScript(
                source: Self.responseCaptureScript, injectionTime: .atDocumentStart,
                forMainFrameOnly: false, in: .page))
        }
        if config.presentsUI && !config.oneTimeImport && config.capturesLogin {
            let controller = configuration.userContentController
            controller.add(LoginMessageProxy(self), contentWorld: Self.captureWorld, name: "writtenLogin")
            controller.addUserScript(WKUserScript(
                source: Self.captureScript, injectionTime: .atDocumentEnd,
                forMainFrameOnly: true, in: Self.captureWorld))
        }
        if config.orderProgress != nil {
            configuration.userContentController.addScriptMessageHandler(
                OrderProgressProxy(self), contentWorld: Self.orderProgressWorld, name: Self.orderProgressHandler
            )
        }
        let webView = WKWebView(frame: CGRect(x: 0, y: 0, width: 390, height: 800), configuration: configuration)
        webView.navigationDelegate = self
        webView.uiDelegate = self
#if DEBUG
        if !config.oneTimeImport && config.capturesLogin {
            if #available(iOS 16.4, *) { webView.isInspectable = true }
            configuration.userContentController.addUserScript(WKUserScript(source: """
              (function(){ const send = (k, a) => { try { window.webkit.messageHandlers.writtenTrace.postMessage(k + ' ' + Array.from(a).map(String).join(' ').slice(0, 300)); } catch (e) {} };
                const e = console.error; console.error = function(){ send('console.error', arguments); return e.apply(console, arguments); };
                window.addEventListener('error', ev => send('onerror', [ev.message, ev.filename, ev.lineno]));
                window.addEventListener('unhandledrejection', ev => send('rejection', [String(ev.reason)])); })();
              """, injectionTime: .atDocumentStart, forMainFrameOnly: false))
            configuration.userContentController.add(TraceProxy(), name: "writtenTrace")
        }
#endif
        webView.allowsBackForwardNavigationGestures = true
        if let userAgent = config.userAgent { webView.customUserAgent = userAgent }
        urlObservation = webView.observe(\.url, options: [.new]) { [weak self] webView, _ in
            Task { @MainActor in self?.urlChanged(webView) }
        }
        self.webView = webView

        if let container {
            webView.frame = container.bounds
            webView.autoresizingMask = [.flexibleWidth, .flexibleHeight]
            container.addSubview(webView)
        } else if config.presentsUI {
            let controller = UIViewController()
            controller.view = webView
            controller.title = config.title
            controller.navigationItem.prompt = config.notice
            controller.navigationItem.leftBarButtonItem = UIBarButtonItem(
                systemItem: .cancel,
                primaryAction: UIAction { [weak self] _ in self?.finish(.failure(ImportError.cancelled)) }
            )
            if let title = config.alternateActionTitle {
                controller.navigationItem.rightBarButtonItem = UIBarButtonItem(
                    title: title,
                    primaryAction: UIAction { [weak self] _ in self?.finish(.failure(ImportError.alternateSelected)) }
                )
            }
            let navigation = UINavigationController(rootViewController: controller)
            navigation.presentationController?.delegate = self
            host = navigation
            guard let presenter = Self.topViewController() else {
                finish(.failure(ImportError.failed("Couldn't open the sign-in page.")))
                return
            }
            presenter.present(navigation, animated: true)
        } else {
            // Off screen but in a window, so the page's timers and layout run.
            guard let window = UIApplication.shared.connectedScenes
                .compactMap({ ($0 as? UIWindowScene)?.keyWindow }).first else {
                finish(.failure(ImportError.failed("No window.")))
                return
            }
            webView.frame.origin = CGPoint(x: -10_000, y: 0)
            webView.isUserInteractionEnabled = false
            window.addSubview(webView)
            Task { [weak self] in
                try? await Task.sleep(nanoseconds: 60_000_000_000)
                self?.finish(.failure(ImportError.failed("The refresh timed out.")))
            }
        }
        webView.load(URLRequest(url: config.startURL))
    }

#if DEBUG
    /// **Debug trace of the sign-in browser** (`[importer]` in the unified
    /// log): every load, redirect, failure, pop-up and address change, main
    /// page and pop-ups alike, plus the page's own console errors — so a stuck
    /// sign-in is read off the log rather than guessed at.
    private func trace(_ event: @autoclosure () -> String, _ webView: WKWebView?) {
        guard !config.oneTimeImport else { return }
        if config.capturesLogin {
            Self.trace(event(), webView)
        } else if let url = webView?.url, let safeEvent = ["start", "redirect", "finish", "address changed", "hand-off"].first(where: { event().hasPrefix($0) }) {
            let route: String
            if url.path.hasPrefix("/identity/login") || url.path == "/login" { route = "sign-in" }
            else if ["/", "/welcome", "/get-app", "/profiles", "/profiles/loading", "/home", "/browse", "/browse/watchlist"].contains(url.path) { route = url.path }
            else { route = "other" }
            Self.recordTrace("\(config.title) \(safeEvent) \(route)")
        }
    }

    static func trace(_ what: String, _ webView: WKWebView?) {
        let who = webView.map { $0.superview is WKWebView ? "popup" : "main" } ?? "-"
        let line = "\(who) \(what) \(webView?.url?.absoluteString.prefix(220).description ?? "")"
        recordTrace(line)
    }

    private static func recordTrace(_ line: String) {
        NSLog("[importer] %@", line)
        // Also to a file in the app's caches, so a trace from a device can be
        // copied off it (`devicectl … copy from --domain-type appDataContainer`).
        if let dir = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first {
            let file = dir.appendingPathComponent("importer-trace.log")
            let stamped = "\(ISO8601DateFormatter().string(from: Date())) \(line)\n"
            if let handle = try? FileHandle(forWritingTo: file) {
                handle.seekToEndOfFile()
                handle.write(Data(stamped.utf8))
                try? handle.close()
            } else {
                try? Data(stamped.utf8).write(to: file)
            }
        }
    }
#endif

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 preferences: WKWebpagePreferences,
                 decisionHandler: @escaping (WKNavigationActionPolicy, WKWebpagePreferences) -> Void) {
#if DEBUG
        trace("navigate[\(navigationAction.navigationType.rawValue) main=\(navigationAction.targetFrame?.isMainFrame ?? false)] -> \(navigationAction.request.url?.absoluteString.prefix(220) ?? "")", webView)
#endif
        if let allows = config.allowsMainFrameURL, navigationAction.targetFrame?.isMainFrame != false,
           navigationAction.request.url.map(allows) != true {
            decisionHandler(.cancel, preferences)
            return
        }
        if readingInAlternateContentMode, let mode = config.readingContentMode,
           navigationAction.targetFrame?.isMainFrame == true, navigationAction.request.url.map(config.isReady) == true {
            preferences.preferredContentMode = mode
        }
        decisionHandler(.allow, preferences)
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        if let allows = config.allowsMainFrameURL, navigationResponse.isForMainFrame,
           navigationResponse.response.url.map(allows) != true {
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
#if DEBUG
        trace("start", webView)
#endif
    }

    func webView(_ webView: WKWebView, didReceiveServerRedirectForProvisionalNavigation navigation: WKNavigation!) {
#if DEBUG
        trace("redirect", webView)
#endif
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
#if DEBUG
        trace("FAIL \((error as NSError).domain) \((error as NSError).code) \(error.localizedDescription)", webView)
#endif
        let failure = error as NSError
        if config.orderProgress != nil, webView === self.webView, !running,
           failure.domain == NSURLErrorDomain, failure.code != NSURLErrorCancelled {
            finish(.failure(ImportError.failed("The \(config.title) page could not load. Check your connection and try again.")))
        }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
#if DEBUG
        trace("FAIL-provisional \((error as NSError).domain) \((error as NSError).code) \(error.localizedDescription)", webView)
#endif
        let failure = error as NSError
        if config.orderProgress != nil, webView === self.webView, !running,
           failure.domain == NSURLErrorDomain, failure.code != NSURLErrorCancelled {
            finish(.failure(ImportError.failed("The \(config.title) page could not load. Check your connection and try again.")))
        }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
#if DEBUG
        trace("finish", webView)
#endif
        // Pop-ups share this delegate for the trace; only the main page drives the flow.
        if webView.superview is WKWebView { return }
        guard !finished, !running, let url = webView.url else { return }
        if config.isReady(url) {
            startReading(webView)
        } else if config.isLoginPage(url) {
            if initialRead != nil {
                if finishAvailableFollowUp() { return }
                finish(.failure(ImportError.failed("\(config.title) signed out before the import finished. Please try again.")))
                return
            }
            // **A sign-in page is where the flow waits** — for the stored login
            // to be typed, or for the person to type it. Never redirected:
            // falling through to `redirect` with no stored login sent Chewy's
            // and PetSmart's sign-in straight back to the account page, which
            // sent it back to sign-in, round and round.
            if let login = config.login, fills < 3 {
                fills += 1
                Task { await fill(in: webView, login: login) }
            }
            if let probe = config.signedInProbe, !probing {
                probing = true
                Task { [weak self] in
                    while let self, !self.finished, !self.running {
                        try? await Task.sleep(nanoseconds: 2_000_000_000)
                        guard let url = webView.url, self.config.isLoginPage(url) else { continue }
                        if (try? await webView.evaluateJavaScript(probe)) as? Bool == true {
                            webView.load(URLRequest(url: self.config.startURL))
                            break
                        }
                    }
                    self?.probing = false
                }
            }
        } else {
            do {
                if let next = try config.redirect(url) {
                    webView.load(URLRequest(url: next))
                }
            } catch {
                if !finishAvailableFollowUp() { finish(.failure(error)) }
            }
        }
    }

    /// **A site that signs in without loading a page.** Single-page sites
    /// (PetSmart among them) move from the sign-in screen to the account by
    /// rewriting the address in place — `history.pushState` — so `didFinish`
    /// never fires and the sheet waited forever on a page that had arrived.
    /// The address is observable whichever way it changes; once it is the
    /// ready page and has stayed put a moment, the read starts.
    private func urlChanged(_ webView: WKWebView) {
#if DEBUG
        trace("address changed", webView)
#endif
        guard !finished, !running, let url = webView.url, config.isReady(url) else { return }
        let delay: UInt64 = config.settleBeforeReading ? 1_500_000_000 : 150_000_000
        Task { [weak self] in
            try? await Task.sleep(nanoseconds: delay)
            guard let self, !self.finished, !self.running,
                  let now = webView.url, self.config.isReady(now) else { return }
            // A full navigation will call didFinish. The shorter delay is for
            // client-side URL changes, where that callback does not arrive.
            guard (!webView.isLoading || (self.config.settleBeforeReading && self.config.readyDocument == nil)) else { return }
            self.startReading(webView)
        }
    }

    private func fill(in webView: WKWebView, login: StreamingCredentials.Login) async {
        let outcome = try? await webView.callAsyncJavaScript(
            StreamingCredentials.fillScript,
            arguments: ["email": login.email, "password": login.password],
            in: nil, contentWorld: .defaultClient) as? String
        // A refresh that cannot finish alone is abandoned rather than left
        // waiting for a code nobody will type.
        if !config.presentsUI, outcome == nil || outcome == "no-form" || outcome == "email-only" {
            finish(.failure(ImportError.failed("The stored login needs a hand.")))
        }
    }

    private func startReading(_ webView: WKWebView) {
        running = true
        if config.readyDocument == nil { handOffToBackground(webView) }
        readTask = Task { await read(in: webView) }
    }

    /// **Read once the page has settled, and again if it reloads under us.**
    /// Measured on X (2026-11-29): its home page arrives as `/home?ct=rw-null`
    /// and reloads itself to settle, and a script running across that reload
    /// dies ("Completion handler for function call is no longer reachable").
    /// So the read waits for nothing to be loading and the address to hold,
    /// and a script lost to a reload is run again — three attempts — rather
    /// than the connection failing.
    private func read(in webView: WKWebView) async {
        var lastDetail = ""
        var triedNativeOrders = false
        for attempt in 1...3 {
            if config.settleBeforeReading || attempt > 1 {
                await settle(webView)
            }
            guard !finished else { return }
            if let probe = config.readyDocument {
                if let url = webView.url, config.isLoginPage(url) {
                    guard initialRead == nil else {
                        if finishAvailableFollowUp() { return }
                        finish(.failure(ImportError.failed("\(config.title) signed out before the import finished. Please try again.")))
                        return
                    }
                    running = false
                    if let login = config.login, fills < 3 {
                        fills += 1
                        await fill(in: webView, login: login)
                    }
                    return
                }
                if config.dismissWhileSettling, !readingHidden, initialRead == nil,
                   let url = webView.url, !config.isReady(url) {
                    running = false
                    return
                }
                guard await isReadyDocument(in: webView, probe: probe) else {
                    if finishAvailableFollowUp() { return }
                    finish(.failure(ImportError.failed("\(config.title) did not open the signed-in \(initialRead == nil ? "history" : "follow-up") page.")))
                    return
                }
                if !readingHidden { handOffToBackground(webView) }
            }
            if config.oneTimeImport, webView.url.map(config.isReady) != true {
                if readingHidden {
                    finish(.failure(ImportError.failed("\(config.title) ended the order session before the scan finished.")))
                    return
                }
                running = false
                return
            }
            if config.readingContentMode != nil, !readingInAlternateContentMode,
               let url = webView.url, config.isReady(url) {
                // Keep the signed-in cookies and request the layout the reader expects.
                readingInAlternateContentMode = true
                running = false
                webView.load(URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData))
                return
            }
            do {
                if #available(iOS 26, *), config.usesNativeAmazonReader, !triedNativeOrders {
                    triedNativeOrders = true
                    if let text = try await readAmazonNatively(in: webView) {
                        finish(.success(text))
                        return
                    }
                }
                try Task.checkCancellation()
                var arguments = config.scriptArguments
                arguments["readingPetProfiles"] = readingPetProfiles
                if let verified = scannedPetProfiles {
                    arguments["ordersOnly"] = true
                    arguments["verifiedPetProfiles"] = verified
                }
                let result = try await webView.callAsyncJavaScript(
                    config.script, arguments: arguments, in: nil,
                    contentWorld: config.orderProgress == nil ? .page : Self.orderProgressWorld
                )
                if let text = result as? String, text.isEmpty, let prompt = config.emptyReadPrompt {
                    running = false
                    if let url = webView.url, let next = config.emptyReadRedirect?(url) {
                        webView.load(URLRequest(url: next))
                    } else {
                        (host as? UINavigationController)?.topViewController?.navigationItem.prompt = prompt
                    }
                    return
                }
                guard let text = result as? String, !text.isEmpty else {
                    throw ImportError.failed("Nothing came back from that page. Please try again.")
                }
                if (config.petProfilesPage != nil || config.orderHistoryPage != nil),
                   let step = try? JSONDecoder().decode(RetailScanStep.self, from: Data(text.utf8)) {
                    if step.openPetProfiles == true, let page = config.petProfilesPage,
                       !readingPetProfiles, scannedPetProfiles == nil {
                        readingPetProfiles = true
                        running = false
                        webView.load(URLRequest(url: page))
                        return
                    }
                    if let verified = step.openOrderHistory, let page = config.orderHistoryPage,
                       scannedPetProfiles == nil {
                        scannedPetProfiles = verified
                        readingPetProfiles = false
                        running = false
                        webView.load(URLRequest(url: page))
                        return
                    }
                }
                if let followUp = config.followUpPage {
                    if let initialRead {
                        finish(.success(try followUp.combine(initialRead, text)))
                    } else {
                        initialRead = text
                        running = false
                        let next = webView.url.flatMap { config.followUpURLForPage?($0) } ?? followUp.url
                        webView.load(URLRequest(url: next))
                        if config.followUpFallback != nil {
                            Task { [weak self] in
                                try? await Task.sleep(for: .seconds(35))
                                _ = self?.finishAvailableFollowUp()
                            }
                        }
                    }
                    return
                }
                finish(.success(text))
                return
            } catch is CancellationError {
                finish(.failure(CancellationError()))
                return
            } catch let error as ImportError {
                finish(.failure(error))
                return
            } catch {
                // WebKit's own text is only "A JavaScript exception occurred";
                // the exception itself is in the error's user info.
                let ns = error as NSError
                lastDetail = (ns.userInfo["WKJavaScriptExceptionMessage"] as? String)
                    .map { "\($0) at line \(ns.userInfo["WKJavaScriptExceptionLineNumber"] ?? "?")" }
                    ?? error.localizedDescription
#if DEBUG
                trace("read attempt \(attempt) failed: \(lastDetail)", webView)
#endif
                // A page torn down mid-script is worth another go; a script error
                // in a settled page is not, and is reported as it is.
                let reloaded = lastDetail.contains("no longer reachable") || ns.domain == WKError.errorDomain && ns.code == WKError.webContentProcessTerminated.rawValue
                guard reloaded else { break }
                if config.orderProgress != nil, ns.domain == WKError.errorDomain,
                   ns.code == WKError.webContentProcessTerminated.rawValue {
                    webView.reload()
                }
            }
        }
        finish(.failure(ImportError.failed("Couldn't read your history (\(lastDetail)).")))
    }

    private func readAmazonNatively(in webView: WKWebView) async throws -> String? {
        guard let origin = webView.url, AmazonOrderPageURL.isAllowed(origin, host: origin.host) else { return nil }
        var arguments = config.scriptArguments
        arguments["backgroundAmazonPlan"] = true
        guard let text = try? await webView.callAsyncJavaScript(
            config.script, arguments: arguments, in: nil, contentWorld: Self.orderProgressWorld
        ) as? String,
              let plan = try? JSONDecoder().decode(AmazonOrderSnapshot.ScanPlan.self, from: Data(text.utf8)),
              let userAgent = try? await webView.evaluateJavaScript("navigator.userAgent") as? String,
              webView.url == origin else { return nil }
        let cookies = await webView.configuration.websiteDataStore.httpCookieStore.allCookies()
        try Task.checkCancellation()
        guard !cookies.isEmpty, webView.url == origin else { return nil }
        try await deliverOrderProgress(.init(kind: .authenticated, orders: nil), in: webView)
        try await deliverOrderProgress(.init(kind: .orders, orders: plan.orders), in: webView)
        do {
            let snapshot = try await AmazonOrderBackgroundReader.collect(
                plan, origin: origin, cookies: cookies, userAgent: userAgent
            ) { orders in
                try Task.checkCancellation()
                try await self.deliverOrderProgress(.init(kind: .orders, orders: orders), in: webView)
            }
            return String(decoding: try JSONEncoder().encode(snapshot), as: UTF8.self)
        } catch {
            try Task.checkCancellation()
            // An order page may need Amazon's JavaScript or verification. Keep
            // the same browser available until it can render in the foreground.
            if UIApplication.shared.applicationState != .active {
                try await deliverOrderProgress(.init(kind: .needsForeground, orders: nil), in: webView)
                if UIApplication.shared.applicationState != .active {
                    for await _ in NotificationCenter.default.notifications(named: UIApplication.didBecomeActiveNotification) {
                        break
                    }
                }
                try Task.checkCancellation()
            }
            return nil
        }
    }

    private func isReadyDocument(in webView: WKWebView, probe: String) async -> Bool {
        guard let url = webView.url, config.isReady(url),
              (try? await webView.evaluateJavaScript(probe)) as? Bool == true else { return false }
        return !finished && webView.url == url
    }

    private func finishAvailableFollowUp() -> Bool {
        guard !finished, let initialRead, let fallback = config.followUpFallback else { return false }
        finish(Result { try fallback(initialRead) })
        return true
    }

    /// Nothing loading and the same address for two seconds running (bounded).
    private func settle(_ webView: WKWebView) async {
        var stable = 0, last = webView.url
        for _ in 0..<40 {
            if config.dismissWhileSettling, host != nil, !readingHidden, !webView.isLoading,
               let probe = config.readyDocument, await isReadyDocument(in: webView, probe: probe) {
                handOffToBackground(webView)
            }
            try? await Task.sleep(nanoseconds: 500_000_000)
            guard !Task.isCancelled else { return }
            if !webView.isLoading && webView.url == last { stable += 1 } else { stable = 0 }
            last = webView.url
            if stable >= 4 {
                if config.dismissWhileSettling, let probe = config.readyDocument,
                   let url = webView.url, config.isReady(url),
                   !(await isReadyDocument(in: webView, probe: probe)) { continue }
                return
            }
        }
    }

    /// **Signed in is the end of the person's part.** The sheet closes as soon
    /// as the ready page loads, and the read carries on in the same web view —
    /// moved, alive, into the window off screen — while the watering plays.
    /// Before this the sheet sat open for the whole read; a long Amazon history
    /// kept it up for minutes, and dragging it away cancelled the connection.
    private func handOffToBackground(_ webView: WKWebView) {
        // Any window of the app will do; the key one can be in flux while a
        // sheet is up, and a failed hand-off left the sheet showing for the
        // whole read.
        let window = browserWindow(for: webView)
        guard !config.oneTimeImport, config.presentsUI,
              let host, host.presentingViewController != nil, let window else {
#if DEBUG
            trace("hand-off skipped (presentsUI=\(config.presentsUI) host=\(host != nil) presented=\(host?.presentingViewController != nil) window=\(window != nil))", webView)
#endif
            return
        }
#if DEBUG
        trace("hand-off: sheet closing, read continues off screen", webView)
#endif
        let size = webView.bounds.size
        (host as? UINavigationController)?.viewControllers.first?.view = UIView()
        moveOffscreen(webView, to: window, size: size)
        host.dismiss(animated: true)
        self.host = nil
        Task { [weak self] in
            try? await Task.sleep(nanoseconds: 600_000_000_000)
            self?.finish(.failure(ImportError.failed("Reading your history took too long. Please try again.")))
        }
    }

    private func browserWindow(for webView: WKWebView) -> UIWindow? {
        webView.window?.windowScene?.keyWindow
            ?? UIApplication.shared.connectedScenes.compactMap { ($0 as? UIWindowScene)?.keyWindow }.first
            ?? webView.window
    }

    private func moveOffscreen(_ webView: WKWebView, to window: UIWindow, size: CGSize) {
        webView.removeFromSuperview()
        webView.autoresizingMask = []
        webView.frame = CGRect(
            origin: CGPoint(x: -10_000, y: 0),
            size: size == .zero ? CGSize(width: 390, height: 800) : size
        )
        webView.isUserInteractionEnabled = false
        webView.accessibilityElementsHidden = true
        if let reading = config.readingUserAgent { webView.customUserAgent = reading }
        window.addSubview(webView)
        readingHidden = true
    }

    fileprivate func receiveOrderProgress(_ message: WKScriptMessage) async throws {
        guard !finished, running, let webView, message.webView === webView, message.frameInfo.isMainFrame,
              let url = message.frameInfo.request.url ?? webView.url, config.isReady(url),
              JSONSerialization.isValidJSONObject(message.body) else {
            throw ImportError.failed("The \(config.title) order page stopped responding.")
        }
        let data = try JSONSerialization.data(withJSONObject: message.body)
        var event = try JSONDecoder().decode(AmazonOrderSnapshot.Event.self, from: data)
        if let source = config.petPortraitSource, var orders = event.orders {
            for index in orders.indices {
                guard orders[index].isPet, let url = orders[index].portraitURL else { continue }
                orders[index].portrait = await PetRetailAccountHistory.downloadPortrait(at: url, source: source)
                try Task.checkCancellation()
            }
            event.orders = orders
        }
        try await deliverOrderProgress(event, in: webView)
    }

    private struct RetailScanStep: Decodable {
        let openPetProfiles: Bool?
        let openOrderHistory: Bool?
    }

    private func deliverOrderProgress(_ event: AmazonOrderSnapshot.Event, in webView: WKWebView) async throws {
        guard !finished, let progress = config.orderProgress else { throw CancellationError() }
        if event.kind == .authenticated, !readingHidden {
            guard let window = browserWindow(for: webView) else {
                throw ImportError.failed("Written could not keep the \(config.title) order page open.")
            }
            moveOffscreen(webView, to: window, size: webView.bounds.size)
        }
        guard readingHidden else { throw ImportError.failed("\(config.title) sign-in did not finish.") }
        try await progress(event)
    }

    private func finish(_ result: Result<String, Error>) {
        guard !finished else { return }
        finished = true
        readTask?.cancel()
        readTask = nil
        let continuation = self.continuation
        self.continuation = nil
        webView?.navigationDelegate = nil
        webView?.stopLoading()
        urlObservation?.invalidate()
        urlObservation = nil
        popups.forEach { $0.removeFromSuperview() }
        popups.removeAll()
        webView?.configuration.userContentController.removeAllScriptMessageHandlers()
        if embedded || !config.presentsUI || readingHidden { webView?.removeFromSuperview() }
        let resume: () -> Void = { continuation?.resume(with: result) }
        if let host, host.presentingViewController != nil {
            host.dismiss(animated: true, completion: resume)
        } else {
            resume()
        }
    }

    static func topViewController() -> UIViewController? {
        var top = UIApplication.shared.connectedScenes
            .compactMap { ($0 as? UIWindowScene)?.keyWindow }
            .first?.rootViewController
        while let presented = top?.presentedViewController { top = presented }
        return top
    }
}

extension WebHistoryImporter {
    /// Keeps what was typed on the sign-in page; anything posted from any other
    /// page is ignored.
    fileprivate func received(_ message: WKScriptMessage) {
        guard let url = message.frameInfo.request.url ?? webView?.url, config.isLoginPage(url),
              let body = message.body as? [String: Any] else { return }
        if let email = body["email"] as? String, !email.isEmpty {
            typedEmail = email.trimmingCharacters(in: .whitespaces)
        }
        if let password = body["password"] as? String, !password.isEmpty { typedPassword = password }
    }
}

#if DEBUG
private final class TraceProxy: NSObject, WKScriptMessageHandler {
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        NSLog("[importer] js %@ %@", message.frameInfo.request.url?.host ?? "", "\(message.body)")
    }
}
#endif

/// A weak hop between WebKit and the importer: the content controller retains
/// its handlers, and the importer owns the web view.
private final class LoginMessageProxy: NSObject, WKScriptMessageHandler {
    weak var importer: WebHistoryImporter?
    init(_ importer: WebHistoryImporter) { self.importer = importer }
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        MainActor.assumeIsolated { importer?.received(message) }
    }
}

/// The browser waits for each batch to reach the local archive before reading the next page.
private final class OrderProgressProxy: NSObject, WKScriptMessageHandlerWithReply {
    weak var importer: WebHistoryImporter?
    init(_ importer: WebHistoryImporter) { self.importer = importer }

    func userContentController(
        _ controller: WKUserContentController, didReceive message: WKScriptMessage,
        replyHandler: @escaping (Any?, String?) -> Void
    ) {
        Task { @MainActor in
            do {
                guard let importer else { throw CancellationError() }
                try await importer.receiveOrderProgress(message)
                replyHandler(true, nil)
            } catch {
                let detail = (error as? WebHistoryImporter.ImportError)?.errorDescription
                    ?? "Written could not save this batch on the device."
                replyHandler(nil, detail)
            }
        }
    }
}

/// Keep the opener alive for sign-in providers that return the result through
/// a pop-up. The child shares the configuration WebKit supplies.
extension WebHistoryImporter: WKUIDelegate {
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        guard navigationAction.targetFrame == nil else { return nil }
        if let allows = config.allowsMainFrameURL,
           navigationAction.request.url.map(allows) != true { return nil }
        let popup = WKWebView(frame: webView.bounds, configuration: configuration)
        popup.uiDelegate = self
        popup.navigationDelegate = self
#if DEBUG
        if !config.oneTimeImport, #available(iOS 16.4, *) { popup.isInspectable = true }
        trace("popup opened -> \(navigationAction.request.url?.absoluteString.prefix(220) ?? "")", webView)
#endif
        popup.customUserAgent = webView.customUserAgent
        popup.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        webView.addSubview(popup)
        popups.append(popup)
        // Let the person back out if the sign-in provider leaves the pop-up open.
        let close = UIButton(type: .system, primaryAction: UIAction { [weak self, weak popup] _ in
            guard let popup else { return }
            self?.webViewDidClose(popup)
        })
        close.setTitle("Close", for: .normal)
        close.titleLabel?.font = .systemFont(ofSize: 16, weight: .semibold)
        close.backgroundColor = UIColor.systemBackground.withAlphaComponent(0.92)
        close.layer.cornerRadius = 16
        close.contentEdgeInsets = UIEdgeInsets(top: 6, left: 14, bottom: 6, right: 14)
        close.translatesAutoresizingMaskIntoConstraints = false
        popup.addSubview(close)
        NSLayoutConstraint.activate([
            close.topAnchor.constraint(equalTo: popup.safeAreaLayoutGuide.topAnchor, constant: 8),
            close.trailingAnchor.constraint(equalTo: popup.trailingAnchor, constant: -12),
        ])
        return popup
    }

    /// Google's pop-up closing itself once its answer is posted.
    func webViewDidClose(_ webView: WKWebView) {
#if DEBUG
        trace("window.close()", webView)
#endif
        guard let index = popups.firstIndex(of: webView) else { return }
        popups.remove(at: index)
        webView.removeFromSuperview()
    }
}

extension WebHistoryImporter: UIAdaptivePresentationControllerDelegate {
    /// Swiping the sheet away is a cancel, not a hang.
    func presentationControllerDidDismiss(_ presentationController: UIPresentationController) {
        // Once signed in the read no longer needs the sheet.
        guard !readingHidden else { return }
        finish(.failure(ImportError.cancelled))
    }
}

/// `key=value;key=value` from a dictionary, the `extra` format every source
/// uses: keys sorted so an unchanged item compares equal on a re-distill, the
/// separators stripped from values so one field cannot become two.
enum ExtraFields {
    static func make(_ fields: [String: Any], skipping: Set<String> = []) -> String {
        fields.keys.sorted().compactMap { key -> String? in
            guard !skipping.contains(key), let raw = fields[key] else { return nil }
            let value: String
            switch raw {
            case is NSNull: return nil
            case let array as [Any]: value = array.map { "\($0)" }.joined(separator: ",")
            case let dict as [String: Any]:
                value = dict.keys.sorted().map { "\($0):\(dict[$0] ?? "")" }.joined(separator: ",")
            default: value = "\(raw)"
            }
            let clean = value.replacingOccurrences(of: ";", with: " ").replacingOccurrences(of: "=", with: " ")
            return clean.isEmpty ? nil : "\(key)=\(clean)"
        }.joined(separator: ";")
    }
}
