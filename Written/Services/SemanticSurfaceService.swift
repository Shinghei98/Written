import Foundation

/// Shared reads for discovery and profile bios, and the account's distillation erasure.
actor SemanticSurfaceService {
    static let shared = SemanticSurfaceService()

    struct Assertion: Identifiable, Sendable {
        let id: UUID
        let label: String
        let displayState: String
        let strength: Double?
        let blockKey: String?

        var isConfirmed: Bool { displayState == "confirmed" }
        var isSuppressed: Bool { displayState == "suppressed" }
    }

    private(set) var lastError: String?

    func enabledSurfaces() async -> Set<String> {
        guard AppConfig.semanticSurfacesEnabled else { return [] }
        do {
            let rows = try await PostgREST.callFunction("feature_flags")
            let enabled = rows.compactMap { row -> String? in
                guard (row["enabled"] as? Bool) == true else { return nil }
                return row["flag_key"] as? String
            }
            lastError = nil
            return Set(enabled)
        } catch {
            lastError = error.localizedDescription
            return []
        }
    }

    /// Disconnect all must erase distillation even when semantic reads are disabled.
    func forgetDistillation() async -> String? {
        do {
            _ = try await PostgREST.callFunction("forget_distillation")
            lastError = nil
            return nil
        } catch {
            lastError = error.localizedDescription
            return error.localizedDescription
        }
    }

    /// Returns nil on failure. A disabled surface has no assertions to contribute to the bio.
    func assertions() async -> [Assertion]? {
        guard AppConfig.semanticSurfacesEnabled else { return [] }
        do {
            let rows = try await PostgREST.callFunction("list_assertions")
            lastError = nil
            return rows.compactMap(Self.assertion(from:))
        } catch let error as PostgREST.Failure {
            // A disabled feature and denied access both use 42501. Only the former is an empty result.
            if case .server(_, let code, let message) = error,
               code == "42501", message.contains("is disabled") {
                lastError = nil
                return []
            }
            lastError = error.localizedDescription
            return nil
        } catch {
            lastError = error.localizedDescription
            return nil
        }
    }

    #if DEBUG
    func probe() async -> String {
        guard AppConfig.semanticSurfacesEnabled else {
            return "AppConfig.semanticSurfacesEnabled is false: this build never asks."
        }

        let flags = await enabledSurfaces()
        var lines = ["flags on: " + (flags.isEmpty ? "none" : flags.sorted().joined(separator: ", "))]
        if let failure = lastError {
            lines.append("feature_flags failed: \(failure)")
        }

        guard let found = await assertions() else {
            return (lines + ["list_assertions: could not ask — \(lastError ?? "no reason given")"])
                .joined(separator: "\n")
        }

        if found.isEmpty {
            lines.append(
                flags.contains("memories_reads")
                    ? "list_assertions: reached, and returned nothing."
                    : "list_assertions: the server declined — memories_reads is off, "
                      + "which is the surface guard working."
            )
            return lines.joined(separator: "\n")
        }

        let confirmed = found.filter(\.isConfirmed).count
        let suppressed = found.filter(\.isSuppressed).count
        lines.append("\(found.count) assertion(s), \(confirmed) confirmed, \(suppressed) suppressed")
        for assertion in found.prefix(5) {
            let strength = assertion.strength.map { String(format: "%.3f", $0) } ?? "—"
            lines.append("  \(assertion.label) · \(strength) · \(assertion.displayState)")
        }
        if found.count > 5 { lines.append("  … and \(found.count - 5) more") }
        return lines.joined(separator: "\n")
    }
    #endif

    private static func assertion(from row: [String: Any]) -> Assertion? {
        guard let idText = row["assertion_id"] as? String,
              let id = UUID(uuidString: idText),
              let label = row["label"] as? String, !label.isEmpty
        else { return nil }
        return Assertion(id: id, label: label, displayState: row["display_state"] as? String ?? "default",
                         strength: row["strength"] as? Double, blockKey: row["block_key"] as? String)
    }
}
