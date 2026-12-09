import Foundation

/// A native HTTPS session using a temporary browser's cookies for the duration of one import.
enum TransientWebSession {
    static func make(
        cookies: [HTTPCookie], domains: Set<String>, allowsURL: @escaping @Sendable (URL) -> Bool
    ) -> URLSession? {
        let eligible = cookies.filter {
            domains.contains($0.domain.lowercased().trimmingCharacters(in: CharacterSet(charactersIn: ".")))
        }
        guard !eligible.isEmpty else { return nil }
        let configuration = URLSessionConfiguration.ephemeral
        configuration.urlCache = nil
        configuration.urlCredentialStorage = nil
        configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
        guard let store = configuration.httpCookieStorage else { return nil }
        eligible.forEach(store.setCookie)
        return URLSession(configuration: configuration, delegate: Redirects(allowsURL), delegateQueue: nil)
    }

    private final class Redirects: NSObject, URLSessionTaskDelegate, Sendable {
        private let allowsURL: @Sendable (URL) -> Bool

        init(_ allowsURL: @escaping @Sendable (URL) -> Bool) {
            self.allowsURL = allowsURL
        }

        func urlSession(
            _ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
            newRequest request: URLRequest, completionHandler: @escaping @Sendable (URLRequest?) -> Void
        ) {
            completionHandler(request.url.map(allowsURL) == true ? request : nil)
        }
    }
}
