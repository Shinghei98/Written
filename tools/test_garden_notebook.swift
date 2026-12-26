// swiftc -D WRITTEN_INTERNAL_RECALL Written/Services/{TermPolicy,ReviewedTerms,ClaimReview,GardenIdentity,GardenNotebook}.swift tools/test_garden_notebook.swift -o /tmp/notebook-check && /tmp/notebook-check
import Foundation

enum PersonalityAnalysis {
    static func notebookKey(owner: String, importID: UUID) -> String { "\(owner).\(importID)" }
}

@main enum NotebookChecks {
    static func checkSyncedHometown() throws {
        func page(_ source: Any, city: String = "Córdoba", country: String = "AR",
                  previous: String = "Hometown: Tokyo", answer: String = "yes") throws -> ClaimReviewPage {
            let claim: [String: Any] = [
                "id": "K" + String(repeating: "0", count: 32), "kind": "other", "label": previous,
                "reason": "Profile", "confidence": "supported", "receipt": String(repeating: "a", count: 64),
                "evidence_count": 1, "answer": answer, "hidden": false, "added": false,
                "edited": false, "question": false
            ]
            return try ClaimReviewPage.decode([["payload": [
                "ready": true, "unavailable": false, "items": [claim],
                "originCity": city, "originCountry": country, "originSource": source
            ]]])
        }
        let manual = try page("user")
        precondition(GardenReading.resolve(manual).originStamp?.rawValue == "Córdoba")
        var reading = GardenReading(identity: .gunner, highlights: ["Research"],
                                    originStamp: GardenOriginStamp(rawValue: "Tokyo"),
                                    originVersion: GardenOriginStamp.version, musicStickerWord: "JAZZ",
                                    hobbyWord: "SKATE", nomadNote: "Preserve other slots")
        reading.refreshOrigin(from: manual, declared: "Dublin")
        precondition(reading.originStamp?.rawValue == "Córdoba" && reading.inferredOrigin == nil)
        let pending = reading.originArtwork
        precondition(pending?.country == "AR" && pending?.awaitingPrint == true)
        reading.refreshOrigin(from: try page("user", country: "ES"))
        precondition(reading.originArtwork?.country == "ES" && reading.originArtwork != pending)
        precondition(pending?.matches(city: "Córdoba", country: "ES") == false)
        let cleared = try page("cleared")
        precondition(cleared.originCity == nil && GardenReading.resolve(cleared).originStamp == nil)
        for blocked in [cleared, try page("user", country: "ZZ"), try page("unexpected"), try page(12)] {
            reading.refreshOrigin(from: blocked, declared: "Dublin")
            precondition(reading.originStamp == nil && reading.inferredOrigin == nil && reading.originArtwork == nil)
        }
        // Earlier confirmations and vetoes still govern inference and legacy imports.
        reading.refreshOrigin(from: try page("inferred"))
        precondition(reading.originStamp?.rawValue == "Tokyo" && reading.originArtwork == nil)
        reading.refreshOrigin(from: try page("inferred", previous: "Hometown: Córdoba", answer: "no"))
        precondition(reading.originStamp == nil && reading.inferredOrigin == nil)
        reading.refreshOrigin(from: try page("inferred", previous: "Gardening"))
        precondition(reading.originStamp == nil && reading.inferredOrigin?.rawValue == "Córdoba")
        reading.refreshOrigin(from: try page("empty", previous: "Gardening"))
        precondition(reading.originStamp == nil && reading.inferredOrigin == nil)
        reading.refreshOrigin(from: try page("user", city: "Tokyo", country: "JP"))
        precondition(reading.originStamp?.rawValue == "Tokyo" && reading.originArtwork?.awaitingPrint == false)
        reading.refreshOrigin(from: ClaimReviewPage(ready: false, unavailable: true, items: []))
        precondition(reading.originStamp == nil && reading.inferredOrigin == nil && reading.originArtwork == nil)
        precondition(reading.identity == .gunner && reading.highlights == ["Research"] && reading.hobbyWord == "SKATE"
                     && reading.musicStickerWord == "JAZZ" && reading.nomadNote == "Preserve other slots")
        print("Synced hometown passed for edits, country changes, removals, prior answers and offline fallback.")
    }

    @MainActor static func checkOriginArtwork() async throws {
        let assets = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
            .deletingLastPathComponent().appendingPathComponent("Written/Assets.xcassets")
        let editions = GardenOriginStamp.Edition.bundled
        precondition(!editions.isEmpty)
        for edition in editions {
            let city = edition.city, code = edition.country
            let bytes = try Data(contentsOf: assets.appendingPathComponent(edition.asset + ".imageset/stamp.png"))
            let payload = bytes.base64EncodedString()
            func review(_ art: Any, country: Any) throws -> ClaimReviewPage {
                try ClaimReviewPage.decode([["payload": ["ready": true, "unavailable": false, "items": [],
                                                         "originCity": city, "originCountry": country,
                                                         "originArt": art]]])
            }
            let ready = try review(payload, country: code)
            let pending = try review(NSNull(), country: code)
            var reading = GardenReading(identity: .nomad, highlights: [])
            reading.refreshOrigin(from: pending)
            precondition(reading.originArtwork?.country == code && reading.originArtwork?.image == nil)
            precondition(reading.originArtwork?.awaitingPrint == false)
            var missing = pending
            missing.originCity = "Unlisted City"
            var sample = GardenReading(identity: .nomad, highlights: [])
            sample.refreshOrigin(from: missing)
            guard let waiting = sample.originArtwork else { fatalError("No pending artwork") }
            precondition(waiting.awaitingPrint && waiting.matches(city: "UNLISTED CITY", country: code))
            precondition(!waiting.matches(city: city, country: code))
            precondition(!waiting.matches(city: "Unlisted City", country: "ZZ"))
            precondition(waiting.filled(with: "malformed") == nil)
            precondition(waiting.filled(with: payload)?.awaitingPrint == false)
            var calls = 0
            let receipt = try await waiting.follow(fetch: {
                calls += 1
                return ("Unlisted City", code, calls == 2 ? payload : nil)
            }, wait: { delay in precondition(delay == 10) })
            guard case let .printed(art) = receipt else { fatalError("Lost finished stamp") }
            precondition(calls == 2 && !art.awaitingPrint && art.image?.width == 384)
            precondition(reading.inferredOrigin?.asset(in: code) == edition.asset && reading.originVersion == nil)
            reading.refreshOrigin(from: ready)
            precondition(reading.originArtwork?.image?.width == 384 && reading.originArtwork?.image?.height == 576)
            let persisted = try JSONEncoder().encode(reading)
            let restored = try JSONDecoder().decode(GardenReading.self, from: persisted)
            precondition(restored.inferredOrigin == nil && restored.originArtwork == nil && restored.originVersion == nil)
            precondition(persisted.count < 256)
            reading.refreshOrigin(from: ready, declared: city)
            precondition(reading.originStamp?.rawValue == city && reading.originArtwork?.image != nil)
            let confirmed = try JSONDecoder().decode(GardenReading.self, from: JSONEncoder().encode(reading))
            precondition(confirmed.originStamp?.rawValue == city && confirmed.originArtwork == nil && confirmed.originVersion == nil)
            reading.refreshOrigin(from: ready, declared: "A Different City")
            precondition(reading.originStamp?.rawValue == "A Different City" && reading.originArtwork == nil)
            reading.refreshOrigin(from: ready)
            reading.refreshOrigin(from: ClaimReviewPage(ready: false, unavailable: true, items: []))
            precondition(reading.originArtwork == nil && reading.inferredOrigin == nil)
            for badCode: Any in ["ZZ", "a", "USX", "12", NSNull(), 3] {
                reading.refreshOrigin(from: try review(payload, country: badCode))
                precondition(reading.originArtwork == nil)
            }
            let onePixel = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII="
            for badImage: Any in ["not base64", "YWJj", bytes.dropLast().base64EncodedString(),
                                  onePixel, String(repeating: "A", count: 1_500_000), 42] {
                reading.refreshOrigin(from: try review(badImage, country: code))
                precondition(reading.inferredOrigin?.rawValue == city && reading.originArtwork?.image == nil)
            }
        }
        print("Origin art passed for \(editions.count) editions, malformed images, pending artwork, stale reviews and cache isolation.")
    }

    @MainActor static func checkStickerDispatch() async throws {
        let page = ClaimReviewPage(ready: true, unavailable: false, items: [],
                                   originCity: "St. Louis", originCountry: "US", originSource: .user)
        let pending = GardenOriginArtwork(stamp: GardenOriginStamp(rawValue: "St. Louis")!, page: page)!
        var reads = 0
        var delays = [Int]()
        // A cold queue can take longer than the original fixed polling window.
        // The same city name in another country must invalidate the old print.
        let result = try await pending.follow(fetch: {
            reads += 1
            if reads == 2 { throw URLError(.notConnectedToInternet) }
            return ("St. Louis", reads == 40 ? "CA" : "US", nil)
        }, wait: { delays.append($0) })
        guard case .replaced = result else { fatalError("Stale city") }
        precondition(reads == 40 && delays.reduce(0, +) > 30 * 60 && delays.max() == 60)
        let cleared = try await pending.follow(fetch: { nil }, wait: { _ in fatalError("Late refresh") })
        guard case .cleared = cleared else { fatalError("Ignored clear") }
        do {
            _ = try await pending.follow(fetch: { ("St. Louis", "US", "invalid") })
            fatalError("Invalid image")
        } catch is URLError {}
        let cancelled = Task {
            try await pending.follow(fetch: {
                withUnsafeCurrentTask { $0?.cancel() }
                return nil
            })
        }
        do { _ = try await cancelled.value; fatalError("Accepted cancelled result") }
        catch is CancellationError {}
    }

    @MainActor static func main() async throws {
        try await checkStickerDispatch()
        try checkSyncedHometown()
        try await checkOriginArtwork()
        let suite = "notebook-test-" + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        let owner = UUID().uuidString, id = UUID()
        func draw() -> GardenDraw { GardenDraw(owner: owner, importID: id, in: defaults) }
        let before = draw()
        let otherOwner = GardenDraw(owner: UUID().uuidString, importID: id, in: defaults)
        let otherImport = GardenDraw(owner: owner, importID: UUID(), in: defaults)
        let page = GardenReading(identity: .gunner, highlights: ["Studying"], originStamp: GardenOriginStamp(rawValue: "Texas"),
                                 musicStickerWord: "JAZZ", hobbyWord: "HIKE", hobbyVersion: 1)
        let legacy = try JSONEncoder().encode(DrawnNotebook.page(page))
        defaults.set(legacy, forKey: before.notebookKey)
        defaults.set(legacy, forKey: otherOwner.notebookKey)
        defaults.set(legacy, forKey: otherImport.notebookKey)
        defaults.set(Data([1]), forKey: before.paperLayoutKey)
        defaults.set(Data([2]), forKey: before.lidLayoutKey)
        guard case .page(let restored) = before.restore(in: defaults) else { fatalError() }
        precondition(restored == page)
        let ready = ClaimReviewPage(ready: true, unavailable: false, items: [])
        let matched = try ClaimReviewPage.decode([["payload": ["ready": true, "unavailable": false,
                                                             "items": [], "originCity": "Córdoba"]]])
        var guessed = GardenReading(identity: .nomad, highlights: [])
        guessed.refreshOrigin(from: matched)
        precondition(guessed.inferredOrigin?.rawValue == "Córdoba" && guessed.originStamp == nil)
        let encoded = try JSONEncoder().encode(guessed)
        let reopened = try JSONDecoder().decode(GardenReading.self, from: encoded)
        precondition(reopened.originVersion == nil && reopened.originStamp == nil && reopened.inferredOrigin == nil)
        guessed.refreshOrigin(from: ready)
        precondition(guessed.inferredOrigin == nil && guessed.originVersion == GardenOriginStamp.version)
        guessed.refreshOrigin(from: matched, declared: "Melbourne")
        precondition(guessed.inferredOrigin == nil && guessed.originStamp?.rawValue == "Melbourne")
        guessed.refreshOrigin(from: ClaimReviewPage(ready: false, unavailable: true, items: [], originCity: "Córdoba"))
        precondition(guessed.inferredOrigin == nil)
        var migrated = restored
        precondition(migrated.musicVersion == nil)
        for unavailable in [false, true] {
            let pending = ClaimReviewPage(ready: false, unavailable: unavailable, items: [])
            migrated.refreshMusic(from: pending, version: 1) { fatalError("No inventory before review") }
        }
        migrated.refreshMusic(from: ready, version: 1) { (nil, true) }
        precondition(migrated == page)
        migrated.refreshMusic(from: ready, version: 1) { ("KPOP", false) }
        var expected = page
        expected.musicStickerWord = "KPOP"
        expected.musicVersion = 1
        precondition(migrated == expected)
        migrated.refreshMusic(from: ready, version: 1) { fatalError("Current notebook rescanned music") }
        before.remember(.page(migrated), in: defaults)
        before.refreshAfterAnalysis(revision: "one", in: defaults)
        var stale = migrated
        stale.hobbyWord = nil
        stale.hobbyVersion = nil
        stale.musicVersion = nil
        let first = draw()
        guard case .page(let upgrading) = first.restore(in: defaults) else { fatalError() }
        precondition(upgrading == stale)
        first.remember(.page(migrated), in: defaults)
        first.refreshAfterAnalysis(revision: "one", in: defaults)
        guard case .page(let same) = draw().restore(in: defaults) else { fatalError() }
        precondition(same == migrated)

        first.refreshAfterAnalysis(revision: "two", in: defaults)
        first.remember(.page(migrated), in: defaults)
        let next = draw()
        guard case .page(var updated) = next.restore(in: defaults) else { fatalError() }
        precondition(updated == stale)
        updated.refreshMusic(from: ready, version: 1) { (nil, true) }
        precondition(updated == stale)
        updated.refreshMusic(from: ready, version: 1) { ("JAZZ", true) }
        precondition(updated.musicStickerWord == "JAZZ" && updated.musicVersion == 1)
        updated.refreshMusic(from: ready, version: 2) { (nil, false) }
        precondition(updated.musicStickerWord == nil && updated.musicVersion == 2)
        precondition(DrawnNotebook.decode(defaults.data(forKey: next.notebookKey))?.identity == .gunner)
        precondition(defaults.data(forKey: otherOwner.notebookKey) == legacy)
        precondition(defaults.data(forKey: otherImport.notebookKey) == legacy)
        precondition(defaults.data(forKey: next.paperLayoutKey) == Data([1]))
        precondition(defaults.data(forKey: next.lidLayoutKey) == Data([2]))
        next.refreshAfterFeedback(in: defaults)
        guard case .toon(.gunner) = next.restore(in: defaults) else { fatalError() }
        next.refreshAfterAnalysis(revision: "three", in: defaults)
        guard case .toon(.gunner) = draw().restore(in: defaults) else { fatalError() }

        defaults.removeObject(forKey: next.notebookKey)
        draw().refreshAfterAnalysis(revision: "fresh", in: defaults)
        precondition(draw().restore(in: defaults) == nil)
        draw().remember(.page(page), in: defaults)
        guard case .page(let fresh) = draw().restore(in: defaults) else { fatalError() }
        precondition(fresh == page)
        print("Notebook revision, music migration, offline retry, isolation, layout and feedback checks passed.")
    }
}
