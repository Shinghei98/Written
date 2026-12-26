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
            GrowCompletion.pendingImport(report, background: background, hydrating: hydrating, disconnecting: disconnecting)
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
        let growth = GrowNotifications(defaults: defaults)
        let token = String(repeating: "d", count: 64)
        growth.register(owner: owner, token: token)
        let event = GrowCompletion.connected(.plans)
        precondition(growth.device == nil && growth.request(event, owner: owner, background: true) == nil)
        growth.enable(for: owner)
        let device = growth.device!
        precondition(growth.request(event, owner: owner, background: false) == nil)
        precondition(growth.request(event, owner: other, background: true) == nil)
        let alert = growth.request(event, owner: owner, background: true)!
        precondition(alert.trigger == nil && alert.content.badge == nil)
        precondition(alert.content.title == "Events connected")
        precondition(growth.request(event, owner: owner, background: true) == nil)
        let second = growth.request(.connected(.pets), owner: owner, background: true)!
        precondition(second.identifier != alert.identifier && second.trigger == nil)
        growth.returned()
        precondition(growth.request(event, owner: owner, background: false) == nil)
        precondition(growth.request(event, owner: owner, background: true) != nil)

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
        print("PASS: immediate background-only Grow alerts, Personality watch ordering, account isolation, social routing")
    }
}
