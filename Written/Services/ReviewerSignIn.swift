import Foundation

/// **The Google reviewer build signs itself in (2026-11-22).**
///
/// Google's Third-Party Data Safety team asked for "active test credentials"
/// with every authentication blocker removed — phone verification named first.
/// Written accounts are phone-only, so the reviewer build skips the sign-in
/// page entirely and signs in as the App Store tester account (a Supabase test
/// number with a fixed code; see `docs/APP-STORE-1.0.md` §5–6).
///
/// Compiled into every build, active only under `REVIEW_BUILD`, which is set
/// on the archive command line and nowhere in the project — so no Debug,
/// TestFlight or App Store build can take this path by accident. The number
/// and code arrive the same way, as Info.plist values filled from
/// `~/.written/env` at archive time; an ordinary build carries empty strings.
///
/// **The account is shared by every reviewer**, by the owner's choice. The
/// reviewer build therefore also withholds Explore, Chat and Delete account
/// (see `isActive` call sites): reviewers see only their own connections,
/// never other people's profiles, and cannot destroy the account the next
/// reviewer needs.
enum ReviewerSignIn {
    static var isActive: Bool {
        #if REVIEW_BUILD
        return true
        #else
        return false
        #endif
    }

    private static func value(_ key: String) -> String? {
        guard let raw = Bundle.main.object(forInfoDictionaryKey: key) as? String else { return nil }
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        // An unexpanded `$(…)` means the build setting was never passed.
        return trimmed.isEmpty || trimmed.hasPrefix("$(") ? nil : trimmed
    }

    enum Failure: LocalizedError {
        case notConfigured
        var errorDescription: String? {
            "This review build was made without its test account."
        }
    }

    /// Requests the (never-sent) code for the test number, then verifies it.
    /// Supabase answers a test number without contacting an SMS provider.
    static func signIn() async throws {
        guard let phone = value("WrittenReviewerPhone"),
              let code = value("WrittenReviewerCode") else { throw Failure.notConfigured }
        try await SupabaseAuth.shared.sendOTP(phone: phone)
        try await SupabaseAuth.shared.verifyOTP(phone: phone, code: code)
    }
}
