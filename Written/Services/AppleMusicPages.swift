import Foundation

/// Follow the continuation for one already-authorized Apple Music endpoint.
/// Page bodies are handed to the archive before any JSON projection.
enum AppleMusicPages {
    private static let baseURL = URL(string: "https://api.music.apple.com")!

    enum Failure: Error {
        case invalidContinuation
        case repeatedContinuation
        case invalidResponse
    }

    static func read(
        path: String,
        request: (URLRequest) async throws -> Data,
        capture: (URLRequest, Data) async -> Void
    ) async throws -> [[String: Any]] {
        guard let first = URL(string: path, relativeTo: baseURL)?.absoluteURL,
              allowed(first), let original = URLComponents(url: first, resolvingAgainstBaseURL: false)
        else { throw Failure.invalidContinuation }

        let requiredQuery = original.queryItems ?? []
        var url = first
        var visited: Set<String> = []
        var resources: [[String: Any]] = []

        while true {
            try Task.checkCancellation()
            // Compare query values as well as the path, independent of Apple's query order.
            guard var canonical = URLComponents(url: url, resolvingAgainstBaseURL: false) else {
                throw Failure.invalidContinuation
            }
            canonical.queryItems = canonical.queryItems?.sorted {
                ($0.name, $0.value ?? "") < ($1.name, $1.value ?? "")
            }
            guard visited.insert(canonical.string ?? url.absoluteString).inserted else {
                throw Failure.repeatedContinuation
            }

            let get = URLRequest(url: url)
            let body = try await request(get)
            await capture(get, body)
            guard let json = try JSONSerialization.jsonObject(with: body) as? [String: Any],
                  let items = json["data"] as? [[String: Any]]
            else { throw Failure.invalidResponse }
            resources.append(contentsOf: items)
            guard let next = json["next"], !(next is NSNull) else { return resources }
            guard let continuation = next as? String, !continuation.isEmpty,
                  let resolved = URL(string: continuation, relativeTo: url)?.absoluteURL,
                  allowed(resolved), resolved.path == first.path,
                  var parts = URLComponents(url: resolved, resolvingAgainstBaseURL: false)
            else { throw Failure.invalidContinuation }

            // Apple may give only the offset. Preserve e.g. include=catalog on every page.
            let nextQuery = parts.queryItems ?? []
            let present = Set(nextQuery.map(\.name))
            parts.queryItems = nextQuery + requiredQuery.filter { !present.contains($0.name) }
            guard let nextURL = parts.url else { throw Failure.invalidContinuation }
            url = nextURL
        }
    }

    private static func allowed(_ url: URL) -> Bool {
        url.scheme == "https" && url.host == baseURL.host && (url.port == nil || url.port == 443)
            && url.user == nil && url.password == nil && url.fragment == nil
            && url.path.hasPrefix("/v1/me/")
    }
}
