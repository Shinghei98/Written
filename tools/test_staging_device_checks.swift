// Run with tools/test_staging_device_checks.sh. No phone or notification permission needed.
import Foundation
import UserNotifications

@main enum StagingDeviceTests {
    private struct ReplayRandom: RandomNumberGenerator {
        var seed: UInt64 = 117
        mutating func next() -> UInt64 {
            seed = seed &* 6364136223846793005 &+ 1442695040888963407
            return seed
        }
    }

    private static func testPhotoPass(_ data: Data, defaults: UserDefaults) throws {
        let samples = try StagingGrowSamples.load(data)
        var random = ReplayRandom()
        func population(durationMs: Int) -> [StagingGrowSamples.Photo] {
            (0..<80).map { i in
                StagingGrowSamples.Photo(evidence: "Sample \(i)", claim: "Sample \(i)", durationMs: durationMs,
                    card: .init(id: "sample_\(i)", text: "Statement \(i)", pet: nil, requires: nil, blockedBy: nil))
            }
        }
        precondition(CampusPhotoPass.readWindow == .seconds(30))
        let inputs = population(durationMs: 20)
        let fast = StagingPhotoPass(inputs, using: &random)
        let ids = fast.selected.map(\.card.id)
        precondition(Set(ids) == Set(inputs.map(\.card.id)) && ids != inputs.map(\.card.id))
        precondition(fast.completed.map(\.card.id) == ids && fast.elapsed == .milliseconds(400))

        // Four slots finish fourteen rounds before the deadline. The next
        // round lands exactly at the cutoff, leaving the rest unstarted.
        let timed = StagingPhotoPass(population(durationMs: 2_000), using: &random)
        precondition(timed.elapsed == .seconds(30) && timed.selected.count == inputs.count)
        precondition(timed.completed.map(\.card.id) == timed.selected.prefix(56).map(\.card.id))
        let readyIDs = Set(timed.completed.map(\.card.id))
        precondition(!readyIDs.isSubset(of: inputs.prefix(56).map(\.card.id)))
        precondition(!readyIDs.isSubset(of: inputs.suffix(56).map(\.card.id)))
        let empty = StagingPhotoPass([], using: &random)
        precondition(empty.completed.isEmpty && empty.elapsed == .zero)

        var fixture = try JSONSerialization.jsonObject(with: data) as! [String: Any]
        let photos = fixture.removeValue(forKey: "photos") as! [[String: Any]]
        let legacy = try StagingGrowSamples.load(JSONSerialization.data(withJSONObject: fixture))
        precondition(legacy.photoInputs.isEmpty && legacy.hasSavedPhotos)
        var single = StagingGrowRun(legacy, defaults: defaults)
        single.select("photos")
        single.connect()
        single.finishSave()
        precondition(single.step == .garden && single.pending.isEmpty && single.facts.contains(samples.photo.claim))

        // Legacy Data 1 has a single saved photo description. The live
        // path must never present that old description as a scan result.
        fixture["personal"] = true
        let personal = try StagingGrowSamples.load(JSONSerialization.data(withJSONObject: fixture))
        fixture.removeValue(forKey: "personal")
        var camera = StagingGrowRun(personal, defaults: defaults)
        camera.select("photos")
        camera.beginScan()
        guard case .scanning(let old) = camera.step else { fatalError("scan start") }
        camera.cancelScan(old)
        camera.beginScan()
        guard case .scanning(let current) = camera.step else { fatalError("scan restart") }
        func sample(_ images: [[String]]) -> StagingPhotoScan {
            var counts = [String: Int]()
            for labels in images { StagingPhotoAnchors.observe(labels, into: &counts) }
            return StagingPhotoScan(eligible: 2700, completed: images.count, elapsed: .seconds(30), support: counts)
        }
        func twice(_ images: [[String]]) -> [[String]] { images + images }
        func first(_ images: [[String]]) -> String? {
            StagingPhotoPass(scan: sample(images)).anchors?.choose(after: [:])?.id
        }
        let noise = Array(repeating: ["processing", "structure", "unknown_third_label", "bridge"], count: 125)
        precondition(first(noise) == nil)
        precondition(first(Array(repeating: ["guitar"], count: 100)) == nil)
        precondition(first([["guitar"], ["piano"]]) == nil)
        precondition(first(twice([["skiing", "ski_boot", "ski_equipment"]])) == nil)
        precondition(sample([["skiing", "ski_boot"]]).support["skiing"] == 1)
        precondition(first(twice([["kitchen"], ["soup"], ["spaghetti"]])) == nil)
        precondition(first(twice([["soup", "kitchen"], ["spaghetti", "pot_cooking"]])) == "scan_cook")
        precondition(first(twice([["guitar"], ["piano"]])) == "scan_music")
        precondition(first(twice([["dog"], ["park"], ["ball"]])) == nil)
        precondition(first(twice([["dog", "park"], ["dog", "leash"]])) == "scan_dogs")
        let frequent = Array(repeating: ["chess"], count: 40) + Array(repeating: ["poker"], count: 32)
        let cooking = twice([["bread", "kitchen"], ["cookie", "stove"], ["pasta", "cookware"]])
        let result = sample(noise + frequent + cooking + twice([["tennis"], ["basketball"]]))
        camera.finishScan(result, token: old)
        precondition(camera.scan == nil && camera.saved.isEmpty)
        camera.finishScan(sample(noise), token: current)
        precondition(camera.step == .offer("photos") && camera.photoPass?.completed.isEmpty == true)
        camera.retryScan()
        guard case .scanning(let retry) = camera.step else { fatalError("no labels retry") }
        camera.finishScan(result, token: retry)
        precondition(camera.scan == result && camera.saved == ["photos"] && camera.pending == ["photos"])
        precondition(!camera.facts.contains(personal.photo.claim))
        precondition(camera.photoPass?.completed.count == 4)
        precondition(camera.photoPass?.firstObservation == "Pasta, Bread, Desserts")
        camera.allowSource()
        camera.showClaim()
        camera.startSourceCards()
        // Three low-frequency tentative findings beat two much more common
        // ones. An answer changes the next question's remaining value.
        let cook = camera.question!
        precondition(cook.id == "scan_cook" && camera.cardsTitle == "Pasta, Bread +1")
        precondition(camera.next(.yes)?.id == "scan_bake" && camera.next(.favourite) == camera.next(.yes))
        precondition(camera.next(.no)?.id == "scan_games" && camera.next(.neutral)?.id == "scan_bake")
        var skipped = camera
        skipped.answer(cook, .neutral)
        precondition(skipped.photoEffects.isEmpty && skipped.question == camera.next(.neutral))
        var positive = camera
        positive.answer(cook, .favourite)
        precondition(positive.question == camera.next(.yes) && positive.photoEffects.count == 3)
        precondition(positive.photoEffects.allSatisfy { $0.hasPrefix("More likely") })
        precondition(positive.confirmed.map(\.id) == ["scan_cook"] && !positive.facts.contains("I bake bread."))
        let preview = camera.next(.no)
        camera.answer(cook, .no)
        precondition(camera.question == preview && camera.photoEffects.count == 3)
        precondition(camera.photoEffects.allSatisfy { $0.hasPrefix("Less likely") })
        camera.answer(camera.question!, .yes)
        precondition(camera.question?.id == "scan_sports" && camera.next(.yes) == nil)
        camera.answer(camera.question!, .neutral)
        precondition(camera.confirmed.count == 1 && camera.markedFalse.count == 1 && camera.pending.isEmpty)
        // Playing tabletop games does not verify chess. An exact negative
        // must remove only that inference from the pool, including on undo.
        precondition(camera.photoEffects.contains("More likely · I play chess."))
        camera.select("amazon")
        camera.connect()
        camera.finishSave()
        camera.allowSource()
        camera.showClaim()
        camera.startSourceCards()
        precondition(camera.question?.text == "I play chess.")
        camera.answer(camera.question!, .no)
        precondition(!camera.photoEffects.contains("More likely · I play chess."))
        precondition(camera.photoEffects.contains("More likely · I play cards."))
        camera.undo("scan_cook")
        precondition(camera.photoEffects == ["More likely · I play cards."])
        camera.openPersonality()
        camera.saveReply()
        camera.approve()
        for _ in 1...4 { camera.progress() }
        precondition(camera.fullReview && camera.confirmed.map(\.id) == ["scan_games"])
        precondition(camera.markedFalse.map(\.text) == ["I play chess."])
        camera.restart()
        precondition(camera.scan == nil && camera.photoEffects.isEmpty && camera.confirmed.isEmpty)
        camera.select("photos")
        camera.beginScan()
        guard case .scanning(let afterAnswer) = camera.step else { fatalError("missing scan") }
        camera.finishScan(result, token: afterAnswer)
        precondition(!camera.photoPass!.completed.contains { $0.card.id == "scan_games" })
        camera.restart(clearCorrections: true)
        print("PASS contextual photo selection, noise, aliases, same-image evidence, adaptive ranking, corrections, late scan and retry")

        func start(_ ms: Int, slower: Int? = nil) throws -> StagingGrowRun {
            fixture["photos"] = photos.enumerated().map { index, item in
                item.merging(["durationMs": index < 2 ? ms : (slower ?? ms)]) { _, new in new }
            }
            let sample = try StagingGrowSamples.load(JSONSerialization.data(withJSONObject: fixture))
            var flow = StagingGrowRun(sample, defaults: defaults)
            flow.select("photos")
            flow.connect()
            flow.finishSave()
            precondition(flow.step == .offer("photos"))
            flow.allowSource()
            flow.showClaim()
            flow.startSourceCards()
            return flow
        }
        var partial = try start(29_999, slower: 30_001)
        let pass = partial.photoPass!
        precondition(pass.completed.count == 2 && pass.elapsed == CampusPhotoPass.readWindow)
        precondition(pass.completed.allSatisfy { $0.durationMs == 29_999 })
        for photo in pass.completed {
            let card = partial.question!
            precondition(card.id == photo.card.id)
            partial.answer(card, .neutral)
        }
        precondition(partial.step == .garden && partial.question == nil)
        partial.showClaim()
        partial.startSourceCards()
        precondition(partial.question == nil && partial.pending.isEmpty)
        partial.openPersonality()
        partial.saveReply()
        partial.approve()
        for _ in 1...4 { partial.progress() }
        precondition(Set(pass.selected.map(\.claim)).isSubset(of: partial.facts))
        let slow = try start(30_001)
        precondition(slow.step == .garden && slow.pending.isEmpty && slow.question == nil)
        precondition(slow.photoPass?.elapsed == CampusPhotoPass.readWindow && slow.saved == ["photos"])

        var fastFlow = try start(200)
        let rejected = fastFlow.question!
        fastFlow.answer(rejected, .no)
        fastFlow.skip()
        fastFlow.restart()
        precondition(fastFlow.corrections == [rejected.id])
        var replay = try start(200)
        while let card = replay.question {
            precondition(card.id != rejected.id)
            replay.answer(card, .neutral)
        }
        replay.undo(rejected.id)
        precondition(replay.corrections.isEmpty)
        print("PASS shuffled photo replay, early finish, 30-second cutoff, no late cards, full selection and False")
    }

    private static func testTimedPhotoReads() async throws {
        let all = Array(0..<256)
        let fast = try await CampusPhotoPass.collect(all, until: .now + .seconds(3)) { index in index }
        precondition(fast.count == all.count && Set(fast) == Set(all))
        let expired = try await CampusPhotoPass.collect(all, until: .now) { _ -> Int? in
            fatalError("Photo read after cutoff")
        }
        precondition(expired.isEmpty)
        let start = ContinuousClock.now
        let partial = try await CampusPhotoPass.collect(all, until: start + .milliseconds(500)) { index -> Int? in
            if index == 0 {
                await withCheckedContinuation { continuation in
                    DispatchQueue.global().asyncAfter(deadline: .now() + 3) { continuation.resume() }
                }
            }
            return index == 1 ? nil : index
        }
        precondition(start.duration(to: .now) < .seconds(2))
        precondition(partial.sorted() == Array(all.dropFirst(2)))
        let cancelled = Task {
            try await CampusPhotoPass.collect(all, until: .now + .seconds(3)) { index -> Int? in
                try? await Task.sleep(for: .seconds(2))
                return index
            }
        }
        cancelled.cancel()
        do {
            _ = try await cancelled.value
            fatalError("Cancelled scan handed off a result")
        } catch is CancellationError {}
        print("PASS actual staging read queue, 256 images, no count ceiling, cutoff, failure and cancellation")
    }

    @MainActor static func main() async throws {
        try await testTimedPhotoReads()
        // iOS can finish its authorization sheet before or after the application
        // resumes. Neither a cancelled test nor the permission sheet may send.
        for active in [true, false] {
            var check = StagingGrowCheck.requesting
            check.permission(granted: false, active: active)
            check.becameActive()
            precondition(!check.takeBackgroundEvent())
            check = .requesting
            check.permission(granted: true, active: active)
            if !active { precondition(!check.takeBackgroundEvent()) }
            check.becameActive()
            precondition(check == .armed && check.takeBackgroundEvent())
            precondition(!check.takeBackgroundEvent())
            check.becameActive()
            precondition(!check.takeBackgroundEvent())
            check = .idle
            check.permission(granted: true, active: active)
            check.becameActive()
            precondition(!check.takeBackgroundEvent())
        }
        for away in [true, false] {
            var sample = StagingGrowCheck.armed
            precondition(sample.takeBackgroundEvent(simulateWork: true))
            precondition(!sample.takeBackgroundEvent(simulateWork: true))
            precondition(sample.finishSample(stillAway: away) == away)
            precondition(!sample.finishSample(stillAway: true))
        }
        var returned = StagingGrowCheck.armed
        precondition(returned.takeBackgroundEvent(simulateWork: true))
        returned.becameActive()
        precondition(returned == .idle && !returned.finishSample(stillAway: true))
        let suite = "staging-sample-" + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        var cancelled: [String] = []
        let alerts = GrowNotifications(defaults: defaults, removePending: { cancelled += $0 })
        alerts.enable(for: suite)
        let event = StagingGrowCheck.musicSample()!
        precondition(event == .connected(.media))
        precondition(alerts.request(event, owner: suite, visibility: .active) == nil)
        precondition(alerts.enteredBackground(owner: suite, now: 1).isEmpty)
        let home = alerts.request(event, owner: suite, visibility: .background, now: 1)!
        let trigger = home.trigger as! UNTimeIntervalNotificationTrigger
        precondition(trigger.timeInterval == 1 && !trigger.repeats)
        precondition(alerts.request(event, owner: suite, visibility: .background, now: 1.1) == nil)
        alerts.returned()
        precondition(cancelled == [home.identifier])
        precondition(alerts.enteredBackground(owner: suite, now: 5).isEmpty)
        let request = alerts.request(event, owner: suite, visibility: .background, now: 7)!
        precondition(request.trigger == nil && request.content.title == "Media connected")
        precondition(alerts.request(event, owner: suite, visibility: .background, now: 8) == nil)
        print("PASS staging permission ordering, swipe Home, cancellation, immediate background alert and foreground silence")
        let model = try await StagingStickerCheck.run { phrases in
            precondition(phrases == ["making henna designs"])
            return "1 HENNA DESIGN"
        }
        precondition(model.music == "JAZZ" && model.fallback == "HENNA DESIGN" && model.hobby == model.fallback)
        let abstain = try await StagingStickerCheck.run { _ in "NONE" }
        precondition(abstain.hobby == nil && abstain.fallback == "HENNA DESIGN")
        let offline = try await StagingStickerCheck.run { _ in nil }
        precondition(offline.hobby == offline.fallback && offline.hobby == "HENNA DESIGN")
        print("PASS staging sample genre and hobby labels, offline fallback and model abstention")

        var sample = StagingAnchorSample(defaults: defaults)
        let chess = sample.deck.rows.first!
        precondition(sample.deck.next(ifAnswer: .yes)?.id == "club")
        precondition(sample.deck.next(ifAnswer: .no) == nil)
        sample.answer(chess, .no)
        precondition(sample.corrections == [.chess] && sample.stage == .personality)
        precondition(sample.deck.rows.first?.id == "games")
        sample.answer(sample.deck.rows.first!, .neutral)
        precondition(sample.stage == .summary && sample.confirmed.isEmpty)
        sample.replay()
        precondition(sample.corrections == [.chess] && sample.deck.rows.isEmpty)
        sample.undo(.chess)
        precondition(sample.deck.rows.first == chess)
        sample.answer(chess, .favourite)
        sample.answer(sample.deck.rows.first!, .no)
        precondition(sample.deck.rows.first?.id == "teach")
        sample.answer(sample.deck.rows.first!, .yes)
        precondition(sample.confirmed == [.chess, .teach])
        sample = StagingAnchorSample(defaults: defaults)
        precondition(sample.corrections == [.club] && sample.confirmed.isEmpty)
        precondition(sample.deck.next(ifAnswer: .yes) == nil)
        sample.advance()
        precondition(sample.deck.rows.first?.id == "games")
        sample.advance()
        precondition(sample.stage == .summary)

        // Reopen with corrections in both stages. Undoing one must not
        // restore an unrelated statement or strand the user on an empty deck.
        sample.undo(.club)
        sample.replay()
        sample.answer(chess, .no)
        sample.answer(sample.deck.rows.first!, .no)
        sample = StagingAnchorSample(defaults: defaults)
        precondition(sample.corrections == [.chess, .games] && sample.deck.rows.isEmpty)
        sample.advance()
        precondition(sample.stage == .personality && sample.deck.rows.isEmpty)
        sample.undo(.games)
        precondition(sample.deck.rows.first?.id == "games" && sample.corrections == [.chess])
        sample.replay()
        precondition(sample.deck.rows.isEmpty)
        sample.undo(.chess)
        precondition(sample.deck.rows.first == chess && sample.corrections.isEmpty)
        print("PASS frozen staging review, branching, skip, persistent False and undo")

        let paths = ["WrittenStaging/GrowSamples.json"] + Array(CommandLine.arguments.dropFirst())
        for path in paths {
            let samples = try StagingGrowSamples.load(Data(contentsOf: URL(fileURLWithPath: path)))
            precondition(samples.isPersonal == (path != paths.first))
            if !samples.isPersonal {
                precondition(samples.sources.count == 14)
                try testPhotoPass(Data(contentsOf: URL(fileURLWithPath: path)), defaults: defaults)
            }
            var flow = StagingGrowRun(samples, defaults: defaults)
            let root = samples.sources[0]
            flow.select(root.id)
            flow.connect()
            flow.backToGarden()
            precondition(flow.saved.isEmpty && flow.pending.isEmpty)
            for src in samples.sources {
                flow.select(src.id)
                flow.connect()
                flow.finishSave()
                precondition(flow.step == .offer(src.id))
                flow.backToGarden()
                flow.select(src.id)
                flow.allowSource()
                flow.showClaim()
                flow.startSourceCards()
                let first = flow.question!
                precondition(first.id == src.tree.id && flow.next(.no) == nil)
                let second = flow.next(.yes)
                flow.answer(first, .yes)
                precondition(second != nil && flow.question == second)
                flow.answer(first, .no)
                precondition(flow.question == second)
                flow.answer(second!, .neutral)
                precondition(flow.step == .garden && flow.pending.isEmpty)
            }
            precondition(flow.confirmed.count == samples.sources.count)
            if !samples.photoInputs.isEmpty {
                flow.select("photos")
                flow.connect()
                flow.finishSave()
                precondition(flow.step == .offer("photos"))
                flow.allowSource()
                flow.showClaim()
                flow.startSourceCards()
                let frozen = flow.photoPass!.completed.prefix(3).map(\.card.id)
                for id in frozen {
                    let card = flow.question!
                    precondition(card.id == id)
                    flow.answer(card, .neutral)
                }
                precondition(flow.step == .garden && flow.saved.last == "photos" && flow.pending.isEmpty)
            }
            flow.openPersonality()
            flow.saveReply()
            flow.backToGarden()
            precondition(flow.step == .garden)
            flow.openPersonality()
            flow.saveReply()
            flow.approve()
            for n in 1...4 {
                precondition(flow.step == .analysis(StoryPhase(rawValue: n)!))
                flow.progress()
            }
            precondition(flow.fullReview && flow.globalCount == 8)
            while let card = flow.question { flow.answer(card, .favourite) }
            precondition(flow.step == .bloom)
            flow.reveal()
            precondition(flow.step == .result)
            let report = try StagingGrowReport(confirmed: flow.confirmed.map(\.text), facts: flow.facts,
                                               hasPet: flow.hasPet, isPersonal: samples.isPersonal)
            precondition(!report.visible.isEmpty)
            if samples.isPersonal { precondition(!flow.hasPet && report.snapshot.pet == nil) }
            flow.restart()
            flow.select(root.id)
            flow.connect()
            flow.finishSave()
            flow.allowSource()
            flow.showClaim()
            flow.startSourceCards()
            flow.answer(flow.question!, .no)
            flow.restart()
            precondition(flow.corrections == [root.tree.id])
            flow.select(root.id)
            flow.connect()
            flow.finishSave()
            flow.allowSource()
            flow.showClaim()
            flow.startSourceCards()
            precondition(flow.step == .garden && flow.question == nil)
            flow.openPersonality()
            flow.saveReply()
            flow.approve()
            for _ in 1...4 { flow.progress() }
            let fallback = samples.global.filter { ($0.requires ?? []).isEmpty }.count
            precondition(flow.globalCount == fallback && fallback > 0)
            flow.skip()
            precondition(flow.step == .bloom)
            flow.restart()
            flow.undo(root.tree.id)
            precondition(flow.corrections.isEmpty)
            print("PASS Grow replay with \(samples.sources.count) apps, optional photos, global deck, reveal, correction and undo")
        }
    }
}
