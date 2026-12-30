#if WRITTEN_PRIVATE_SOL
import Foundation
import Combine

struct PrivateSolSource: Identifiable, Codable, Sendable, Equatable {
    let id: String
    let name: String
}

struct PrivateSolRequest: Encodable, Sendable {
    let op: String
    let index: Int
    let revision: String
    let ticket: String
    let answers: [String]
}

struct PrivateSolResponse: Decodable, Sendable {
    let sources: [PrivateSolSource]
    let index: Int
    let revision: String
    let status: String
    let ticket: String
    let deck: Data?
}

enum PrivateSolError: Error { case invalid, unavailable, closed }

protocol PrivateSolTransport: Sendable {
    func exchange(_ value: PrivateSolRequest) async throws -> PrivateSolResponse
}

private final class DenyRedirect: NSObject, URLSessionTaskDelegate, Sendable {
    nonisolated func urlSession(_ session: URLSession, task: URLSessionTask,
                              willPerformHTTPRedirection response: HTTPURLResponse,
                              newRequest request: URLRequest,
                              completionHandler: @escaping @Sendable (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

/// The operator supplies a per-session invitation outside TestFlight. No
/// credentials are in the bundle, persisted to defaults or put in a URL.
private struct PrivateSolAPI: PrivateSolTransport {
    let url: URL
    let token: String
    init(_ text: String) throws {
        let parts = text.trimmingCharacters(in: .whitespacesAndNewlines)
            .split(separator: ".", omittingEmptySubsequences: false)
        guard parts.count == 2, parts[0].count == 10, parts[1].count == 43,
              parts[0].allSatisfy({ $0.isASCII && ($0.isLowercase || $0.isNumber) }),
              parts[1].allSatisfy({ $0.isASCII && ($0.isLetter || $0.isNumber || $0 == "-" || $0 == "_") }),
              let endpoint = URL(string: "https://\(parts[0]).execute-api.us-east-1.amazonaws.com/review")
        else { throw PrivateSolError.invalid }
        url = endpoint
        token = String(parts[1])
    }

    func exchange(_ value: PrivateSolRequest) async throws -> PrivateSolResponse {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.httpCookieStorage = nil
        configuration.urlCredentialStorage = nil
        configuration.urlCache = nil
        configuration.timeoutIntervalForRequest = 25
        let session = URLSession(configuration: configuration, delegate: DenyRedirect(), delegateQueue: nil)
        defer { session.finishTasksAndInvalidate() }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData)
        request.httpMethod = "POST"
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = try JSONEncoder().encode(value)
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse else { throw PrivateSolError.invalid }
        if [401,403,410].contains(http.statusCode) { throw PrivateSolError.closed }
        guard http.statusCode == 200, data.count < 8 * 1024 * 1024 else {
            throw PrivateSolError.unavailable
        }
        return try JSONDecoder().decode(PrivateSolResponse.self, from: data)
    }
}

@MainActor
final class PrivateSolModel: ObservableObject {
    enum Phase: Equatable {
        case unpaired, pairing, connected, preparing, ready, saving, complete, failed, empty
    }
    @Published private(set) var phase: Phase = .unpaired
    @Published private(set) var sources: [PrivateSolSource] = []
    @Published private(set) var index = 0
    @Published private(set) var deck: PrivateSolDeck?
    @Published private(set) var message = ""

    private var transport: (any PrivateSolTransport)?
    private var revision = ""
    private var attempt: Task<Void, Never>?
    private var generation = UUID()
    private var pending: PrivateSolRequest?
    private let connect: (String) throws -> any PrivateSolTransport

    init(connect: @escaping (String) throws -> any PrivateSolTransport = { try PrivateSolAPI($0) }) {
        self.connect = connect
    }

    func pair(_ code: String) {
        guard phase == .unpaired else { return }
        do {
            transport = try connect(code)
            send(PrivateSolRequest(op: "state", index: 0, revision: "", ticket: "", answers: []))
        } catch { message = "Check your pairing code and try again." }
    }

    func begin() {
        guard phase == .connected, sources.indices.contains(index) else { return }
        send(PrivateSolRequest(op: "prepare", index: index, revision: revision,
                               ticket: UUID().uuidString.lowercased(), answers: []))
    }

    func swipe(ticket: String, id: Int, choice: String) {
        guard phase == .ready, var cursor = deck, ticket == cursor.ticket,
              cursor.revision == revision, cursor.current?.id == id else { return }
        do { try cursor.swipe(id: id, choice: choice) } catch { return }
        if cursor.current == nil { commit(cursor) } else { deck = cursor }
    }

    func advanceEmpty() {
        guard phase == .empty, let cursor = deck, cursor.abstained else { return }
        commit(cursor)
    }

    private func commit(_ cursor: PrivateSolDeck) {
        send(PrivateSolRequest(op: "commit", index: index, revision: revision,
                               ticket: cursor.ticket, answers: cursor.answers))
    }

    func retry() {
        guard phase == .failed, let request = pending else { return }
        send(request)
    }

    private func clear(_ explanation: String = "") {
        generation = UUID()
        attempt?.cancel()
        attempt = nil
        pending = nil
        transport = nil
        deck = nil
        revision = ""
        sources = []
        index = 0
        phase = .unpaired
        message = explanation
    }

    func disconnect() {
        let api = transport
        let request = PrivateSolRequest(op: "disconnect", index: index, revision: revision,
                                        ticket: "", answers: [])
        clear()
        if let api {
            Task { _ = try? await api.exchange(request) }
        }
    }

    private func send(_ original: PrivateSolRequest) {
        guard let api = transport else { return }
        attempt?.cancel()
        let run = UUID()
        generation = run
        pending = original
        deck = nil
        message = ""
        phase = original.op == "state" ? .pairing : (original.op == "commit" ? .saving : .preparing)
        attempt = Task { [weak self] in
            var request = original
            do {
                while !Task.isCancelled {
                    let reply = try await api.exchange(request)
                    guard let self, self.generation == run, !Task.isCancelled else { return }
                    if let poll = try self.receive(reply, for: request) {
                        request = poll
                        try await Task.sleep(for: .seconds(2))
                    } else { return }
                }
            } catch {
                guard let self, self.generation == run, !Task.isCancelled else { return }
                if original.op == "state" || (error as? PrivateSolError) == .closed {
                    self.clear("The private session is unavailable. Check your pairing code.")
                } else {
                    self.phase = .failed
                    self.message = "We couldn't load the complete interview. Your last step can be checked again."
                }
            }
        }
    }

    private func receive(_ value: PrivateSolResponse, for request: PrivateSolRequest) throws -> PrivateSolRequest? {
        let list = value.sources
        guard !list.isEmpty, list.count <= 100, list.last?.id == "combined",
              Set(list.map(\.id)).count == list.count,
              list.allSatisfy({ !$0.id.isEmpty && !$0.name.isEmpty && $0.name.count <= 80 }),
              sources.isEmpty || list == sources, !value.revision.isEmpty,
              (0...list.count).contains(value.index) else { throw PrivateSolError.invalid }
        if request.op != "state" {
            if request.op == "commit" {
                // A receipt may advance to the next consent screen or finish the
                // interview. It cannot start analysis on that source's behalf.
                guard value.index == request.index + 1, value.revision != request.revision,
                      value.status == (value.index == list.count ? "complete" : "available"),
                      value.ticket.isEmpty, value.deck == nil else {
                    throw PrivateSolError.invalid
                }
            } else {
                guard value.index == request.index, value.revision == request.revision,
                      value.ticket == request.ticket else { throw PrivateSolError.invalid }
            }
        }
        if value.index == list.count {
            guard value.status == "complete", value.deck == nil else { throw PrivateSolError.invalid }
            sources = list
            index = value.index
            revision = value.revision
            phase = .complete
            pending = nil
            return nil
        }
        let source = list[value.index].id
        let next: Phase
        var cursor: PrivateSolDeck?
        switch value.status {
        case "available":
            guard value.deck == nil, value.ticket.isEmpty,
                  request.op == "state" || request.op == "commit" else { throw PrivateSolError.invalid }
            next = .connected
        case "pending":
            guard !value.ticket.isEmpty, value.deck == nil else { throw PrivateSolError.invalid }
            next = .preparing
        case "ready":
            guard let bytes = value.deck, !value.ticket.isEmpty else { throw PrivateSolError.invalid }
            let installed = try PrivateSolDeck.decode(bytes, source: source,
                                                      revision: value.revision, ticket: value.ticket)
            cursor = installed
            next = installed.abstained ? .empty : .ready
        default: throw PrivateSolError.unavailable
        }
        sources = list
        index = value.index
        revision = value.revision
        deck = cursor
        phase = next
        if next == .preparing {
            let poll = PrivateSolRequest(op: "poll", index: index, revision: revision,
                                         ticket: value.ticket, answers: [])
            pending = poll
            return poll
        }
        pending = nil
        return nil
    }
}
#endif
