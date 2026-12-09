import Foundation

struct XDistiller {
    let oauth: OAuthPKCEService

    func collect(owner: String) async throws -> XReplaySnapshot {
        try await XReplayStore.shared.checkAvailable(owner: owner)
        try Task.checkCancellation()
        let token = try await oauth.validAccessToken()
        let capturedAt = Date()
        let me = URL(string: "https://api.x.com/2/users/me")!
        let identityData = try await load(me, bearer: token, owner: owner)
        let account = try JSONDecoder().decode(XReplaySnapshot.Identity.self, from: identityData).data
        guard XReplaySnapshot.isXID(account.id), !account.username.isEmpty else {
            throw XReplaySnapshot.Failure.invalidResponse
        }

        var pages: [XReplaySnapshot.Page] = []
        var shortfalls: [XReplaySnapshot.Shortfall] = []
        var stop: XReplaySnapshot.Failure?
        for endpoint in XReplaySnapshot.Endpoint.allCases {
            if let stop {
                shortfalls.append(.init(endpoint: endpoint, reason: "skipped: \(stop.archiveCode)"))
                continue
            }
            do {
                guard let url = endpoint.url(userID: account.id) else { throw XReplaySnapshot.Failure.invalidResponse }
                let data: Data
                do {
                    data = try await load(url, bearer: token, owner: owner)
                } catch XReplaySnapshot.Failure.http(400) where endpoint != .following {
                    // Some X app configurations reject optional long-form fields.
                    guard let compact = endpoint.url(userID: account.id, compact: true) else {
                        throw XReplaySnapshot.Failure.invalidResponse
                    }
                    data = try await load(compact, bearer: token, owner: owner)
                }
                pages.append(try .init(endpoint: endpoint, data: data))
            } catch is CancellationError {
                throw CancellationError()
            } catch XReplaySnapshot.Failure.accountChanged {
                throw XReplaySnapshot.Failure.accountChanged
            } catch let failure as XReplaySnapshot.Failure {
                shortfalls.append(.init(endpoint: endpoint, reason: failure.archiveCode))
                if failure.stopsImport { stop = failure }
            } catch let error as URLError {
                shortfalls.append(.init(endpoint: endpoint, reason: "network: \(error.code.rawValue)"))
            } catch {
                shortfalls.append(.init(endpoint: endpoint, reason: "invalid_response"))
            }
        }
        if pages.isEmpty { throw stop ?? XReplaySnapshot.Failure.invalidResponse }
        return XReplaySnapshot(runID: UUID(), capturedAt: capturedAt, accountID: account.id,
                               username: account.username, pages: pages, shortfalls: shortfalls)
    }

    private func load(_ url: URL, bearer: String, owner: String) async throws -> Data {
        try Task.checkCancellation()
        guard AccountScope.current == owner else { throw XReplaySnapshot.Failure.accountChanged }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 25)
        request.setValue("Bearer \(bearer)", forHTTPHeaderField: "Authorization")
        let (data, response) = try await URLSession.shared.data(for: request)
        try Task.checkCancellation()
        guard AccountScope.current == owner else { throw XReplaySnapshot.Failure.accountChanged }
        guard let status = (response as? HTTPURLResponse)?.statusCode else { throw XReplaySnapshot.Failure.invalidResponse }
        guard (200..<300).contains(status) else { throw XReplaySnapshot.Failure.http(status) }
        return data
    }
}
