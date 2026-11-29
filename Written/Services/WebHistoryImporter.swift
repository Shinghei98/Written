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
        /// Where to send a signed-in person who lands somewhere else, or nil.
        let redirect: (URL) -> URL?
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
        /// Record the JSON the service's own web app fetches (`responseCaptureScript`),
        /// for services whose history lives in that data rather than on a page.
        var capturesResponses = false
    }

    /// What the read returned, and the login the person typed on the page, if
    /// they typed one.
    struct Outcome {
        let text: String
        let typedLogin: StreamingCredentials.Login?
    }

    enum ImportError: LocalizedError {
        case cancelled
        case failed(String)

        var errorDescription: String? {
            switch self {
            case .cancelled: return "Sign-in was cancelled."
            case .failed(let message): return message
            }
        }
    }

    private let config: Config
    private var continuation: CheckedContinuation<String, Error>?
    private weak var host: UIViewController?
    private var webView: WKWebView?
    private var running = false
    private var finished = false
    private var fills = 0
    /// True once the sheet has closed and the read carries on out of sight.
    private var readingHidden = false
    /// Watches the address itself, not only finished loads — see `urlChanged`.
    private var urlObservation: NSKeyValueObservation?
    private var typedEmail = ""
    private var typedPassword = ""

    private init(config: Config) {
        self.config = config
    }

    /// Runs the flow and returns what the read script returned.
    static func run(_ config: Config) async throws -> String {
        try await runCapturing(config).text
    }

    /// Runs the flow, also returning the login the person typed on the page.
    static func runCapturing(_ config: Config) async throws -> Outcome {
        let importer = WebHistoryImporter(config: config)
        let text: String = try await withCheckedThrowingContinuation { continuation in
            importer.continuation = continuation
            importer.start()
        }
        let typed = importer.typedEmail.isEmpty || importer.typedPassword.isEmpty
            ? nil : StreamingCredentials.Login(email: importer.typedEmail, password: importer.typedPassword)
        return Outcome(text: text, typedLogin: typed)
    }

    /// A content world of its own, so the page's scripts can neither see the
    /// capture nor post to its handler.
    private static let captureWorld = WKContentWorld.world(name: "written-login-capture")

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

    private func start() {
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()
        if config.capturesResponses {
            configuration.userContentController.addUserScript(WKUserScript(
                source: Self.responseCaptureScript, injectionTime: .atDocumentStart,
                forMainFrameOnly: false, in: .page))
        }
        if config.presentsUI {
            let controller = configuration.userContentController
            controller.add(LoginMessageProxy(self), contentWorld: Self.captureWorld, name: "writtenLogin")
            controller.addUserScript(WKUserScript(
                source: Self.captureScript, injectionTime: .atDocumentEnd,
                forMainFrameOnly: true, in: Self.captureWorld))
        }
        let webView = WKWebView(frame: CGRect(x: 0, y: 0, width: 390, height: 800), configuration: configuration)
        webView.navigationDelegate = self
        webView.allowsBackForwardNavigationGestures = true
        if let userAgent = config.userAgent { webView.customUserAgent = userAgent }
        urlObservation = webView.observe(\.url, options: [.new]) { [weak self] webView, _ in
            Task { @MainActor in self?.urlChanged(webView) }
        }
        self.webView = webView

        if config.presentsUI {
            let controller = UIViewController()
            controller.view = webView
            controller.title = config.title
            controller.navigationItem.prompt = config.notice
            controller.navigationItem.leftBarButtonItem = UIBarButtonItem(
                systemItem: .cancel,
                primaryAction: UIAction { [weak self] _ in self?.finish(.failure(ImportError.cancelled)) }
            )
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

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard !finished, !running, let url = webView.url else { return }
        if config.isReady(url) {
            running = true
            handOffToBackground(webView)
            Task { await read(in: webView) }
        } else if config.isLoginPage(url) {
            // **A sign-in page is where the flow waits** — for the stored login
            // to be typed, or for the person to type it. Never redirected:
            // falling through to `redirect` with no stored login sent Chewy's
            // and PetSmart's sign-in straight back to the account page, which
            // sent it back to sign-in, round and round.
            if let login = config.login, fills < 3 {
                fills += 1
                Task { await fill(in: webView, login: login) }
            }
        } else if let next = config.redirect(url) {
            webView.load(URLRequest(url: next))
        }
    }

    /// **A site that signs in without loading a page.** Single-page sites
    /// (PetSmart among them) move from the sign-in screen to the account by
    /// rewriting the address in place — `history.pushState` — so `didFinish`
    /// never fires and the sheet waited forever on a page that had arrived.
    /// The address is observable whichever way it changes; once it is the
    /// ready page and has stayed put a moment, the read starts.
    private func urlChanged(_ webView: WKWebView) {
        guard !finished, !running, let url = webView.url, config.isReady(url) else { return }
        Task { [weak self] in
            try? await Task.sleep(nanoseconds: 1_500_000_000)
            guard let self, !self.finished, !self.running,
                  let now = webView.url, self.config.isReady(now) else { return }
            self.running = true
            self.handOffToBackground(webView)
            await self.read(in: webView)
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

    private func read(in webView: WKWebView) async {
        do {
            let result = try await webView.callAsyncJavaScript(
                config.script, arguments: [:], in: nil, contentWorld: .page)
            guard let text = result as? String, !text.isEmpty else {
                throw ImportError.failed("Nothing came back from that page. Please try again.")
            }
            finish(.success(text))
        } catch let error as ImportError {
            finish(.failure(error))
        } catch {
            finish(.failure(ImportError.failed("Couldn't read your history (\(error.localizedDescription)).")))
        }
    }

    /// **Signed in is the end of the person's part.** The sheet closes as soon
    /// as the ready page loads, and the read carries on in the same web view —
    /// moved, alive, into the window off screen — while the watering plays.
    /// Before this the sheet sat open for the whole read; a long Amazon history
    /// kept it up for minutes, and dragging it away cancelled the connection.
    private func handOffToBackground(_ webView: WKWebView) {
        guard config.presentsUI, let host, host.presentingViewController != nil,
              let window = UIApplication.shared.connectedScenes
                .compactMap({ ($0 as? UIWindowScene)?.keyWindow }).first else { return }
        let size = webView.bounds.size
        (host as? UINavigationController)?.viewControllers.first?.view = UIView()
        webView.removeFromSuperview()
        webView.frame = CGRect(origin: CGPoint(x: -10_000, y: 0), size: size == .zero ? CGSize(width: 390, height: 800) : size)
        webView.isUserInteractionEnabled = false
        window.addSubview(webView)
        readingHidden = true
        host.dismiss(animated: true)
        self.host = nil
        Task { [weak self] in
            try? await Task.sleep(nanoseconds: 600_000_000_000)
            self?.finish(.failure(ImportError.failed("Reading your history took too long. Please try again.")))
        }
    }

    private func finish(_ result: Result<String, Error>) {
        guard !finished else { return }
        finished = true
        let continuation = self.continuation
        self.continuation = nil
        webView?.navigationDelegate = nil
        urlObservation?.invalidate()
        urlObservation = nil
        webView?.configuration.userContentController.removeAllScriptMessageHandlers()
        if !config.presentsUI || readingHidden { webView?.removeFromSuperview() }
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

/// A weak hop between WebKit and the importer: the content controller retains
/// its handlers, and the importer owns the web view.
private final class LoginMessageProxy: NSObject, WKScriptMessageHandler {
    weak var importer: WebHistoryImporter?
    init(_ importer: WebHistoryImporter) { self.importer = importer }
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        MainActor.assumeIsolated { importer?.received(message) }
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
