#if WRITTEN_INTERNAL_RECALL
import XCTest

/// Exercise the internal picker with no account, connections or previous selections.
final class InternalConnectionsTests: XCTestCase {
    override func setUp() {
        continueAfterFailure = false
    }

    func testGrowOffersLifestyleBeforeInterests() {
        let app = XCUIApplication()
        for (stage, category, source) in [("2", "Lifestyle", "Apple Photos"), ("3", "Interests", "X")] {
            app.launchArguments = ["-route", "home", "-stage", stage, "-solo", "1"]
            app.launch()
            let connect = app.buttons.matching(NSPredicate(format: "label CONTAINS %@", "Connect \(category)")).firstMatch
            XCTAssertTrue(connect.waitForExistence(timeout: 15), "Missing \(category) picker")
            if stage == "2" {
                let interests = app.buttons.matching(NSPredicate(format: "label CONTAINS %@", "Connect Interests"))
                XCTAssertEqual(interests.count, 0, "Interests should unlock after Lifestyle")
            }
            XCTAssertFalse(app.buttons["all-apps"].exists)
            XCTAssertFalse(app.buttons["All apps"].exists)
            XCTAssertFalse(app.buttons["Profile test"].exists)
            connect.tap()
            let row = app.buttons[source].firstMatch
            XCTAssertTrue(row.waitForExistence(timeout: 8), "Missing \(source) in \(category)")
            XCTAssertTrue(row.isHittable)
            app.terminate()
        }
    }

    func testSettingsHasNoProfileTestSection() {
        let app = XCUIApplication()
        app.launchArguments = ["-route", "home", "-onboarded", "1",
                               "-tab", "dashboard", "-settings", "1", "-solo", "1"]
        app.launch()
        XCTAssertTrue(app.staticTexts["Settings"].firstMatch.waitForExistence(timeout: 15))
        for _ in 0..<4 {
            XCTAssertFalse(app.buttons["Profile test"].exists)
            XCTAssertFalse(app.staticTexts["Profile test"].exists)
            app.swipeUp()
        }
    }
}
#endif
