// Native interview driver. Both the offline tests and the opt-in simulator
// exercise the real view model and fully expanded deck, without a UI test tap delay.
import Combine
import Darwin
import Foundation

struct InterviewMetrics: Encodable {
    struct Stage: Encodable {
        let ordinal: Int
        let personality: Bool
        let abstained: Bool
        let preparationMs: Double
        let swipeMs: [Double]
        let commitMs: Double
    }
    var expectedStages = 0
    var completed: [Stage] = []
    var finished = false
}

@MainActor
enum PrivateSolInterview {
    enum Failure: String, Error {
        case pairing, notFresh, preparation, invalidDeck, invalidSwipe, failedCommit, timeout, invalidFile
    }

    // Observe the actual publication. A timeout can only fail the run.
    static func transition(_ model: PrivateSolModel, from phase: PrivateSolModel.Phase) async throws
        -> ContinuousClock.Instant {
        let (events, channel) = AsyncStream<ContinuousClock.Instant>.makeStream()
        let observation = model.$phase.sink { next in
            if next != phase {
                channel.yield(.now)
                channel.finish()
            }
        }
        let deadline = Task {
            try await Task.sleep(for: .seconds(900))
            channel.finish()
        }
        defer { observation.cancel(); deadline.cancel() }
        for await instant in events { return instant }
        throw Failure.timeout
    }

    private static func elapsed(_ start: ContinuousClock.Instant, _ end: ContinuousClock.Instant) -> Double {
        let duration = start.duration(to: end).components
        return Double(duration.seconds) * 1_000 + Double(duration.attoseconds) / 1e15
    }

    static func run(_ model: PrivateSolModel, code: String,
                    report: (InterviewMetrics) throws -> Void) async throws {
        model.pair(code)
        guard model.phase == .pairing else { throw Failure.pairing }
        _ = try await transition(model, from: .pairing)
        guard model.phase != .unpaired else { throw Failure.pairing }
        guard model.phase == .connected, model.index == 0 else { throw Failure.notFresh }

        let sources = model.sources
        var metrics = InterviewMetrics(expectedStages: sources.count)
        try report(metrics)
        for (index, source) in sources.enumerated() {
            guard model.phase == .connected, model.index == index, model.deck == nil,
                  model.sources == sources else { throw Failure.failedCommit }
            let start = ContinuousClock.now
            model.begin()
            guard model.phase == .preparing, model.deck == nil else { throw Failure.preparation }
            let prepared = try await transition(model, from: .preparing)
            guard let initial = model.deck, initial.source == source.id, initial.answers.isEmpty,
                  model.phase == (initial.abstained ? .empty : .ready) else { throw Failure.invalidDeck }

            // No sleeps, awaits or extra requests between answers.
            var times: [Double] = []
            if initial.abstained { model.advanceEmpty() }
            while model.phase == .ready {
                guard let deck = model.deck, let card = deck.current, times.count < initial.limit,
                      deck.ticket == initial.ticket, deck.revision == initial.revision,
                      deck.answers == Array(repeating: "yes", count: times.count) else {
                    throw Failure.invalidSwipe
                }
                let tap = ContinuousClock.now
                model.swipe(ticket: deck.ticket, id: card.id, choice: "yes")
                times.append(elapsed(tap, .now))
            }
            guard model.phase == .saving, model.index == index, model.deck == nil else {
                throw Failure.invalidSwipe
            }
            let saving = ContinuousClock.now
            let saved = try await transition(model, from: .saving)
            let last = index + 1 == sources.count
            guard model.index == index + 1, model.phase == (last ? .complete : .connected),
                  model.deck == nil, model.sources == sources else { throw Failure.failedCommit }
            metrics.completed.append(.init(ordinal: index + 1, personality: source.id == "combined",
                                           abstained: initial.abstained, preparationMs: elapsed(start, prepared),
                                           swipeMs: times, commitMs: elapsed(saving, saved)))
            metrics.finished = last
            try report(metrics)
        }
    }
}

enum InterviewFiles {
    static func pairing(_ path: String) throws -> String {
        let descriptor = open(path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
        guard descriptor >= 0 else { throw PrivateSolInterview.Failure.invalidFile }
        defer { close(descriptor) }
        var info = stat()
        guard fstat(descriptor, &info) == 0, info.st_mode & S_IFMT == S_IFREG,
              info.st_uid == geteuid(), info.st_nlink == 1, info.st_mode & 0o7777 == 0o600,
              (1...128).contains(info.st_size) else { throw PrivateSolInterview.Failure.invalidFile }
        let file = FileHandle(fileDescriptor: descriptor, closeOnDealloc: false)
        guard let bytes = try file.read(upToCount: 129), bytes.count == info.st_size,
              let code = String(data: bytes, encoding: .utf8) else { throw PrivateSolInterview.Failure.invalidFile }
        return code
    }

    static func save(_ metrics: InterviewMetrics, to output: URL) throws {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        try encoder.encode(metrics).write(to: output, options: .atomic)
    }
}

// Keep the live transport outside the test entry point.
#if PRIVATE_SOL_LIVE && targetEnvironment(simulator)
@main
enum LiveSolInterview {
    @MainActor
    static func main() async {
        umask(0o077)
        do {
            let args = CommandLine.arguments
            guard args.count == 4, args[1] == "--live" else { throw PrivateSolInterview.Failure.invalidFile }
            let output = URL(fileURLWithPath: args[3])
            try await PrivateSolInterview.run(PrivateSolModel(), code: InterviewFiles.pairing(args[2])) { report in
                try InterviewFiles.save(report, to: output)
                print("Completed \(report.completed.count) of \(report.expectedStages) stages.")
            }
        } catch {
            // Avoid printing provider messages, URLs, error bodies, codes, tickets or answers.
            let reason = (error as? PrivateSolInterview.Failure)?.rawValue ?? "localIO"
            FileHandle.standardError.write(Data("Private interview stopped (\(reason)).\n".utf8))
            exit(1)
        }
    }
}
#endif
