// Run with tools/test_staging_device_checks.sh. No phone or notification permission needed.
import Foundation
import UserNotifications

@main enum StagingDeviceTests {
    @MainActor static func main() async throws {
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
    }
}
