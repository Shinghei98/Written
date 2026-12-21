#if DEBUG
import CryptoKit
import Foundation
import Security

/// Local Mac pairing for the one-time Disney+ browser pilot.
struct DisneyDesktopSession {
    struct Configuration: Decodable {
        let baseURL: URL
        let certificateSHA256: String
        let token: String
        let ownerID: String

        static var localFile: URL? {
            FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first?
                .appendingPathComponent("disney-desktop-pairing.json")
        }

        static var isPaired: Bool {
            guard let localFile else { return false }
            return FileManager.default.fileExists(atPath: localFile.path)
        }

        static func forget() {
            if let owner = SupabaseAuth.storedUserID {
                UserDefaults.standard.removeObject(forKey: pendingSessionKey(owner: owner))
            }
            if let localFile { try? FileManager.default.removeItem(at: localFile) }
        }

        fileprivate static func pendingSessionKey(owner: String) -> String {
            "disney-desktop-pending-session.\(owner)"
        }

        static func load(owner: String) throws -> Configuration {
            guard let localFile,
                  let configuration = try? JSONDecoder().decode(Configuration.self, from: Data(contentsOf: localFile)),
                  configuration.ownerID == owner,
                  let components = URLComponents(url: configuration.baseURL, resolvingAgainstBaseURL: false),
                  components.scheme == "https", let host = components.host, !host.isEmpty,
                  components.port != nil, components.user == nil, components.password == nil,
                  components.query == nil, components.fragment == nil,
                  components.path.isEmpty || components.path == "/",
                  configuration.certificateSHA256.range(of: "^[a-f0-9]{64}$", options: .regularExpression) != nil,
                  configuration.token.range(of: "^[A-Za-z0-9_-]{32,128}$", options: .regularExpression) != nil else {
                throw WebHistoryImporter.ImportError.failed("Written couldn’t read the local Disney+ desktop pairing.")
            }
            return configuration
        }
    }

    private struct Started: Decodable {
        let id: UUID
    }

    private struct Progress: Decodable {
        enum Status: String, Decodable { case waiting, ready, failed }
        let status: Status
        let frame: DisneyDesktopBrowserFrame?
    }

    private struct BridgeFailure: LocalizedError {
        let status: Int?

        var errorDescription: String? {
            if status == 404 { return "The Disney+ desktop session expired. Try connecting again." }
            return "The local Disney+ desktop session is unavailable. Check the Mac helper and try again."
        }
    }

    private static let stagedPrefix = "staged:"

    let configuration: Configuration

    @MainActor
    func stageSnapshot<Result>(owner: String, browser: DisneyDesktopBrowserModel,
                               stage: (Data) async throws -> Result) async throws -> Result {
        let sessionConfiguration = URLSessionConfiguration.ephemeral
        sessionConfiguration.waitsForConnectivity = true
        sessionConfiguration.timeoutIntervalForResource = 45
        let client = URLSession(configuration: sessionConfiguration, delegate: DesktopCertificate(configuration), delegateQueue: nil)
        defer {
            browser.sendInput = nil
            browser.frame = nil
            client.finishTasksAndInvalidate()
        }

        guard SupabaseAuth.storedUserID == owner, !Task.isCancelled else { throw CancellationError() }
        let key = Configuration.pendingSessionKey(owner: owner)
        let defaults = UserDefaults.standard
        if let pending = defaults.string(forKey: key), pending.hasPrefix(Self.stagedPrefix),
           let stagedID = UUID(uuidString: String(pending.dropFirst(Self.stagedPrefix.count))) {
            guard await close(stagedID, using: client) else { throw BridgeFailure(status: nil) }
            defaults.removeObject(forKey: key)
            guard SupabaseAuth.storedUserID == owner, !Task.isCancelled else { throw CancellationError() }
        }
        let id: UUID
        if let pending = defaults.string(forKey: key), let savedID = UUID(uuidString: pending) {
            id = savedID
        } else {
            let created = try await request("POST", path: ["session"], using: client, expectedStatus: 201)
            id = try JSONDecoder().decode(Started.self, from: created).id
            guard SupabaseAuth.storedUserID == owner else {
                _ = await close(id, using: client)
                throw CancellationError()
            }
            defaults.set(id.uuidString, forKey: key)
        }
        let path = ["session", id.uuidString.lowercased()]
        browser.sendInput = { input in
            guard SupabaseAuth.storedUserID == owner, !Task.isCancelled else { throw CancellationError() }
            let body = try JSONEncoder().encode(input)
            _ = try await request("POST", path: path + ["input"], using: client, expectedStatus: 204, body: body)
        }

        do {
            while true {
                guard SupabaseAuth.storedUserID == owner, !Task.isCancelled else { throw CancellationError() }
                let result = try await request("GET", path: path, using: client, expectedStatus: 200)
                let progress = try JSONDecoder().decode(Progress.self, from: result)
                switch progress.status {
                case .waiting:
                    let frame = progress.frame.flatMap { frame in
                        ["", "disneyplus.com", "www.disneyplus.com"].contains(frame.origin) ? frame : nil
                    }
                    if browser.frame?.image != frame?.image || browser.frame?.keyboard != frame?.keyboard
                        || browser.frame?.origin != frame?.origin {
                        browser.frame = frame
                    }
                    try await Task.sleep(for: .milliseconds(frame == nil ? 600 : 350))
                case .failed:
                    defaults.removeObject(forKey: key)
                    _ = await close(id, using: client)
                    throw WebHistoryImporter.ImportError.failed("The Disney+ desktop session couldn’t return activity. Start a new connection to try again.")
                case .ready:
                    guard SupabaseAuth.storedUserID == owner, !Task.isCancelled else { throw CancellationError() }
                    browser.sendInput = nil
                    browser.frame = nil
                    browser.isSaving = true
                    guard let body = try JSONSerialization.jsonObject(with: result) as? [String: Any],
                          let snapshot = body["snapshot"] as? [String: Any] else {
                        throw WebHistoryImporter.ImportError.failed("The Disney+ desktop session returned an invalid snapshot.")
                    }
                    let staged = try await stage(JSONSerialization.data(withJSONObject: snapshot))
                    // A retry can reuse the captured activity until local archive staging succeeds.
                    // After staging, the archive queue owns the retry to Supabase.
                    if SupabaseAuth.storedUserID == owner, !Task.isCancelled {
                        defaults.set(Self.stagedPrefix + id.uuidString, forKey: key)
                    }
                    if await close(id, using: client) { defaults.removeObject(forKey: key) }
                    return staged
                }
            }
        } catch {
            if Task.isCancelled || error is CancellationError {
                defaults.removeObject(forKey: key)
                _ = await close(id, using: client)
            } else if (error as? BridgeFailure)?.status == 404 {
                defaults.removeObject(forKey: key)
            }
            throw error
        }
    }

    private func close(_ id: UUID, using client: URLSession) async -> Bool {
        // Start outside the current cancellation so the paired Mac can discard the session.
        let cleanup = Task {
            do {
                _ = try await request("DELETE", path: ["session", id.uuidString.lowercased()], using: client, expectedStatus: 204)
                return true
            } catch {
                return (error as? BridgeFailure)?.status == 404
            }
        }
        return await cleanup.value
    }

    private func request(_ method: String, path: [String], using client: URLSession, expectedStatus: Int,
                         body: Data? = nil) async throws -> Data {
        let url = path.reduce(configuration.baseURL) { $0.appendingPathComponent($1) }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 12)
        request.httpMethod = method
        request.setValue("Bearer \(configuration.token)", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let body {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = body
        }
        let (data, response) = try await client.data(for: request)
        let status = (response as? HTTPURLResponse)?.statusCode
        guard status == expectedStatus else {
            throw BridgeFailure(status: status)
        }
        return data
    }
}

private final class DesktopCertificate: NSObject, URLSessionTaskDelegate, Sendable {
    private let host: String?
    private let port: Int?
    private let pin: String

    init(_ configuration: DisneyDesktopSession.Configuration) {
        host = configuration.baseURL.host
        port = configuration.baseURL.port
        pin = configuration.certificateSHA256
    }

    func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        let protection = challenge.protectionSpace
        guard protection.authenticationMethod == NSURLAuthenticationMethodServerTrust,
              protection.host == host, protection.port == port, let trust = protection.serverTrust,
              let certificate = (SecTrustCopyCertificateChain(trust) as? [SecCertificate])?.first else {
            completionHandler(.cancelAuthenticationChallenge, nil)
            return
        }
        let digest = SHA256.hash(data: SecCertificateCopyData(certificate) as Data)
            .map { String(format: "%02x", $0) }.joined()
        guard digest == pin else {
            completionHandler(.cancelAuthenticationChallenge, nil)
            return
        }
        completionHandler(.useCredential, URLCredential(trust: trust))
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}
#endif
