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

    /// Checks the first redirect from a public page without sending credentials or following it.
    static func firstRedirect(from url: URL) async throws -> URL? {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.httpShouldSetCookies = false
        configuration.httpCookieStorage = nil
        configuration.urlCredentialStorage = nil
        configuration.timeoutIntervalForResource = 5
        let session = URLSession(configuration: configuration, delegate: Redirects { _ in false }, delegateQueue: nil)
        defer { session.finishTasksAndInvalidate() }

        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 5)
        request.httpMethod = "HEAD"
        let (_, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse, (300..<400).contains(http.statusCode),
              let location = http.value(forHTTPHeaderField: "Location") else { return nil }
        return URL(string: location, relativeTo: http.url)?.absoluteURL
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
