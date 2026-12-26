// swiftc Written/Services/{PostgREST,MemoryHometown}.swift tools/test_memory_hometown.swift -o /tmp/check-hometown && /tmp/check-hometown
import Foundation

enum AppConfig {
    static let supabaseURL = URL(string: "https://example.invalid")!
    static let supabaseAnonKey = "test"
}

enum AccountScope { static var current = "first" }
enum SyncService {
    static var disconnect = false
    static func hasPendingDisconnect(owner: String) -> Bool { disconnect }
}

@MainActor final class SupabaseAuth {
    static let shared = SupabaseAuth()
    var userID: String? = AccountScope.current
    var duringRefresh: (() async -> Void)?
    func validAccessToken() async -> String? {
        if let action = duringRefresh {
            duringRefresh = nil
            await action()
        }
        return userID
    }
}

/// Intercept the actual PostgREST requests. No credentials or network required.
private final class HometownTransport: URLProtocol {
    static var response = #"[{"payload":{"source":"empty","city":null,"country":null,"countries":["BR","CN","US"]}}]"#
    static var status = 200
    static var calls = 0
    static var last = [String: Any]()
    static var path = ""
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}
    override func startLoading() {
        precondition(request.httpMethod == "POST" && request.url?.host == "example.invalid")
        precondition(request.value(forHTTPHeaderField: "Content-Profile") == "api")
        precondition(request.value(forHTTPHeaderField: "Authorization") == "Bearer " + AccountScope.current)
        Self.calls += 1
        Self.path = request.url!.lastPathComponent
        if let stream = request.httpBodyStream {
            stream.open()
            defer { stream.close() }
            Self.last = try! JSONSerialization.jsonObject(with: stream) as! [String: Any]
        } else {
            Self.last = try! JSONSerialization.jsonObject(with: request.httpBody!) as! [String: Any]
        }
        let response = HTTPURLResponse(url: request.url!, statusCode: Self.status, httpVersion: nil, headerFields: nil)!
        client!.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client!.urlProtocol(self, didLoad: Data(Self.response.utf8))
        client!.urlProtocolDidFinishLoading(self)
    }
}

@main enum HometownChecks {
    @MainActor static func main() async throws {
        typealias Transport = HometownTransport
        typealias Place = MemoryHometown.Place
        URLCache.shared = URLCache(memoryCapacity: 0, diskCapacity: 0)
        precondition(URLProtocol.registerClass(Transport.self))
        defer { URLProtocol.unregisterClass(Transport.self) }
        let empty = Transport.response
        let suggestion = #"[{"payload":{"source":"inferred","city":"São Luís","country":"BR","countries":["BR","CN","US"]}}]"#
        let saved = #"[{"payload":{"source":"user","city":"Xi’an","country":"CN"}}]"#
        let store = HometownStore()
        let owner = AccountScope.current
        let fix = Place(city: "  Xi’an  ", country: "CN")!
        precondition(Place(city: "São   Luís", country: "BR")?.city == "São Luís")
        precondition(Place(city: "常州", country: "CN") != nil)
        precondition(Place(city: "दिल्ली", country: "IN") != nil)
        precondition(Place(city: "เชียงใหม่", country: "TH") != nil)
        for name in ["", "  ", "unknown", "123", "../A", "A, B", String(repeating: "市", count: 65)] {
            precondition(Place(city: name, country: "US") == nil)
        }
        // A failed first read isn't an invitation to overwrite an unknown city.
        precondition(!store.canEdit)
        Transport.response = "[]"
        await store.refresh(owner: owner)
        precondition(store.failed && !store.canEdit && store.value == nil)
        Transport.response = empty
        await store.refresh(owner: owner)
        precondition(Transport.path == "memory_hometown" && Transport.last.isEmpty)
        precondition(store.value?.source == .empty && store.value?.place == nil && store.canEdit)
        Transport.response = suggestion
        await store.refresh(owner: owner)
        let prior = store.value
        precondition(prior?.source == .inferred && prior?.place?.city == "São Luís" && store.canEdit)

        // A refusal, a malformed response or the old guess are never save receipts.
        for (status, body) in [(503, "{}"), (200, "[]"), (200, suggestion)] {
            Transport.status = status
            Transport.response = body
            do { try await store.save(fix, owner: owner); fatalError("False confirmation") } catch {}
            precondition(store.value == prior && store.canEdit)
        }

        // Hold a previous read until after the correction has been accepted.
        var release: CheckedContinuation<Void, Never>?
        SupabaseAuth.shared.duringRefresh = { await withCheckedContinuation { release = $0 } }
        let reading = Task { await store.refresh(owner: owner) }
        while release == nil { await Task.yield() }
        precondition(store.value == prior && !store.canEdit && !store.failed)
        Transport.response = saved
        try await store.save(fix, owner: owner)
        precondition(Transport.path == "save_memory_hometown")
        precondition(Transport.last as? [String: String] == ["p_city":"Xi’an", "p_country":"CN"])
        Transport.response = suggestion
        release!.resume()
        await reading.value
        precondition(store.value?.source == .user && store.value?.place == fix && store.canEdit)

        // Another device restores the correction. A failed refresh retains it.
        let second = HometownStore()
        Transport.response = #"[{"payload":{"source":"user","city":"Xi’an","country":"CN","countries":["BR","CN","US"]}}]"#
        await second.refresh(owner: owner)
        precondition(second.value == store.value && second.canEdit)
        Transport.response = "[]"
        await second.refresh(owner: owner)
        precondition(second.failed && second.value == store.value && !second.canEdit)
        Transport.response = #"[{"payload":{"source":"cleared","city":null,"country":null}}]"#
        try await store.save(nil, owner: owner)
        precondition(Transport.last.count == 2 && Transport.last["p_city"] is NSNull && Transport.last["p_country"] is NSNull)
        precondition(store.value?.source == .cleared && store.value?.place == nil)

        // Retry on the second device must replace its cached city with the clear.
        Transport.response = #"[{"payload":{"source":"cleared","city":null,"country":null,"countries":["BR","CN","US"]}}]"#
        await second.refresh(owner: owner)
        precondition(second.canEdit && !second.failed && second.value == store.value)
        let added = Place(city: "St. Louis", country: "US")!
        Transport.response = #"[{"payload":{"source":"user","city":"St. Louis","country":"US"}}]"#
        try await second.save(added, owner: owner)
        Transport.response = #"[{"payload":{"source":"user","city":"St. Louis","country":"US","countries":["BR","CN","US"]}}]"#
        await store.refresh(owner: owner)
        precondition(store.value == second.value && store.value?.place == added && store.canEdit)

        let before = Transport.calls
        SyncService.disconnect = true
        do { try await second.save(fix, owner: owner); fatalError("Saved during disconnect") } catch is CancellationError {}
        SyncService.disconnect = false
        SupabaseAuth.shared.duringRefresh = {
            AccountScope.current = "other"
            SupabaseAuth.shared.userID = "other"
        }
        do { try await second.save(fix, owner: owner); fatalError("Saved to wrong account") } catch is CancellationError {}
        precondition(Transport.calls == before)
        Transport.response = empty
        await second.refresh(owner: AccountScope.current)
        precondition(second.value?.source == .empty && second.value?.place == nil)
        print("Hometown sync passed for server receipts, retries, delayed loads, edits, clears and account isolation.")
    }
}
