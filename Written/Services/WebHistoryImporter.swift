import UIKit
import WebKit

/// **Sign in on the service's own page, inside Written, and read the history
/// once** — how Netflix and Crunchyroll connect (owner, 2026-11-28). Neither has
/// a public API (Netflix retired its own in 2014).
///
/// With a stored login (`StreamingCredentials`, kept on the phone only, like
/// Shelf keeps one — Shelf on its maker's servers), the app types it into the
/// service's sign-in page itself (`Config.isLoginPage`, `fillScript`), and the
/// page stays visible so a code or a profile picker can be finished by hand.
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

    private init(config: Config) {
        self.config = config
    }

    /// Runs the flow and returns what the read script returned.
    static func run(_ config: Config) async throws -> String {
        let importer = WebHistoryImporter(config: config)
        return try await withCheckedThrowingContinuation { continuation in
            importer.continuation = continuation
            importer.start()
        }
    }

    private func start() {
        let configuration = WKWebViewConfiguration()
        configuration.websiteDataStore = .nonPersistent()
        let webView = WKWebView(frame: CGRect(x: 0, y: 0, width: 390, height: 800), configuration: configuration)
        webView.navigationDelegate = self
        webView.allowsBackForwardNavigationGestures = true
        self.webView = webView

        if config.presentsUI {
            let controller = UIViewController()
            controller.view = webView
            controller.title = config.title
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
            Task { await read(in: webView) }
        } else if config.isLoginPage(url), let login = config.login, fills < 3 {
            fills += 1
            Task { await fill(in: webView, login: login) }
        } else if let next = config.redirect(url) {
            webView.load(URLRequest(url: next))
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

    private func finish(_ result: Result<String, Error>) {
        guard !finished else { return }
        finished = true
        let continuation = self.continuation
        self.continuation = nil
        webView?.navigationDelegate = nil
        if !config.presentsUI { webView?.removeFromSuperview() }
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

extension WebHistoryImporter: UIAdaptivePresentationControllerDelegate {
    /// Swiping the sheet away is a cancel, not a hang.
    func presentationControllerDidDismiss(_ presentationController: UIPresentationController) {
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
