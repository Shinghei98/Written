import SwiftUI
import UIKit
import UserNotifications

/// Handles notification registration, routing and application-wide alert timing.
///
/// `didRegisterForRemoteNotificationsWithDeviceToken` is how APNs hands the app
/// its token, and there is **no SwiftUI equivalent** — no `.onReceive`, no
/// environment value, no async accessor. `UIApplicationDelegateAdaptor` is the
/// only route, which is why a SwiftUI-only app grows a delegate the day it grows
/// notifications.
///
/// The scene still owns the server-side Personality watch in AppShell.
final class PushDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {

    /// The token this launch was given, kept so sign-out can withdraw it.
    ///
    /// Nothing else can produce it: APNs tells the app once per launch and there
    /// is no way to ask again. A sign-out with no token to hand `forget` would
    /// leave the row in place and send the next notification for this account to
    /// a phone somebody else is now signed into.
    static private(set) var currentToken: String?

    func application(
        _ application: UIApplication,
        didFinishLaunchingWithOptions options: [UIApplication.LaunchOptionsKey: Any]? = nil
    ) -> Bool {
        // Set here rather than lazily, because a notification tapped from a cold
        // launch is delivered *during* start-up — a delegate assigned later has
        // already missed it.
        UNUserNotificationCenter.current().delegate = self
        // Observe the whole application, even when a sheet covers the shell.
        let lifecycle = NotificationCenter.default
        lifecycle.addObserver(self, selector: #selector(backgroundedForGrow(_:)),
                              name: UIApplication.didEnterBackgroundNotification, object: nil)
        for name in [UIApplication.willEnterForegroundNotification, UIApplication.didBecomeActiveNotification] {
            lifecycle.addObserver(self, selector: #selector(returnedForGrow(_:)), name: name, object: nil)
        }
        // Reattach to uploads the system kept sending while the app was gone,
        // and hear how they ended (`BackgroundUploads`).
        LibraryPhotoUploader.listen()
        BackgroundUploads.shared.reconnect()
        // The photo-upload troubleshooting log is retired (owner, 2026-11-29);
        // remove the copy a test build left behind.
        if let caches = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first {
            try? FileManager.default.removeItem(at: caches.appendingPathComponent("background-trace.log"))
        }
        return true
    }

    @objc private func backgroundedForGrow(_ notification: Notification) {
        PushService.enteredBackground()
    }

    @objc private func returnedForGrow(_ notification: Notification) {
        PushService.growth.returned()
    }

    func applicationProtectedDataDidBecomeAvailable(_ application: UIApplication) {
        LibraryPhotoUploader.resumeIfOwed(afterUnlock: true)
    }

    /// iOS woke the app because background uploads finished; their results are
    /// delivered to `BackgroundUploads`, which calls this back when done.
    func application(
        _ application: UIApplication,
        handleEventsForBackgroundURLSession identifier: String,
        completionHandler: @escaping () -> Void
    ) {
        guard identifier == BackgroundUploads.identifier else { completionHandler(); return }
        LibraryPhotoUploader.listen()
        BackgroundUploads.shared.handleEvents(completionHandler)
    }

    func application(
        _ application: UIApplication,
        didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data
    ) {
        // APNs hands over 32 raw bytes; the wire format is lowercase hex.
        let token = deviceToken.map { String(format: "%02x", $0) }.joined()
        Self.currentToken = token
#if DEBUG
        // Printed unconditionally rather than behind `-push ask`, because the
        // moment it is wanted is rarely the moment it was asked for — and it
        // costs one line in a console nobody ships. Paste it into Apple's Push
        // Notifications Console to prove the entitlement, the key and the
        // environment before any of our own machinery is involved.
        print("[push] device token: \(token)")
        print("[push] environment: \(PushService.environment)")
#endif
        Task { await PushService.shared.register(token: token) }
    }

    func application(
        _ application: UIApplication,
        didFailToRegisterForRemoteNotificationsWithError error: Error
    ) {
        // The usual cause is the one this project has already been bitten by
        // twice with HealthKit: a missing entitlement, stripped at packaging
        // rather than absent from the `.entitlements` file. It reads as
        // `no valid "aps-environment" entitlement string found`.
        Task { await PushService.shared.registrationFailed(error.localizedDescription) }
    }

    /// Somebody tapped a notification.
    ///
    /// **This is also how a cold launch arrives.** Tapping a banner for an app
    /// that is not running launches it and delivers here during start-up, which
    /// is why the delegate is assigned in `didFinishLaunchingWithOptions` rather
    /// than lazily — a delegate set any later has already missed it. Nothing in
    /// the view tree exists at that moment, so the destination is recorded and
    /// the screens consume it when they are built. See `NotificationRouter`.
    func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        didReceive response: UNNotificationResponse
    ) async {
        let info = response.notification.request.content.userInfo
        await MainActor.run { NotificationRouter.shared.receive(userInfo: info) }
    }

    /// Suppress local and remote Grow alerts racing a return to the app.
    /// The existing foreground experience for social notifications stays intact.
    func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        willPresent notification: UNNotification
    ) async -> UNNotificationPresentationOptions {
        if notification.request.content.userInfo["category"] as? String == "grow" { return [] }
        return [.banner, .sound, .badge]
    }
}
