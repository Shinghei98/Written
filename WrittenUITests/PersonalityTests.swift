import UIKit
import XCTest

/// Uses the signed-out simulator fixture and real import sheet. Never sends a response.
final class PersonalityTests: XCTestCase {
    private func launch(stage: Int = 5, receipt: String, submit: Bool = false) -> XCUIApplication {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchArguments = ["-route", "home", "-stage", String(stage), "-solo", "1",
                               "-analysis-fixture", receipt]
        if submit { app.launchArguments += ["-connect", "chatgpt"] }
        app.launch()
        return app
    }

    func testWaitsForGamesOrPets() {
        let app = launch(stage: 4, receipt: "waiting")
        XCTAssertTrue(app.buttons["Connect Games"].waitForExistence(timeout: 12))
        XCTAssertTrue(app.buttons["Connect Pets"].exists)
        XCTAssertFalse(app.buttons["Connect Personality"].exists)
    }

    func testPetsStaysVisibleAfterGamesAndPersonality() {
        let app = launch(stage: 5, receipt: "complete", submit: true)
        XCTAssertTrue(app.staticTexts["Blooming"].waitForExistence(timeout: 15))
        XCTAssertTrue(app.staticTexts["Click reveal to discover yourself."].exists)
        // The plant badges share these labels. Only the scrolling cards are prompts.
        let cards = app.scrollViews.buttons
        let pets = cards["Connect Pets"]
        XCTAssertTrue(pets.wait(for: \.isHittable, toEqual: true, timeout: 5))
        XCTAssertFalse(cards["Connect Games"].exists)
        pets.tap()
        XCTAssertTrue(app.buttons["Chewy"].waitForExistence(timeout: 5))
    }

    func testNoOptionalPromptWhenBothAreConnected() {
        let app = launch(stage: 6, receipt: "complete", submit: true)
        XCTAssertTrue(app.staticTexts["Blooming"].waitForExistence(timeout: 15))
        let cards = app.scrollViews.buttons
        XCTAssertTrue(cards["Connected to Pets"].exists)
        XCTAssertTrue(cards["Connected to Games"].exists)
        XCTAssertFalse(cards["Connect Pets"].exists)
        XCTAssertFalse(cards["Connect Games"].exists)
    }

    #if targetEnvironment(simulator)
    @MainActor
    private func capture(_ app: XCUIApplication, _ name: String) {
        let screenshot = XCTAttachment(screenshot: app.screenshot())
        screenshot.name = name
        screenshot.lifetime = .keepAlways
        add(screenshot)
    }

    @MainActor
    private func tapPaste(_ button: XCUIElement) {
        XCTAssertTrue(button.wait(for: \.isHittable, toEqual: true, timeout: 5))
        XCTAssertTrue(button.isEnabled)
        XCTAssertGreaterThan(button.frame.width, 200)
        // Hit the edge of the row, away from the icon and text.
        button.coordinate(withNormalizedOffset: CGVector(dx: 0.15, dy: 0.5)).tap()
    }

    @MainActor
    func testChooseClaudeOrGeminiAndChangeProviders() {
        let app = launch(receipt: "complete")
        let button = app.scrollViews.buttons["Connect Personality"]
        XCTAssertTrue(button.wait(for: \.isHittable, toEqual: true, timeout: 12))
        XCTAssertTrue(app.staticTexts["Finish with personality."].exists)
        capture(app, "Personality card")
        button.tap()
        for name in ["ChatGPT", "Claude", "Gemini"] {
            XCTAssertTrue(app.buttons[name].waitForExistence(timeout: 5))
        }
        capture(app, "Choose an app")
        app.buttons["Claude"].tap()
        XCTAssertTrue(app.buttons["claude.open"].waitForExistence(timeout: 4))
        app.buttons["personality.back"].tap()
        for name in ["Claude", "Gemini"] {
            let key = name.lowercased()
            XCTAssertTrue(app.buttons[name].waitForExistence(timeout: 4))
            app.buttons[name].tap()
            let open = app.buttons["\(key).open"]
            XCTAssertTrue(open.waitForExistence(timeout: 5))
            XCTAssertTrue(open.label.contains("Open \(name)"))
            XCTAssertTrue(app.staticTexts["We’ll fill in the prompt. Tap Send in \(name), copy the full reply, then come back and tap Paste."].exists)
            capture(app, "Open \(name)")
            open.tap()
            XCTAssertTrue(app.staticTexts["Copy the full reply in \(name), then tap Paste here to connect."]
                .waitForExistence(timeout: 4))
            let reply = name == "Claude"
                ? "Personal Context Report — Sample\n\n" + String(repeating: "An interpretation of how the person spends their free time.\n\n", count: 420)
                : #"["e01","s01",null,null,"said","I collect stamps."]"#
            UIPasteboard.general.setObjects([reply as NSString],
                                            localOnly: true, expirationDate: Date().addingTimeInterval(60))
            tapPaste(app.buttons["\(key).paste"])
            XCTAssertTrue(app.staticTexts["Your flowerbud"].waitForExistence(timeout: 6))
            XCTAssertFalse(open.exists)
            XCTAssertTrue(app.staticTexts["Blooming"].waitForExistence(timeout: 8))
            app.scrollViews.buttons["Connected to Personality"].tap()
            XCTAssertTrue(app.buttons.matching(NSPredicate(format: "label CONTAINS %@ AND label CONTAINS 'Connected'", name))
                .firstMatch.waitForExistence(timeout: 4))
        }
    }

    @MainActor
    func testPasteValidatesAndConnectsWithoutAnotherTap() {
        func copyReply(_ reply: String) {
            UIPasteboard.general.setObjects([reply as NSString], localOnly: true,
                                            expirationDate: Date().addingTimeInterval(60))
        }

        UIPasteboard.general.setObjects([UIImage(systemName: "leaf")!], localOnly: true,
                                        expirationDate: Date().addingTimeInterval(60))
        let app = launch(receipt: "complete")
        let button = app.buttons["Connect Personality"]
        XCTAssertTrue(button.waitForExistence(timeout: 12))
        button.tap()
        XCTAssertTrue(app.buttons["ChatGPT"].waitForExistence(timeout: 5))
        app.buttons["ChatGPT"].tap()
        let open = app.buttons["chatgpt.open"]
        XCTAssertTrue(open.waitForExistence(timeout: 6))
        XCTAssertFalse(app.textViews["chatgpt.response"].exists)
        capture(app, "Open ChatGPT")
        open.tap()
        XCUIDevice.shared.press(.home)
        app.activate()
        XCTAssertTrue(app.staticTexts["Copy the full reply in ChatGPT, then tap Paste here to connect."]
            .waitForExistence(timeout: 5))
        let paste = app.buttons["chatgpt.paste"]
        capture(app, "Paste reply")
        tapPaste(paste)
        let error = app.staticTexts["chatgpt.error"]
        XCTAssertTrue(error.waitForExistence(timeout: 4))
        XCTAssertTrue(error.label.contains("Couldn’t paste any text"))
        XCTAssertFalse(app.staticTexts["Your flowerbud"].exists)
        copyReply(#"["e01","incomplete"]"#)
        tapPaste(paste)
        XCTAssertTrue(error.wait(for: \.label, toEqual: "Check line 1 or copy the full reply again. Each entry needs its own line.", timeout: 4), error.label)
        XCTAssertFalse(app.staticTexts["Your flowerbud"].exists)
        let fullReply = (1...50).map { index in
            let id = String(format: "%02d", index)
            return #"["e\#(id)","s01","g\#(id)","2025-08","did","I catalogued postcard \#(id) in a collection of illustrated seaside towns and kept the original stamp."]"#
        }.joined(separator: "\n")
        copyReply(fullReply)
        tapPaste(paste)
        XCTAssertTrue(app.staticTexts["Your flowerbud"].waitForExistence(timeout: 7))
        XCTAssertFalse(paste.exists)
        XCTAssertFalse(open.exists)
        XCTAssertTrue(app.staticTexts["Blooming"].waitForExistence(timeout: 8))
    }
    #endif

    @MainActor
    func testOlderResultLeavesBudClosed() {
        let app = launch(receipt: "stale", submit: true)
        let reading = app.staticTexts["Gathering Stories..."]
        XCTAssertTrue(reading.waitForExistence(timeout: 12))
        XCTAssertTrue(app.staticTexts["Percolating"].exists)
        let bar = app.descendants(matching: .any)["grow.progress"].firstMatch
        XCTAssertTrue(bar.exists)
        XCTAssertEqual(bar.frame.midX, app.frame.midX, accuracy: 2)
        XCTAssertFalse(app.staticTexts["Blooming"].waitForExistence(timeout: 6))
        XCTAssertTrue(reading.exists)
        XCTAssertFalse(app.staticTexts["Your flowerbud"].exists)
        #if targetEnvironment(simulator)
        capture(app, "Gathering Stories")
        #endif
    }

    #if targetEnvironment(simulator)
    @MainActor
    func testGrowSubtitleCyclesWithoutMovingProgress() {
        let app = launch(receipt: "waiting", submit: true)
        let title = app.staticTexts["Gathering Stories..."]
        let subtitle = app.staticTexts["grow.progress.subtitle"]
        let reminder = "You can switch apps and come back later."
        let bar = app.descendants(matching: .any)["grow.progress"].firstMatch
        XCTAssertTrue(title.waitForExistence(timeout: 12))
        // The simulator can finish attaching partway through the first cycle.
        // Observe one label so two separate queries can't straddle a transition.
        XCTAssertTrue(subtitle.wait(for: \.label, toEqual: "Percolating", timeout: 9))
        let barY = bar.frame.midY

        XCTAssertTrue(subtitle.wait(for: \.label, toEqual: reminder, timeout: 7))
        XCTAssertTrue(title.exists)
        XCTAssertEqual(bar.frame.midY, barY, accuracy: 1)

        XCTAssertTrue(subtitle.wait(for: \.label, toEqual: "Percolating", timeout: 7))
        XCTAssertTrue(title.exists)
        XCTAssertEqual(bar.frame.midY, barY, accuracy: 1)
    }
    #endif

    #if WRITTEN_INTERNAL_RECALL && targetEnvironment(simulator)
    @MainActor
    func testFinishedAnalysisRestoresFlowerbudWhileAwaitingAnswers() {
        let app = launch(receipt: "first-review", submit: true)
        let reading = app.staticTexts["Gathering Stories..."]
        XCTAssertTrue(reading.waitForExistence(timeout: 12))
        let paragraph = app.staticTexts["Your flower will open after your first round of questions…"]
        XCTAssertTrue(paragraph.waitForExistence(timeout: 10))
        let title = app.staticTexts["Your flowerbud"]
        XCTAssertTrue(title.exists)
        XCTAssertEqual(title.frame.minX, paragraph.frame.minX, accuracy: 2)
        XCTAssertLessThan(title.frame.minX, app.frame.width * 0.12)
        XCTAssertFalse(reading.exists)
        XCTAssertFalse(app.staticTexts["Percolating"].exists)
        XCTAssertFalse(app.descendants(matching: .any)["grow.progress"].firstMatch.exists)
        XCTAssertFalse(app.staticTexts["Blooming"].exists)
        capture(app, "Flowerbud awaiting answers")
    }

    @MainActor
    func testFourStoryPhasesFollowWorkerProgress() {
        let app = launch(receipt: "story-stages", submit: true)
        let bar = app.descendants(matching: .any)["grow.progress"].firstMatch
        let stages = [("Gathering Stories...", "Percolating"), ("Reading Stories...", "Osmosing"),
                      ("Understanding Stories...", "Photosynthesizing"), ("Consolidating...", "Writing your next chapter")]
        for (index, stage) in stages.enumerated() {
            XCTAssertTrue(app.staticTexts[stage.0].waitForExistence(timeout: 14))
            XCTAssertTrue(app.staticTexts[stage.1].exists)
            XCTAssertEqual(bar.value as? String, "Step \(index + 1) of 4")
            capture(app, stage.0)
        }
        XCTAssertTrue(bar.waitForNonExistence(timeout: 10))
    }
    #endif
}
