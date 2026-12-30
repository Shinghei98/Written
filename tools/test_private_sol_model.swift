// Synthetic-only transport. Each exchange pauses until the test supplies its response.
import Combine
import Foundation

private struct CheckFailed: Error { let line: UInt }

private func check(_ value: Bool, line: UInt = #line) throws {
    guard value else { throw CheckFailed(line: line) }
}

private actor PausedTransport: PrivateSolTransport {
    private var pending: [(PrivateSolRequest, CheckedContinuation<PrivateSolResponse, Error>)] = []

    func exchange(_ request: PrivateSolRequest) async throws -> PrivateSolResponse {
        try await withCheckedThrowingContinuation { pending.append((request, $0)) }
    }

    func request(_ op: String, line: UInt = #line) async throws -> PrivateSolRequest {
        let deadline = ContinuousClock.now + .seconds(8)
        while pending.isEmpty {
            try check(ContinuousClock.now < deadline, line: line)
            try await Task.sleep(for: .milliseconds(5))
        }
        let request = pending[0].0
        try check(request.op == op, line: line)
        return request
    }

    func respond(_ reply: PrivateSolResponse) {
        pending.removeFirst().1.resume(returning: reply)
    }

    func reject(_ error: PrivateSolError) {
        pending.removeFirst().1.resume(throwing: error)
    }

    var count: Int { pending.count }
}

private enum Fixture {
    static let sources = ["synthetic", "test_empty", "combined"].map { PrivateSolSource(id: $0, name: $0) }

    static func response(_ request: PrivateSolRequest, status: String, deck: Data? = nil,
                         ticket: String? = nil, revision: String? = nil) -> PrivateSolResponse {
        let index = request.index + (request.op == "commit" ? 1 : 0)
        let version = revision ?? "r\(index)"
        let binding = ticket ?? (request.op == "commit" ? "" : request.ticket)
        return .init(sources: sources, index: index, revision: version, status: status, ticket: binding, deck: deck)
    }

    static func ready(_ request: PrivateSolRequest, brokenAlternative: Bool = false) throws -> PrivateSolResponse {
        let source = sources[request.index].id
        let limit = source == "combined" ? 8 : 3
        let count = source == "test_empty" ? 0 : limit
        let nodes = (0..<count).map { offset -> [String: Any] in
            let next = offset + 1 < limit ? offset + 2 : 0
            let alternative = brokenAlternative && offset == 1 ? 999 : next
            return ["id": offset + 1, "kind": offset == 0 ? "consolidation" : "extension",
                    "question": "Synthetic prompt \(offset)?", "why": "Synthetic observation.",
                    "next": ["yes": next, "no": next, "skip": next, "favourite": alternative]]
        }
        let deck: [String: Any] = ["version": 1, "ticket": request.ticket, "source": source,
                                   "revision": request.revision, "limit": limit,
                                   "root": nodes.isEmpty ? 0 : 1, "nodes": nodes]
        return response(request, status: "ready", deck: try JSONSerialization.data(withJSONObject: deck))
    }
}

private actor AutomatedTransport: PrivateSolTransport {
    private var operations: [String] = []
    var calls: [String] { operations }

    func exchange(_ request: PrivateSolRequest) async throws -> PrivateSolResponse {
        operations.append(request.op)
        switch request.op {
        case "state": return Fixture.response(request, status: "available")
        case "prepare": return try Fixture.ready(request)
        case "commit":
            let count = [3, 0, 8][request.index]
            try check(request.answers == Array(repeating: "yes", count: count))
            return Fixture.response(request, status: request.index == 2 ? "complete" : "available")
        default: throw CheckFailed(line: #line)
        }
    }
}

@main
@MainActor
private enum ModelTests {
    static func wait(_ model: PrivateSolModel, _ phase: PrivateSolModel.Phase, line: UInt = #line) async throws {
        let deadline = ContinuousClock.now + .seconds(5)
        while model.phase != phase {
            try check(ContinuousClock.now < deadline, line: line)
            try await Task.sleep(for: .milliseconds(5))
        }
    }

    static func pair(_ model: PrivateSolModel, _ wire: PausedTransport) async throws {
        model.pair("fixture")
        try check(model.phase == .pairing && model.deck == nil)
        let state = try await wire.request("state")
        await wire.respond(Fixture.response(state, status: "available"))
        try await wait(model, .connected)
        try check(model.deck == nil && model.index == 0)
    }

    static func readinessAndCommits() async throws {
        let wire = PausedTransport()
        let model = PrivateSolModel { _ in wire }
        var readiness: [Bool] = []
        let observed = model.$phase.sink { phase in
            if phase == .ready {
                readiness.append(model.deck?.current != nil && model.deck?.source == model.sources[model.index].id)
            }
        }
        defer { observed.cancel() }
        try await pair(model, wire)

        model.begin()
        model.begin()
        let prepare = try await wire.request("prepare")
        try check(!prepare.ticket.isEmpty && prepare.revision == "r0")
        try check(model.phase == .preparing && model.deck == nil)
        await wire.respond(Fixture.response(prepare, status: "pending"))
        let poll = try await wire.request("poll")
        try check(poll.ticket == prepare.ticket && poll.revision == prepare.revision)
        try check(model.phase == .preparing && model.deck == nil && readiness.isEmpty)

        // An invalid deep link on the unchosen favourite branch must block the entire deck.
        await wire.respond(try Fixture.ready(poll, brokenAlternative: true))
        try await wait(model, .failed)
        try check(model.deck == nil && readiness.isEmpty)
        model.retry()
        let retried = try await wire.request("poll")
        try check(retried.ticket == poll.ticket && model.phase == .preparing && model.deck == nil)
        await wire.respond(Fixture.response(retried, status: "ready", deck: try Fixture.ready(poll).deck,
                                           ticket: "stale"))
        try await wait(model, .failed)
        try check(model.deck == nil && readiness.isEmpty)
        model.retry()
        let final = try await wire.request("poll")
        await wire.respond(try Fixture.ready(final))
        try await wait(model, .ready)
        try check(readiness == [true])

        model.swipe(ticket: "stale", id: 1, choice: "yes")
        model.swipe(ticket: final.ticket, id: 2, choice: "yes")
        model.swipe(ticket: final.ticket, id: 1, choice: "wrong")
        try check(model.deck?.answers == [] && model.deck?.current?.id == 1)
        model.swipe(ticket: final.ticket, id: 1, choice: "favourite")
        model.swipe(ticket: final.ticket, id: 1, choice: "yes")
        model.swipe(ticket: final.ticket, id: 2, choice: "no")
        try check(model.phase == .ready && model.deck?.current?.id == 3)
        try check(model.deck?.answers == ["favourite", "no"])
        try check(await wire.count == 0)

        model.swipe(ticket: final.ticket, id: 3, choice: "skip")
        model.swipe(ticket: final.ticket, id: 3, choice: "yes")
        try check(model.phase == .saving && model.deck == nil && model.index == 0)
        let commit = try await wire.request("commit")
        try check(commit.answers == ["favourite", "no", "skip"] && commit.ticket == prepare.ticket)
        await wire.reject(.unavailable)
        try await wait(model, .failed)
        try check(model.deck == nil && model.index == 0)
        model.retry()
        let replay = try await wire.request("commit")
        try check(model.phase == .saving && replay.ticket == commit.ticket &&
                  replay.revision == commit.revision && replay.answers == commit.answers)

        // A receipt cannot silently start the next connection.
        await wire.respond(Fixture.response(replay, status: "pending", ticket: "unexpected"))
        try await wait(model, .failed)
        try check(model.index == 0 && model.deck == nil)
        model.retry()
        let receipt = try await wire.request("commit")
        await wire.respond(Fixture.response(receipt, status: "available"))
        try await wait(model, .connected)
        try check(model.index == 1 && model.deck == nil)

        model.begin()
        let empty = try await wire.request("prepare")
        await wire.respond(try Fixture.ready(empty))
        try await wait(model, .empty)
        try check(model.deck?.abstained == true && readiness == [true])
        model.swipe(ticket: empty.ticket, id: 1, choice: "yes")
        try check(model.phase == .empty)
        model.advanceEmpty()
        let emptyCommit = try await wire.request("commit")
        try check(emptyCommit.answers.isEmpty && model.phase == .saving)
        await wire.respond(Fixture.response(emptyCommit, status: "available"))
        try await wait(model, .connected)

        model.begin()
        let combined = try await wire.request("prepare")
        await wire.respond(try Fixture.ready(combined))
        try await wait(model, .ready)
        // Even the same numeric card ID cannot accept a gesture from a previous source.
        model.swipe(ticket: prepare.ticket, id: 1, choice: "no")
        for id in 1...8 {
            try check(model.deck?.current?.id == id)
            model.swipe(ticket: combined.ticket, id: id, choice: "yes")
        }
        let save = try await wire.request("commit")
        try check(save.answers.count == 8 && model.phase == .saving && model.index == 2 && model.deck == nil)
        await wire.respond(Fixture.response(save, status: "complete", revision: save.revision))
        try await wait(model, .failed)
        model.retry()
        let finish = try await wire.request("commit")
        await wire.respond(Fixture.response(finish, status: "complete"))
        try await wait(model, .complete)
        try check(model.index == 3 && model.deck == nil && readiness == [true, true])
        try check(await wire.count == 0)
    }

    static func invalidation() async throws {
        let wire = PausedTransport()
        let model = PrivateSolModel { _ in wire }
        try await pair(model, wire)
        model.begin()
        let prepare = try await wire.request("prepare")
        model.disconnect()
        try check(model.phase == .unpaired && model.sources.isEmpty && model.deck == nil)
        await wire.respond(try Fixture.ready(prepare))
        _ = try await wire.request("disconnect")
        await wire.reject(.closed)
        try await pair(model, wire)
        model.begin()
        _ = try await wire.request("prepare")
        await wire.reject(.closed)
        try await wait(model, .unpaired)
        try check(model.sources.isEmpty && model.deck == nil)
    }

    static func driver() async throws {
        let wire = AutomatedTransport()
        var reports: [InterviewMetrics] = []
        try await PrivateSolInterview.run(PrivateSolModel { _ in wire }, code: "fixture") { reports.append($0) }
        try check(await wire.calls == ["state", "prepare", "commit", "prepare", "commit", "prepare", "commit"])
        try check(reports.count == 4)
        guard let final = reports.last else { throw CheckFailed(line: #line) }
        try check(final.finished && final.completed.map(\.swipeMs.count) == [3, 0, 8])
        try check(final.completed.map(\.abstained) == [false, true, false])
        try check(final.completed.map(\.personality) == [false, false, true])
        // Exercise the same simulator-to-host file boundary as the live driver,
        // using only temporary, synthetic files created by the test shell.
        try check(CommandLine.arguments.count == 2)
        let directory = URL(fileURLWithPath: CommandLine.arguments[1])
        try check(try InterviewFiles.pairing(directory.appendingPathComponent("pairing").path) == "synthetic\n")
        for rejected in ["public", "link"] {
            do {
                _ = try InterviewFiles.pairing(directory.appendingPathComponent(rejected).path)
                throw CheckFailed(line: #line)
            } catch PrivateSolInterview.Failure.invalidFile {}
        }
        let output = directory.appendingPathComponent("metrics.json")
        for report in reports { try InterviewFiles.save(report, to: output) }
        let text = String(decoding: try Data(contentsOf: output), as: UTF8.self)
        for value in ["fixture", "ynthetic", "yes", "ticket", "revision", "question"] {
            try check(!text.contains(value))
        }
    }

    static func main() async {
        umask(0o077)
        do {
            try await readinessAndCommits()
            try await invalidation()
            try await driver()
            print("Native model readiness, four choices, retries, receipts, invalidation and interview metrics passed.")
        } catch {
            let line = (error as? CheckFailed)?.line ?? 0
            FileHandle.standardError.write(Data("Private Sol synthetic check failed at line \(line).\n".utf8))
            exit(1)
        }
    }
}
