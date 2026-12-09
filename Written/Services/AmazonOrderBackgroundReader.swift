import Foundation

enum AmazonOrderPageURL {
    static func isAllowed(_ url: URL, host: String?) -> Bool {
        guard let host, host == "www.amazon.com" || host == "amazon.com",
              url.scheme == "https", url.host == host, url.user == nil, url.password == nil,
              url.port == nil || url.port == 443, !url.pathComponents.contains("..") else { return false }
        return ["/your-orders", "/gp/css/order-history", "/gp/your-account/order-history"].contains {
            url.path == $0 || url.path.hasPrefix($0 + "/")
        }
    }

    static func timeFilter(_ url: URL) -> String? {
        parameter("timeFilter", in: url) ?? parameter("orderFilter", in: url)
    }

    static func year(_ url: URL) -> Int? {
        guard let filter = timeFilter(url) else { return nil }
        return Int(filter.hasPrefix("year-") ? String(filter.dropFirst(5)) : filter)
    }

    static func startIndex(_ url: URL) -> Int {
        let index = Int(parameter("startIndex", in: url) ?? "") ?? 0
        return max(0, index)
    }

    static func index(_ url: URL) -> Int {
        Int(parameter("startIndex", in: url) ?? parameter("page", in: url) ?? "") ?? 0
    }

    private static func parameter(_ key: String, in url: URL) -> String? {
        URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems?.first { $0.name == key }?.value
    }
}

/// Uses the temporary Amazon browser session on-device. HTTPS requests and HTML
/// parsing run independently of WebKit while iOS grants continued execution.
struct AmazonOrderBackgroundReader {
    private enum ScanError: Error {
        case unexpectedPage
        case serviceUnavailable
    }

    static func collect(
        _ plan: AmazonOrderSnapshot.ScanPlan,
        origin: URL, cookies: [HTTPCookie], userAgent: String,
        onPage: @escaping @MainActor ([AmazonOrderSnapshot.Purchase]) async throws -> Void
    ) async throws -> AmazonOrderSnapshot {
        guard let host = origin.host, AmazonOrderPageURL.isAllowed(origin, host: host),
              !cookies.isEmpty, !userAgent.isEmpty, !plan.windows.isEmpty,
              plan.coverage != .interrupted else { throw ScanError.unexpectedPage }

        let configuration = URLSessionConfiguration.ephemeral
        configuration.urlCache = nil
        configuration.urlCredentialStorage = nil
        configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
        guard let cookieStorage = configuration.httpCookieStorage else { throw ScanError.unexpectedPage }
        for cookie in cookies {
            let domain = cookie.domain.lowercased().trimmingCharacters(in: CharacterSet(charactersIn: "."))
            if domain == host || domain == "amazon.com" { cookieStorage.setCookie(cookie) }
        }
        let session = URLSession(configuration: configuration, delegate: OrderRedirects(host: host), delegateQueue: nil)
        defer { session.invalidateAndCancel() }

        return try await scan(plan, host: host, onPage: onPage) { url, year in
            try await fetchPage(url, host: host, year: year, userAgent: userAgent, session: session)
        }
    }

    static func scan(
        _ plan: AmazonOrderSnapshot.ScanPlan, host: String,
        onPage: @escaping @MainActor ([AmazonOrderSnapshot.Purchase]) async throws -> Void,
        loadPage: (URL, Int?) async throws -> AmazonOrderHTML.Page
    ) async throws -> AmazonOrderSnapshot {
        var purchases = plan.orders
        var purchaseIDs = Set(purchases.map(\.id))
        var orderPages: Set<Set<String>> = []
        var pages: [String: String] = [:]
        for window in plan.windows {
            var next: URL? = window.url
            var visited: Set<URL> = []
            var count = 0
            while let url = next {
                try Task.checkCancellation()
                guard AmazonOrderPageURL.isAllowed(url, host: host), visited.insert(url).inserted else { throw ScanError.unexpectedPage }
                let page = try await loadPage(url, window.year)
                try Task.checkCancellation()
                if !page.orderIDs.isEmpty, !orderPages.insert(page.orderIDs).inserted { throw ScanError.unexpectedPage }
                let added = page.purchases.filter { purchaseIDs.insert($0.id).inserted }
                try await onPage(added)
                purchases.append(contentsOf: added)
                count += added.count
                next = page.next
            }
            pages[window.year.map(String.init) ?? "visible"] = "\(count) items across \(visited.count) pages"
        }
        return AmazonOrderSnapshot(orders: purchases, coverage: plan.coverage, pages: pages)
    }

    private static func fetchPage(
        _ url: URL, host: String, year: Int?, userAgent: String, session: URLSession
    ) async throws -> AmazonOrderHTML.Page {
        var request = URLRequest(url: url, timeoutInterval: 25)
        request.setValue(userAgent, forHTTPHeaderField: "User-Agent")
        request.setValue("text/html,application/xhtml+xml", forHTTPHeaderField: "Accept")
        request.setValue("en-US,en;q=0.9", forHTTPHeaderField: "Accept-Language")
        let (data, response): (Data, URLResponse)
        do {
            (data, response) = try await requestPage(request, session: session)
        } catch where isRetryable(error) {
            try await Task.sleep(for: .seconds(2))
            (data, response) = try await requestPage(request, session: session)
        }
        guard let http = response as? HTTPURLResponse, let loaded = http.url,
              AmazonOrderPageURL.isAllowed(loaded, host: host),
              year == nil || AmazonOrderPageURL.year(loaded) == year,
              AmazonOrderPageURL.index(loaded) == AmazonOrderPageURL.index(url),
              200..<300 ~= http.statusCode else { throw ScanError.unexpectedPage }
        return try AmazonOrderHTML.read(data, encoding: http.textEncodingName, at: loaded)
    }

    private static func requestPage(_ request: URLRequest, session: URLSession) async throws -> (Data, URLResponse) {
        let (data, response) = try await session.data(for: request)
        if let status = (response as? HTTPURLResponse)?.statusCode, (500..<600).contains(status) {
            throw ScanError.serviceUnavailable
        }
        return (data, response)
    }

    private static func isRetryable(_ error: Error) -> Bool {
        if case .serviceUnavailable? = error as? ScanError { return true }
        guard let networkError = error as? URLError else { return false }
        return [.networkConnectionLost, .notConnectedToInternet, .cannotConnectToHost, .timedOut]
            .contains(networkError.code)
    }

    /// Stop redirects to sign-in, verification screens, or other domains.
    /// The visible Amazon browser handles those pages when required.
    private final class OrderRedirects: NSObject, URLSessionTaskDelegate, Sendable {
        let host: String
        init(host: String) { self.host = host }

        func urlSession(
            _ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
            newRequest request: URLRequest, completionHandler: @escaping @Sendable (URLRequest?) -> Void
        ) {
            let allowed = request.url.map { AmazonOrderPageURL.isAllowed($0, host: host) } ?? false
            completionHandler(allowed ? request : nil)
        }
    }
}
