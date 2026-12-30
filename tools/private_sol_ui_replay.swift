// Standalone offline replay host. No app target membership, credentials,
// screenshots, UI labels or personal source data in its report.
#if targetEnvironment(simulator) || (os(macOS) && WRITTEN_PRIVATE_REPLAY)
import Foundation
#if targetEnvironment(simulator)
import SwiftUI
import UIKit
import Vision
#endif

private struct ReplayFailure: Error {
    let line: UInt
    init(_ line: UInt = #line) { self.line = line }
}

private func require(_ condition: Bool, _ line: UInt = #line) throws {
    if !condition { throw ReplayFailure(line) }
}

private actor ReplayWire: PrivateSolTransport {
    private struct Delivery: Decodable {
        let source, ticket, revision: String
    }
    private let list: [Delivery]
    private let originals: [Data]
    private let sources: [PrivateSolSource]
    private var preparation = 0
    private var released = 0

    init(_ bytes: Data) throws {
        let metadata = try JSONDecoder().decode([Delivery].self, from: bytes)
        guard let items = try JSONSerialization.jsonObject(with: bytes) as? [[String: Any]],
              !items.isEmpty, metadata.last?.source == "combined" else { throw ReplayFailure() }
        list = metadata
        sources = metadata.map { .init(id: $0.source, name: $0.source.replacingOccurrences(of: "_", with: " ").capitalized) }
        originals = try zip(metadata, items).map { envelope, item in
            let data = try JSONSerialization.data(withJSONObject: item)
            _ = try PrivateSolDeck.decode(data, source: envelope.source,
                                          revision: envelope.revision, ticket: envelope.ticket)
            return data
        }
    }

    func release() { released += 1 }

    func abstains(at index: Int) throws -> Bool {
        let envelope = list[index]
        return try PrivateSolDeck.decode(originals[index], source: envelope.source,
                                         revision: envelope.revision, ticket: envelope.ticket).abstained
    }

    func exchange(_ request: PrivateSolRequest) async throws -> PrivateSolResponse {
        let index = request.index
        let revision = list[index].revision
        switch request.op {
        case "state":
            return .init(sources: sources, index: 0, revision: revision, status: "available", ticket: "", deck: nil)
        case "prepare":
            preparation += 1
            #if targetEnvironment(simulator)
            while released < preparation { try await Task.sleep(for: .milliseconds(5)) }
            // Exercise failure and abstention before a fresh pairing for real decks.
            if preparation == 1 { throw PrivateSolError.unavailable }
            #endif
            var item = try JSONSerialization.jsonObject(with: originals[index]) as! [String: Any]
            // The local view model binds its request to a fresh ticket.
            item["ticket"] = request.ticket
            #if targetEnvironment(simulator)
            if preparation == 2 {
                item["root"] = 0
                item["nodes"] = []
            }
            #endif
            return .init(sources: sources, index: index, revision: revision, status: "ready",
                         ticket: request.ticket, deck: try JSONSerialization.data(withJSONObject: item))
        case "commit":
            let envelope = list[index]
            var cursor = try PrivateSolDeck.decode(originals[index], source: envelope.source,
                                                   revision: revision, ticket: envelope.ticket)
            while let card = cursor.current { try cursor.swipe(id: card.id, choice: "yes") }
            try require(cursor.answers == request.answers)
            let last = index + 1 == list.count
            return .init(sources: sources, index: index + 1, revision: last ? UUID().uuidString : list[index + 1].revision,
                         status: last ? "complete" : "available", ticket: "", deck: nil)
        default: throw PrivateSolError.closed
        }
    }
}

#if os(macOS)
// A paired check of the native publication and swipe path. No pixels, UI
// actions, model calls, remote services or artificial delays in this mode.
@main
enum ModelReplay {
    @MainActor static func main() async throws {
        let inputs = try CommandLine.arguments.dropFirst().map { path in
            try Data(contentsOf: URL(fileURLWithPath: path))
        }
        try require(!inputs.isEmpty)
        var times = Array(repeating: [Double](), count: inputs.count)
        var cards = Array(repeating: 0, count: inputs.count)
        var stages = cards
        for round in 0...20 {
            for j in inputs.indices {
                let i = (j + round) % inputs.count
                let wire = try ReplayWire(inputs[i])
                let model = PrivateSolModel { _ in wire }
                var done = false
                try await PrivateSolInterview.run(model, code: "offline") { metrics in
                    guard metrics.finished else { return }
                    try require(metrics.completed.count == metrics.expectedStages)
                    done = true
                    let samples = metrics.completed.flatMap { $0.swipeMs }
                    if round == 0 {
                        stages[i] = metrics.completed.count
                        cards[i] = samples.count
                    } else {
                        try require(samples.count == cards[i] && metrics.completed.count == stages[i])
                        times[i] += samples
                    }
                }
                try require(done)
            }
        }
        for i in inputs.indices {
            let values = times[i].sorted()
            let stats = ["stages": Double(stages[i]), "cards": Double(cards[i]),
                         "samples": Double(values.count),
                         "medianMs": values.isEmpty ? 0 : values[values.count/2],
                         "p95Ms": values.isEmpty ? 0 : values[(values.count*95-1)/100]]
            print(String(decoding: try JSONEncoder().encode(stats), as: UTF8.self))
        }
    }
}
#else
@MainActor
private final class ScreenReplay {
    let model: PrivateSolModel
    let wire: ReplayWire
    var counts = [String: Int]()
    private let output: URL

    init(bytes: Data, output: URL) throws {
        let transport = try ReplayWire(bytes)
        model = PrivateSolModel { _ in transport }
        wire = transport
        self.output = output
    }

    func save() throws {
        try JSONEncoder().encode(counts).write(to: output, options: .atomic)
    }

    func wait(_ phase: PrivateSolModel.Phase, _ line: UInt = #line) async throws {
        let end = ContinuousClock.now + .seconds(4)
        while model.phase != phase {
            try require(ContinuousClock.now < end, line)
            try await Task.sleep(for: .milliseconds(5))
        }
        try await Task.sleep(for: .milliseconds(55))
    }

    var window: UIWindow? {
        UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
            .flatMap(\.windows).first(where: \.isKeyWindow)
    }

    func elements() -> [String: NSObject] {
        var result = [String: NSObject]()
        var seen = Set<ObjectIdentifier>()
        func visit(_ node: NSObject) {
            guard seen.insert(ObjectIdentifier(node)).inserted, seen.count < 1000 else { return }
            if let id = (node as? UIAccessibilityIdentification)?.accessibilityIdentifier,
               id.hasPrefix("privateSol.") { result[id] = node }
            if let view = node as? UIView { view.subviews.forEach(visit) }
            if let children = node.accessibilityElements as? [NSObject] { children.forEach(visit) }
            let count = node.accessibilityElementCount()
            if (1...100).contains(count) {
                for i in 0..<count {
                    if let child = node.accessibilityElement(at: i) as? NSObject { visit(child) }
                }
            }
        }
        if let window { visit(window) }
        return result
    }

    // Offline Vision checks only the currently rendered screen. No pixels or
    // strings are written to disk. Allow punctuation and line breaks to differ.
    func verifyText(_ expected: String, counter: String) throws {
        guard let window else { throw ReplayFailure() }
        // Resampling a small font can merge neighbouring strokes. Retry at
        // native resolution, keeping the exact same text and controls check.
        func normalized(_ text: String) -> String {
            text.lowercased().filter { $0.isLetter || $0.isNumber }
        }
        let target = normalized(expected)
        for scale in [CGFloat(1.5), window.screen.scale, CGFloat(2)] {
            let actual = normalized(try recognize(window: window, scale: scale))
            guard actual.contains(target) else { continue }
            if counter == "text" {
                guard ["yes", "no", "skip", "favourite"].allSatisfy(actual.contains) else { continue }
                counts["allButtons", default: 0] += 1
            }
            if scale != 1.5 { counts["resampled", default: 0] += 1 }
            counts[counter, default: 0] += 1
            return
        }
        throw ReplayFailure()
    }

    private func recognize(window: UIWindow, scale: CGFloat) throws -> String {
        let format = UIGraphicsImageRendererFormat()
        format.scale = scale
        let image = UIGraphicsImageRenderer(bounds: window.bounds, format: format).image { _ in
            window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
        guard let cg = image.cgImage else { throw ReplayFailure() }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.recognitionLanguages = ["en-US"]
        request.usesLanguageCorrection = false
        try VNImageRequestHandler(cgImage: cg).perform([request])
        return (request.results ?? []).compactMap { $0.topCandidates(1).first?.string }.joined()
    }

    // Capture the live presentation only in memory. Check the card's light
    // surface and visible ink separately, excluding the top bar and controls.
    func pixels() throws -> [UInt8] {
        guard let window else { throw ReplayFailure() }
        let bounds = window.bounds
        let region = CGRect(x: 34, y: bounds.height * 0.22, width: bounds.width - 68,
                            height: bounds.height * 0.43)
        let format = UIGraphicsImageRendererFormat()
        format.scale = 1
        let image = UIGraphicsImageRenderer(bounds: region, format: format).image { _ in
            window.drawHierarchy(in: bounds, afterScreenUpdates: true)
        }
        guard let cg = image.cgImage else { throw ReplayFailure() }
        var bytes = [UInt8](repeating: 0, count: cg.width * cg.height)
        try bytes.withUnsafeMutableBytes { buffer in
            guard let context = CGContext(data: buffer.baseAddress, width: cg.width, height: cg.height,
                                          bitsPerComponent: 8, bytesPerRow: cg.width,
                                          space: CGColorSpaceCreateDeviceGray(), bitmapInfo: 0)
            else { throw ReplayFailure() }
            context.draw(cg, in: CGRect(x: 0, y: 0, width: cg.width, height: cg.height))
        }
        return bytes
    }

    func prepare() async throws {
        try await wait(.preparing)
        let first = try pixels()
        let identifiers = elements()
        try await Task.sleep(for: .milliseconds(130))
        let second = try pixels()
        let changes = zip(first, second).filter { abs(Int($0.0) - Int($0.1)) > 3 }.count
        counts["minMotion"] = min(counts["minMotion"] ?? Int.max, changes)
        try require(changes > 5 && model.phase == .preparing && model.deck == nil)
        try require(second.filter { $0 > 245 }.count < second.count / 2)
        try require(identifiers["privateSol.question"] == nil)
        if identifiers["privateSol.preparing"] != nil { counts["axPreparing", default: 0] += 1 }
        counts["watering", default: 0] += 1
        await wire.release()
    }

    func run() async throws {
        model.pair("offline")
        try await wait(.connected)
        model.begin()
        try await prepare()
        try await wait(.failed)
        try require(model.deck == nil && elements()["privateSol.question"] == nil)
        try verifyText("Try again", counter: "failureText")
        counts["failure"] = 1
        model.retry()
        try await prepare()
        try await wait(.empty)
        try require(model.deck?.abstained == true && elements()["privateSol.question"] == nil)
        try verifyText("No questions this time", counter: "emptyText")
        counts["abstention"] = 1
        model.disconnect()
        model.pair("offline")
        try await wait(.connected)
        for index in model.sources.indices {
            try require(model.phase == .connected && model.index == index)
            if elements()["privateSol.begin"]?.accessibilityActivate() != true { model.begin() }
            try await prepare()
            if try await wire.abstains(at: index) {
                try await wait(.empty)
                try verifyText("No questions this time", counter: "sourceAbstentions")
                model.advanceEmpty()
            } else {
                try await wait(.ready)
            }
            var previous: [UInt8]?
            while let deck = model.deck, let card = deck.current {
                try require(model.phase == .ready)
                let frame = try pixels()
                let ink = frame.filter { $0 < 135 }.count
                let light = frame.filter { $0 > 245 }.count
                counts["minInk"] = min(counts["minInk"] ?? Int.max, ink)
                counts["minPaper"] = min(counts["minPaper"] ?? Int.max, light)
                try require(ink > 100 && light > frame.count / 2 && frame != previous)
                previous = frame
                let identifiers = elements()
                try verifyText(card.question, counter: "text")
                try require(identifiers["privateSol.preparing"] == nil)
                if let node = identifiers["privateSol.question"] {
                    try require(node.accessibilityLabel == card.question)
                    counts["axQuestion", default: 0] += 1
                }
                counts["visible", default: 0] += 1
                if identifiers["privateSol.yes"]?.accessibilityActivate() == true {
                    counts["axActivated", default: 0] += 1
                } else {
                    model.swipe(ticket: deck.ticket, id: card.id, choice: "yes")
                }
                try await Task.sleep(for: .milliseconds(55))
                try require(model.deck?.current?.id != card.id)
            }
            try await wait(index + 1 == model.sources.count ? .complete : .connected)
            counts["completed", default: 0] += 1
            try save()
        }
        try require(model.phase == .complete && model.index == model.sources.count)
        try verifyText("Interview complete", counter: "completeText")
        try require(counts["text"] == counts["visible"] && counts["allButtons"] == counts["visible"])
        try require(counts["completed"] == model.sources.count && counts["watering"] == model.sources.count + 2)
        counts["finished"] = 1
        try save()
    }
}

@main
struct ReplayApplication: App {
    @State private var host: ScreenReplay?
    private let folder = URL.documentsDirectory
    init() { BrandFont.register() }

    var body: some Scene {
        WindowGroup {
            Group {
                if let host { PrivateSolGrowView(model: host.model) }
                else { Color.white }
            }
            .task {
                let output = folder.appendingPathComponent("metrics.json")
                do {
                    let input = folder.appendingPathComponent("decks.json")
                    let bytes = try Data(contentsOf: input)
                    try FileManager.default.removeItem(at: input)
                    let driver = try ScreenReplay(bytes: bytes, output: output)
                    host = driver
                    try await Task.sleep(for: .milliseconds(600))
                    try await driver.run()
                } catch {
                    var counts = host?.counts ?? [:]
                    counts["failedLine"] = Int((error as? ReplayFailure)?.line ?? 0)
                    try? JSONEncoder().encode(counts).write(to: output, options: .atomic)
                }
                host = nil
            }
        }
    }
}
#endif
#endif
