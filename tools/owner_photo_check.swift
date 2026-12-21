// Offline Vision for authorized local images. --private-review produces
// diagnostics. --packet-text and --packet-stream read verified images only.
import Foundation
import Vision
import os

struct Manifest: Decodable {
    struct Entry: Decodable, Sendable {
        let file: String
        let kind: String

        var valid: Bool {
            ["captured", "saved", "screenshot"].contains(kind)
                && file.utf8.count == 36
                && file.range(of: #"^[a-fA-F0-9]{32}\.jpg$"#, options: .regularExpression) != nil
        }
    }
    let photos: [Entry]
}

struct Counts: Encodable {
    var listed = 0
    var scanned = 0
    var classified = 0
    var legibleText = 0
    var failed = 0
}

struct Observation: Encodable, Sendable {
    let file: String
    let labels: [String]
    let text: [String]
}

// Both paths run the same request on the full packet JPEG. A failed request is
// absent, distinct from a successful scan that detected no text.
func readImage(_ item: Manifest.Entry, in root: URL, packet: Bool) -> Observation? {
    let path = root.appendingPathComponent(item.file)
    guard let props = try? path.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey]),
          props.isRegularFile == true, props.isSymbolicLink != true else { return nil }
    return autoreleasepool {
        let labels = VNClassifyImageRequest()
        let ocr = VNRecognizeTextRequest()
        ocr.recognitionLevel = .accurate
        ocr.automaticallyDetectsLanguage = true
        ocr.usesLanguageCorrection = false
        let handler = VNImageRequestHandler(url: path, options: [:])
        let requests: [VNRequest] = packet ? [ocr] : [labels, ocr]
        do {
            try handler.perform(requests)
        } catch {
            return nil
        }
        let subjects = (labels.results ?? []).filter { $0.confidence >= 0.5 }
        let lines = (ocr.results ?? []).compactMap { $0.topCandidates(1).first }
            .filter { packet || ($0.confidence >= 0.5 && $0.string.count >= 3) }.map { $0.string }
        return Observation(file: item.file, labels: subjects.prefix(12).map { $0.identifier }, text: lines)
    }
}

// One manifest and one reply per line. Use an operation-local result buffer
// per packet so late responses cannot be attributed to a subsequent batch.
func streamPackets(in root: URL) throws {
    let queue = OperationQueue()
    queue.maxConcurrentOperationCount = 4
    let encoder = JSONEncoder()
    while let line = readLine() {
        let entries = try JSONDecoder().decode(Manifest.self, from: Data(line.utf8)).photos
        guard (1...25).contains(entries.count), entries.allSatisfy({ $0.valid }),
              Set(entries.map { $0.file }).count == entries.count else {
            throw CocoaError(.fileReadInvalidFileName)
        }
        let results = OSAllocatedUnfairLock(initialState: [Observation]())
        for item in entries {
            queue.addOperation {
                if let reading = readImage(item, in: root, packet: true) {
                    results.withLock { $0.append(reading) }
                }
            }
        }
        queue.waitUntilAllOperationsAreFinished()
        var reply = try encoder.encode(results.withLock { $0 })
        reply.append(0x0a)
        try FileHandle.standardOutput.write(contentsOf: reply)
    }
}

func run() throws {
    let review = CommandLine.arguments.count == 5 && CommandLine.arguments[3] == "--private-review"
    let packet = CommandLine.arguments.count == 5 && CommandLine.arguments[3] == "--packet-text"
    guard CommandLine.arguments.count == 3 || review || packet else { throw CocoaError(.fileReadInvalidFileName) }
    let root = URL(fileURLWithPath: CommandLine.arguments[2], isDirectory: true).resolvingSymlinksInPath()
    if CommandLine.arguments.count == 3 && CommandLine.arguments[1] == "--packet-stream" {
        try streamPackets(in: root)
        return
    }
    var observations = [Observation]()
    let manifest = URL(fileURLWithPath: CommandLine.arguments[1])
    let entries = try JSONDecoder().decode(Manifest.self, from: Data(contentsOf: manifest)).photos
    var results = [String: Counts]()
    var seen = Set<String>()
    for item in entries {
        guard item.valid, seen.insert(item.file).inserted else { continue }
        results[item.kind, default: Counts()].listed += 1
        guard let reading = readImage(item, in: root, packet: packet) else {
            results[item.kind]!.failed += 1
            continue
        }
        results[item.kind]!.scanned += 1
        if !reading.labels.isEmpty { results[item.kind]!.classified += 1 }
        if !reading.text.isEmpty { results[item.kind]!.legibleText += 1 }
        if review || packet { observations.append(reading) }
    }
    let encoder = JSONEncoder()
    if review || packet {
        umask(0o077)
        try encoder.encode(observations).write(to: URL(fileURLWithPath: CommandLine.arguments[4]),
                                               options: .withoutOverwriting)
    }
    encoder.outputFormatting = [.sortedKeys, .prettyPrinted]
    FileHandle.standardOutput.write(try encoder.encode(results))
}

do { try run() } catch {
    FileHandle.standardError.write(Data("Expected a private tester manifest and matching local JPEG directory.\n".utf8))
    exit(1)
}
