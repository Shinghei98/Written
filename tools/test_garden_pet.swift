// swiftc -D WRITTEN_INTERNAL_RECALL Written/Services/{TermPolicy,ReviewedTerms,ClaimReview,GardenIdentity,GardenPetSticker}.swift tools/test_garden_pet.swift -o /tmp/garden-pet && /tmp/garden-pet
import Foundation
import ImageIO
import UniformTypeIdentifiers

@main enum PetChecks {
    static func png(side: Int) -> Data {
        let context = CGContext(data: nil, width: side, height: side, bitsPerComponent: 8, bytesPerRow: 0,
                                space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        context.setFillColor(red: 0.45, green: 0.23, blue: 0.12, alpha: 1)
        context.fillEllipse(in: CGRect(x: 40, y: 40, width: side - 80, height: side - 80))
        let data = NSMutableData()
        let target = CGImageDestinationCreateWithData(data, UTType.png.identifier as CFString, 1, nil)!
        CGImageDestinationAddImage(target, context.makeImage()!, nil)
        precondition(CGImageDestinationFinalize(target))
        return data as Data
    }

    @MainActor static func main() async throws {
        typealias Pet = GardenPetSticker
        let scope = String(repeating: "b", count: 64)
        let image = png(side: 512)
        func rows(_ state: String, basis: Any = NSNull(), art: Any = NSNull()) -> [[String: Any]] {
            [["payload": ["state": state, "basis": basis, "png": art, "scope": scope] as [String: Any]]]
        }
        let none = try Pet.decode([])
        precondition(none == nil)
        for state in ["available", "pending", "unavailable", "failed"] {
            let result = try Pet.decode(rows(state))
            precondition(result?.state.rawValue == state && result?.png == nil)
        }
        let cancelled = try Pet.decode(rows("removed"), action: .remove, scope: scope)
        precondition(cancelled == nil)
        let replay = try Pet.decode(rows("pending"), action: .request, scope: scope)
        precondition(replay?.scope == scope)
        for basis in ["portrait", "description"] {
            let result = try Pet.decode(rows("ready", basis: basis, art: image.base64EncodedString()))
            precondition(result?.basis?.rawValue == basis && result?.png == image)
            let page = GardenReading(identity: .nomad, highlights: [], musicStickerWord: "JAZZ",
                                     hobbyWord: "HIKING", petWatercolor: result?.png)
            let persisted = try JSONEncoder().encode(page)
            let decoded = try JSONDecoder().decode(GardenReading.self, from: persisted)
            precondition(decoded.petWatercolor == nil && decoded.musicStickerWord == "JAZZ" && decoded.hobbyWord == "HIKING")
        }
        for bad in [rows("ready"), rows("pending", art: image.base64EncodedString()),
                    rows("ready", basis: "unknown", art: image.base64EncodedString()),
                    rows("ready", basis: "portrait", art: png(side: 256).base64EncodedString()),
                    rows("ready", basis: "portrait", art: image.dropLast().base64EncodedString()),
                    rows("ready", basis: "portrait", art: String(repeating: "X", count: 1_500_000))] {
            do { _ = try Pet.decode(bad); fatalError("Accepted invalid image") } catch is URLError {}
        }
        do {
            _ = try Pet.decode(rows("pending"), action: .request, scope: "other")
            fatalError("Accepted a replacement profile")
        } catch is URLError {}
        let pending = try Pet.decode(rows("pending"))!
        let ready = try Pet.decode(rows("ready", basis: "portrait", art: image.base64EncodedString()))!
        try await checkPolling(pending: pending, ready: ready)
        // Optional synthetic receipts, in order, from separate owners in the DB smoke test.
        var previous: Pet?
        for (path, basis) in zip(CommandLine.arguments.dropFirst(), [Pet.Basis.portrait, .description]) {
            let data = try Data(contentsOf: URL(fileURLWithPath: path))
            let result = try Pet.decode(JSONSerialization.jsonObject(with: data) as! [[String: Any]])
            precondition(result?.basis == basis && result?.png != nil)
            precondition(previous?.scope != result?.scope && previous?.png != result?.png)
            previous = result
            print("Decoded complete \(basis.rawValue) worker output from pet_sticker.")
        }
        print("Pet sticker checks passed for opt-in, polling, cancellation, removal, PNG validation, both render modes and cache exclusion.")
    }

    @MainActor static func checkPolling(pending: GardenPetSticker, ready: GardenPetSticker) async throws {
        typealias Pet = GardenPetSticker
        // A short outage on first open must not permanently hide this sticker.
        var calls = 0
        var delays = [Int]()
        var displayed: Pet?
        try await Pet.follow(action: .status, scope: nil, fetch: { action, scope in
            precondition(action == .status && scope == nil)
            calls += 1
            if calls <= 2 { throw URLError(.timedOut) }
            return ready
        }, receive: { displayed = $0 }, wait: { delays.append($0) })
        precondition(displayed == ready && calls == 3 && delays == [2, 5])

        // A long queue and a network interruption still result in one opt-in.
        calls = 0
        delays = []
        displayed = nil
        try await Pet.follow(action: .request, scope: pending.scope, fetch: { action, scope in
            calls += 1
            precondition(calls == 1 ? action == .request && scope == pending.scope : action == .status && scope == nil)
            if calls == 3 { throw URLError(.networkConnectionLost) }
            return calls == 60 ? ready : pending
        }, receive: { displayed = $0 }, wait: { delays.append($0) })
        precondition(displayed == ready && calls == 60 && delays.reduce(0, +) > 35 * 60)
        precondition(delays.prefix(3) == [10, 10, 2] && delays.max() == 60)

        // A lost response can follow a successful write. Reconcile only by
        // reading status, without resubmitting the user's request or removal.
        for action in [Pet.Action.request, .remove] {
            var sequence: [Pet.Action] = []
            displayed = ready
            try await Pet.follow(action: action, scope: pending.scope, fetch: { operation, scope in
                sequence.append(operation)
                if operation == action {
                    precondition(scope == pending.scope)
                    throw URLError(.networkConnectionLost)
                }
                precondition(operation == .status && scope == nil)
                if action == .remove { return nil }
                return sequence.count == 2 ? pending : ready
            }, receive: { displayed = $0 }, wait: { _ in })
            precondition(sequence == (action == .remove ? [.remove, .status] : [.request, .status, .status]))
            precondition(displayed == (action == .remove ? nil : ready))
        }

        // Do not display a replacement profile or a still-visible sticker when
        // reconciling a response to a prior request or unconfirmed withdrawal.
        for action in [Pet.Action.request, .remove] {
            do {
                try await Pet.follow(action: action, scope: "replaced", fetch: { operation, _ in
                    if operation != .status { throw URLError(.timedOut) }
                    return ready
                }, receive: { _ in fatalError("Accepted a stale response") }, wait: { _ in })
                fatalError("Unconfirmed change")
            } catch is URLError {}
        }

        // Read failures back off and eventually return control to the manual button.
        for action in [Pet.Action.status, .request, .remove] {
            calls = 0
            do {
                try await Pet.follow(action: action, scope: action == .status ? nil : pending.scope, fetch: { operation, _ in
                    calls += 1
                    precondition(operation == (calls == 1 ? action : .status))
                    throw URLError(.timedOut)
                }, receive: { _ in fatalError("Published a missing result") }, wait: { _ in })
                fatalError("Swallowed a transport failure")
            } catch is URLError {
                precondition(calls == (action == .status ? 3 : 4))
            }
        }

        // A removal from a second device clears the page. Cancellation during an
        // in-flight read must drop its reply even if the transport completes.
        calls = 0
        try await Pet.follow(action: .status, scope: nil, fetch: { _, _ in
            calls += 1
            return calls == 1 ? pending : nil
        }, receive: { displayed = $0 }, wait: { _ in })
        precondition(calls == 2 && displayed == nil)
        let cancelled = Task {
            try await Pet.follow(action: .status, scope: nil, fetch: { _, _ in
                withUnsafeCurrentTask { $0?.cancel() }
                return ready
            }, receive: { _ in fatalError("Published a stale result") }, wait: { _ in })
        }
        do { try await cancelled.value; fatalError("Ignored cancellation") } catch is CancellationError {}
    }
}
