#if WRITTEN_CAMPUS_STUDENT
import Foundation

/// Only the authenticated status RPC can establish that the current account
/// has an active route. Checking a fresh import ID reads no previous receipt,
/// writes no policy decision and cannot allocate a job or a photo snapshot.
enum CampusEnrollment: LocalizedError {
    case unavailable

    var errorDescription: String? {
        "Campus imports are available by invitation. Check with the Written team before trying again."
    }

    static func requireActiveRoute(owner: String) async throws {
        let probe = PersonalityImportWindow.Request(owner: owner, importID: UUID(), revision: UUID())
        let scope = CampusProfile.Scope(request: probe, connections: [])
        let state = try await CampusProfile.call(.status, scope: scope)
        guard state == .absent else { throw CampusEnrollment.unavailable }
    }
}

/// Student-only import policy. Never infer a selection from full PhotoKit
/// access or from an upload started by an older internal build.
struct CampusPhotos {
    static let limit = 25
    static let jpegLimit = 1_000_000
    let identifiers: [String]

    init?(_ identifiers: [String]) {
        guard (1...Self.limit).contains(identifiers.count),
              identifiers.allSatisfy({ !$0.isEmpty }), Set(identifiers).count == identifiers.count else { return nil }
        self.identifiers = identifiers
    }

    private static func key(_ owner: String) -> String { "written.selectedPhotos.v1.\(owner)" }

    func save(owner: String, generation: String) {
        UserDefaults.standard.set(["generation": generation, "ids": identifiers], forKey: Self.key(owner))
    }

    static func load(owner: String, generation: String?) -> Self? {
        guard let generation, generation.hasPrefix("selected-v1:"),
              let stored = UserDefaults.standard.dictionary(forKey: key(owner)),
              stored["generation"] as? String == generation,
              let identifiers = stored["ids"] as? [String] else { return nil }
        return Self(identifiers)
    }

    static func forget(owner: String) { UserDefaults.standard.removeObject(forKey: key(owner)) }
}
#endif
