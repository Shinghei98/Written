import Security
import UIKit

/// **Netflix and Crunchyroll keep the user's login, like Shelf** (owner,
/// 2026-11-28) — so reconnecting needs no typing and the history refreshes by
/// itself. Neither service has a public API; Shelf's maker hands the password
/// to its own scraping service. **Here it never leaves the phone**:
///
/// - It is asked for in Written's own sheet, under a sentence saying exactly
///   what is kept and why (`ask`), and stored in the Keychain as
///   **this-device-only, after-first-unlock** — not in the share extension's
///   group, not migrated by a backup, not synced to iCloud, and never sent to
///   Written's servers.
/// - It is typed into the service's own login page by the app
///   (`WebHistoryImporter`'s fill step), passed as a script *argument* rather
///   than spliced into script text, and the page stays visible so a code
///   prompt or a profile picker can be finished by hand.
/// - It is erased by signing out and by Disconnect all (`deleteAll`), which is
///   the project's rule that a deletion control names everything it removes.
///
/// The refresh (`refreshIfDue`) runs at most weekly, when the app comes to the
/// foreground, in an off-screen web view; a service that asks for anything
/// more than the password (a code, a captcha) makes it give up quietly, and
/// the person can reconnect by hand.
enum StreamingCredentials {
    struct Login: Equatable { let email: String, password: String }

    private static func account(_ service: String) -> String {
        AccountScope.key("streaming-login-\(service)")
    }

    private static func query(_ service: String) -> [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: "written.streaming",
            kSecAttrAccount as String: account(service),
        ]
    }

    static func save(_ login: Login, for service: String) {
        guard let data = try? JSONSerialization.data(withJSONObject: ["e": login.email, "p": login.password]) else { return }
        SecItemDelete(query(service) as CFDictionary)
        var attributes = query(service)
        attributes[kSecValueData as String] = data
        attributes[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        attributes[kSecAttrSynchronizable as String] = kCFBooleanFalse
        SecItemAdd(attributes as CFDictionary, nil)
    }

    static func read(_ service: String) -> Login? {
        var q = query(service)
        q[kSecReturnData as String] = kCFBooleanTrue
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var item: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &item) == errSecSuccess,
              let data = item as? Data,
              let dict = try? JSONSerialization.jsonObject(with: data) as? [String: String],
              let email = dict["e"], let password = dict["p"] else { return nil }
        return Login(email: email, password: password)
    }

    static func delete(_ service: String) {
        SecItemDelete(query(service) as CFDictionary)
        UserDefaults.standard.removeObject(forKey: refreshedKey(service))
    }

    static let services = ["netflix", "crunchyroll", "chewy", "petsmart"]

    /// Sign-out and Disconnect all.
    static func deleteAll() {
        for service in services { delete(service) }
    }

    // MARK: - Asking

    /// Written's own sheet for the login, saying in words what happens to it.
    @MainActor
    static func ask(serviceName: String) async throws -> Login {
        try await withCheckedThrowingContinuation { continuation in
            let alert = UIAlertController(
                title: "Sign in to \(serviceName)",
                message: "Written keeps your \(serviceName) email and password encrypted on this phone, uses them only to read your \(serviceName == "Chewy" || serviceName == "PetSmart" ? "pets and orders" : "viewing history") now and refresh it once a week, and never sends them to Written's servers. Disconnecting deletes them.",
                preferredStyle: .alert)
            alert.addTextField { field in
                field.placeholder = "Email"
                field.keyboardType = .emailAddress
                field.textContentType = .username
                field.autocapitalizationType = .none
                field.autocorrectionType = .no
            }
            alert.addTextField { field in
                field.placeholder = "Password"
                field.isSecureTextEntry = true
                field.textContentType = .password
            }
            alert.addAction(UIAlertAction(title: "Cancel", style: .cancel) { _ in
                continuation.resume(throwing: WebHistoryImporter.ImportError.cancelled)
            })
            alert.addAction(UIAlertAction(title: "Connect", style: .default) { _ in
                let email = alert.textFields?[0].text?.trimmingCharacters(in: .whitespaces) ?? ""
                let password = alert.textFields?[1].text ?? ""
                if email.isEmpty || password.isEmpty {
                    continuation.resume(throwing: WebHistoryImporter.ImportError.failed("Enter your \(serviceName) email and password."))
                } else {
                    continuation.resume(returning: Login(email: email, password: password))
                }
            })
            guard let presenter = WebHistoryImporter.topViewController() else {
                continuation.resume(throwing: WebHistoryImporter.ImportError.failed("Couldn't open the sign-in."))
                return
            }
            presenter.present(alert, animated: true)
        }
    }

    // MARK: - Refreshing

    static func refreshedKey(_ service: String) -> String { AccountScope.key("streaming-refreshed-\(service)") }

    static func markRefreshed(_ service: String) {
        UserDefaults.standard.set(Date(), forKey: refreshedKey(service))
    }

    /// Whether a stored login is due its weekly refresh.
    static func isDue(_ service: String) -> Bool {
        guard read(service) != nil else { return false }
        guard let last = UserDefaults.standard.object(forKey: refreshedKey(service)) as? Date else { return true }
        return Date().timeIntervalSince(last) > 7 * 24 * 3600
    }

    /// The script that types the stored login into a service's sign-in page.
    /// The login arrives as `email` and `password` arguments, never inside the
    /// script's text. Handles a one-page form, an email-then-password form, and
    /// a page offering a code first ("Use password instead"). Returns what it
    /// managed, for the caller to decide whether to keep waiting.
    static let fillScript = """
    const sleep = (ms) => new Promise(r => setTimeout(r, ms));
    function setValue(el, value) {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
      setter.call(el, value);
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
    }
    function submitFrom(el) {
      const button = (el.form && el.form.querySelector('button[type="submit"], input[type="submit"]'))
        || document.querySelector('button[type="submit"], input[type="submit"]');
      if (button) { button.click(); return true; }
      if (el.form) { el.form.requestSubmit ? el.form.requestSubmit() : el.form.submit(); return true; }
      return false;
    }
    await sleep(900);
    const usePassword = [...document.querySelectorAll('button, a')].find(b => /use password|sign in with password|password instead/i.test(b.textContent || ''));
    if (usePassword) { usePassword.click(); await sleep(600); }
    const user = document.querySelector('input[name="userLoginId"], input[type="email"], input[name="email"], input[autocomplete="username"], input[name="username"]');
    let pass = document.querySelector('input[type="password"]');
    if (!user && !pass) return 'no-form';
    if (user) setValue(user, email);
    if (pass) { setValue(pass, password); submitFrom(pass); return 'submitted'; }
    submitFrom(user);
    for (let i = 0; i < 24; i++) {
      await sleep(250);
      pass = document.querySelector('input[type="password"]');
      if (pass) { setValue(pass, password); submitFrom(pass); return 'submitted-second-step'; }
    }
    return 'email-only';
    """
}
