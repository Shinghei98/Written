import Foundation

struct XDistiller {
    let oauth: OAuthPKCEService

    func collect(owner: String) async throws -> XReplaySnapshot.Entry {
        let store = XReplayStore.shared
        try await store.checkAvailable(owner: owner)
        try Task.checkCancellation()
        let bearer = try await oauth.validAccessToken()
        let me = URL(string: "https://api.x.com/2/users/me")!
        let identityData = try await load(me, bearer: bearer, owner: owner)
        let account = try JSONDecoder().decode(XReplaySnapshot.Identity.self, from: identityData).data
        guard XReplaySnapshot.isXID(account.id), !account.username.isEmpty else {
            throw XReplaySnapshot.Failure.invalidResponse
        }
        let capture = XReplaySnapshot(runID: UUID(), capturedAt: Date(), accountID: account.id,
                                      username: account.username)
        var outcomes: [XReplaySnapshot.Outcome] = []
        var stop: XReplaySnapshot.Failure?
        var uploadAsCollected = true
        for endpoint in XReplaySnapshot.Endpoint.allCases {
            var outcome = XReplaySnapshot.Outcome(endpoint: endpoint)
            if let stop {
                outcome.addReason("skipped: \(stop.archiveCode)")
                outcomes.append(outcome)
                continue
            }
            var pagination = XReplaySnapshot.Pagination()
            var compact = false
            while true {
                do {
                    let data: Data
                    do {
                        data = try await load(endpoint, userID: account.id, cursor: pagination.cursor,
                                              compact: compact, bearer: bearer, owner: owner)
                    } catch XReplaySnapshot.Failure.http(400) where pagination.pageNumber == 1 && !compact {
                        // Retry the first page once if X rejects an optional field.
                        compact = true
                        outcome.addReason("optional_fields_unavailable")
                        continue
                    }
                    let page = try XReplaySnapshot.Page(endpoint: endpoint, number: pagination.pageNumber, data: data)
                    do {
                        try await store.stage(.init(capture: capture, page: page, report: nil), owner: owner)
                    } catch is CancellationError {
                        throw CancellationError()
                    } catch XReplaySnapshot.Failure.accountChanged {
                        throw XReplaySnapshot.Failure.accountChanged
                    } catch {
                        throw XReplaySnapshot.Failure.archiveInterrupted
                    }
                    outcome.pages += 1
                    outcome.items += page.count
                    if page.hasErrors { outcome.addReason("x_partial_response") }
                    if uploadAsCollected {
                        switch await store.flush(owner: owner, expecting: capture.runID) {
                        case .saved: break
                        case .pending: uploadAsCollected = false
                        case .discarded: throw XReplaySnapshot.Failure.archiveInterrupted
                        }
                    }
                    guard try pagination.advance(after: page) else { break }
                } catch is CancellationError {
                    throw CancellationError()
                } catch XReplaySnapshot.Failure.accountChanged {
                    throw XReplaySnapshot.Failure.accountChanged
                } catch XReplaySnapshot.Failure.archiveInterrupted {
                    throw XReplaySnapshot.Failure.archiveInterrupted
                } catch let failure as XReplaySnapshot.Failure {
                    outcome.addReason(failure.archiveCode)
                    if failure.stopsImport { stop = failure }
                    break
                } catch let error as URLError {
                    outcome.addReason("network: \(error.code.rawValue)")
                    break
                } catch {
                    outcome.addReason("invalid_response")
                    break
                }
            }
            outcomes.append(outcome)
        }
        guard outcomes.contains(where: { $0.pages > 0 }) else {
            throw stop ?? XReplaySnapshot.Failure.invalidResponse
        }
        let entry = XReplaySnapshot.Entry(capture: capture, page: nil, report: .init(outcomes: outcomes))
        try await store.stage(entry, owner: owner)
        return entry
    }

    private func load(_ endpoint: XReplaySnapshot.Endpoint, userID: String, cursor: String?,
                      compact: Bool, bearer: String, owner: String) async throws -> Data {
        guard let url = endpoint.url(userID: userID, cursor: cursor, compact: compact) else {
            throw XReplaySnapshot.Failure.invalidResponse
        }
        return try await load(url, bearer: bearer, owner: owner)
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
