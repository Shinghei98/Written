import Foundation
import UserNotifications

enum AccountScope {
    static let current = UUID().uuidString
    static func key(_ name: String) -> String { name + ".test." + current }
}

enum AppConfig {
    static let internalAPIReplayEnabled = true
    static let xReplayEnabled = true
}

#if WRITTEN_INTERNAL_RECALL && WRITTEN_CAMPUS_PROFILE
enum PostgREST {
    static func callFunction(_ name: String, arguments: [String: Any], expectedOwner: String?) async throws -> [[String: Any]] {
        preconditionFailure("An alert must never request cloud processing")
    }
}
#endif

@main enum GrowNotificationChecks {
    @MainActor static func main() {
        let owner = AccountScope.current
        let other = UUID().uuidString
        let id = UUID()
        var tree = TreeState.empty
        for branch in [Modality.plans, .media, .lifestyle, .music, .games, .pets] {
            let source = branch.sources.first!
            precondition(GrowCompletion.connection(source: source, status: .done(count: 1), tree: tree) == nil)
            tree.branches[branch] = ModalityMetrics.none
            for status in [SourceStatus.idle, .running, .failed(message: "test"),
                           .partial(count: 1, missing: ["cloud archive upload"])] {
                precondition(GrowCompletion.connection(source: source, status: status, tree: tree) == nil)
            }
            precondition(GrowCompletion.connection(source: source, status: .done(count: 0), tree: tree) == .connected(branch))
        }
        tree.branches[.personality] = ModalityMetrics.none
        precondition(GrowCompletion.connection(source: "chatgpt", status: .done(count: 1), tree: tree) == nil)
        let pending = PersonalityAnalysis(importID: id, completed: false)
        let done = PersonalityAnalysis(importID: id, completed: true)
        func interest(_ report: PersonalityAnalysis?, background: Bool = true, hydrating: Bool = false,
                      disconnecting: Bool = false) -> UUID? {
            GrowCompletion.pendingImport(report, inactiveOrBackground: background, hydrating: hydrating, disconnecting: disconnecting)
        }
        precondition(interest(nil) == nil && interest(done) == nil)
        precondition(interest(pending) == id && interest(pending, background: false) == nil)
        precondition(interest(pending, hydrating: true) == nil && interest(pending, disconnecting: true) == nil)
        #if WRITTEN_INTERNAL_RECALL && WRITTEN_CAMPUS_PROFILE
        precondition(!GrowCompletion.canWatch(.stopping) && !GrowCompletion.canWatch(.stopUnconfirmed))
        precondition(GrowCompletion.canWatch(.checking) && GrowCompletion.canWatch(.submitting))
        for state in CampusProfile.State.allCases {
            precondition(GrowCompletion.canWatch(.server(state)) == (state == .queued || state == .running))
        }
        #endif

        let suite = "test.written.grow." + UUID().uuidString
        let defaults = UserDefaults(suiteName: suite)!
        defer { defaults.removePersistentDomain(forName: suite) }
        var removed: [String] = []
        let growth = GrowNotifications(defaults: defaults, removePending: { removed += $0 })
        let token = String(repeating: "d", count: 64)
        growth.register(owner: owner, token: token)
        let event = GrowCompletion.connected(.plans)
        precondition(growth.device == nil && growth.request(event, owner: owner, visibility: .background) == nil)
        growth.enable(for: owner)
        let device = growth.device!
        // Foreground completion is never replayed on departure. A permission
        // sheet can take the app inactive and back without going Home.
        precondition(growth.request(event, owner: owner, visibility: .active) == nil)
        precondition(growth.request(event, owner: owner, visibility: .inactive) == nil)
        growth.returned()
        precondition(growth.enteredBackground(owner: owner, now: 10).isEmpty)
        precondition(growth.request(event, owner: other, visibility: .background) == nil)
        let alert = growth.request(event, owner: owner, visibility: .background, now: 11)!
        precondition(alert.trigger == nil && alert.content.badge == nil)
        precondition(alert.content.title == "Events connected")
        precondition(growth.request(event, owner: owner, visibility: .background, now: 12) == nil)
        let second = growth.request(.connected(.pets), owner: owner, visibility: .background, now: 12)!
        precondition(second.identifier != alert.identifier && second.trigger == nil)
        growth.returned()
        removed.removeAll()

        // Complete during a swipe. Repeated sources and duplicate lifecycle
        // callbacks cannot double-submit. Distinct completed stages survive.
        for completion in [event, event, .archiveSaved] {
            precondition(growth.request(completion, owner: owner, visibility: .inactive) == nil)
        }
        let leaving = growth.enteredBackground(owner: owner, now: 20)
        precondition(Set(leaving.map { $0.content.title }) == ["Events connected", "Your import is saved"])
        precondition(leaving.count == 2 && growth.enteredBackground(owner: owner, now: 20.5).isEmpty)
        for request in leaving {
            let trigger = request.trigger as! UNTimeIntervalNotificationTrigger
            precondition(!trigger.repeats && trigger.timeInterval == 1)
        }
        precondition(growth.request(event, owner: owner, visibility: .background, now: 20.8) == nil)
        let later = growth.request(.connected(.pets), owner: owner, visibility: .background, now: 21)!
        precondition(later.trigger == nil)
        growth.returned()
        precondition(Set(removed) == Set(leaving.map(\.identifier) + [later.identifier]))

        // A completion callback can beat didEnterBackground. A late add
        // callback from the previous trip may only cancel its own ID.
        let early = growth.request(event, owner: owner, visibility: .background, now: 30)!
        precondition(early.trigger is UNTimeIntervalNotificationTrigger)
        precondition(growth.enteredBackground(owner: owner, now: 30.1).isEmpty)
        removed.removeAll()
        precondition(!growth.submissionFinished(id: leaving[0].identifier, accepted: true))
        precondition(removed == [leaving[0].identifier])
        precondition(growth.submissionFinished(id: early.identifier, accepted: false))
        let retry = growth.request(event, owner: owner, visibility: .background, now: 30.3)!
        precondition(retry.identifier != early.identifier && retry.trigger != nil)
        precondition(growth.submissionFinished(id: retry.identifier, accepted: true))
        precondition(growth.request(event, owner: owner, visibility: .background, now: 35) == nil)
        growth.returned()
        growth.enable(for: other)
        precondition(growth.request(event, owner: owner, visibility: .inactive) == nil)
        precondition(growth.enteredBackground(owner: other).isEmpty)
        growth.returned()
        precondition(growth.request(event, owner: other, visibility: .inactive) == nil)
        growth.reset(owner: other)
        precondition(growth.enteredBackground(owner: owner).isEmpty)
        growth.returned()

        // Registration alone does not contact the server. Only an outstanding
        // watch needs disarming, including across relaunch or reordered calls.
        let now = Date(timeIntervalSince1970: 1_800_000_000)
        precondition(growth.update(device, now: now) == nil)
        let watch = GrowWatch(owner: owner, deviceToken: token, routeToken: device.routeToken, importID: id)
        let arm = growth.update(watch, now: now)!
        precondition(arm.arguments["p_sequence"] as? Int64 == 1_800_000_000_000_000)
        precondition(arm.arguments["p_away"] as? Bool == true)
        precondition(arm.arguments["p_token"] as? String == token)
        precondition(arm.arguments["p_route_token"] as? String == device.routeToken)
        precondition(arm.arguments["p_import_id"] as? String == id.uuidString.lowercased())
        precondition(JSONSerialization.isValidJSONObject(arm.arguments))
        let cancel = growth.update(device, now: now)!
        precondition(cancel.sequence > arm.sequence && !growth.isCurrent(arm))
        precondition(cancel.arguments["p_import_id"] is NSNull && cancel.arguments["p_away"] as? Bool == false)
        let again = growth.update(watch, now: now)!
        growth.acknowledged(cancel)
        precondition(growth.isCurrent(again))
        let restored = GrowNotifications(defaults: defaults)
        restored.register(owner: owner, token: token)
        let cold = restored.update(restored.device!, now: now)!
        precondition(cold.sequence > again.sequence && cold.watch.importID == nil)
        restored.acknowledged(cold)
        precondition(restored.update(device, now: now) == nil)

        // The server compares a verified report's completion time with the
        // departure sequence. A seal halfway through the swipe must qualify.
        let start = now.addingTimeInterval(10)
        let away = start.addingTimeInterval(0.5)
        let started = Int64(start.timeIntervalSince1970 * 1_000_000)
        restored.becameInactive(watching: watch, now: start)
        precondition(restored.update(device, now: start) == nil)
        let crossing = restored.update(watch, now: away)!
        precondition(crossing.sequence == started && crossing.sequence < started + 250_000)
        let back = restored.update(device, now: away)!
        precondition(back.sequence == started + 500_000 && !restored.isCurrent(crossing))
        restored.acknowledged(back)

        // A dismissed permission sheet, a different import and a long
        // interruption cannot extend eligibility to an earlier report.
        let changed = GrowWatch(owner: owner, deviceToken: token, routeToken: device.routeToken, importID: UUID())
        for (offset, current, returned, duration) in [(20.0, watch, true, 0.5),
                                                     (30.0, changed, false, 0.5),
                                                     (40.0, watch, false, 3.0)] {
            let leaving = now.addingTimeInterval(offset)
            let confirmed = leaving.addingTimeInterval(duration)
            restored.becameInactive(watching: watch, now: leaving)
            if returned { restored.returned() }
            let armed = restored.update(current, now: confirmed)!
            precondition(armed.sequence == Int64(confirmed.timeIntervalSince1970 * 1_000_000))
            restored.acknowledged(restored.update(device, now: confirmed)!)
        }

        let info = alert.content.userInfo
        precondition(info.count == 2 && info["category"] as? String == "grow")
        let route = info["token"] as! String
        precondition(route == device.routeToken && route != token && route != owner && route != id.uuidString)
        precondition(restored.accepts(route, owner: owner) && !restored.accepts(route, owner: other))
        restored.reset(owner: owner)
        precondition(restored.device == nil && !restored.accepts(route, owner: owner))
        let router = NotificationRouter.shared
        router.receive(userInfo: info)
        precondition(router.pending == .grow(route))
        router.pending = nil
        router.receive(userInfo: ["category": "grow"])
        precondition(router.pending == nil)
        router.receive(userInfo: ["category": "like"])
        precondition(router.pending == .admirers)
        router.receive(userInfo: ["category": "message", "thread": "fixture"])
        precondition(router.pending == .conversation("fixture"))
        router.receive(userInfo: ["category": "match"])
        precondition(router.pending == .chatList)
        print("PASS: swipe Home, immediate background Grow alerts, cancellation, Personality watches, account isolation, social routing")
    }
}
