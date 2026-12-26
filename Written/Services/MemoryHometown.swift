import Combine
import Foundation

/// Owner-only Biographics data. Keep this out of the dating location, public
/// biography, imported source observations and the two independent guesses.
struct MemoryHometown: Equatable, Sendable {
    enum ValidationError: Error { case invalidCountry }
    enum Source: String, Sendable { case empty, inferred, user, cleared }

    struct Place: Equatable, Sendable {
        let city: String
        let country: String

        static func cityName(_ text: String) -> String? {
            let name = text.precomposedStringWithCompatibilityMapping
                .split(whereSeparator: \.isWhitespace).joined(separator: " ")
            guard (1...64).contains(name.unicodeScalars.count),
                  name.range(of: #"^\p{L}(?:[\p{L}\p{M} .’'\-]*[\p{L}\p{M}])?\z"#, options: .regularExpression) != nil,
                  !["city", "unknown", "unsure", "unclear", "none", "undetermined",
                    "not sure", "not known", "not provided"].contains(name.lowercased())
            else { return nil }
            return name
        }

        init?(city: String, country: String) {
            guard let name = Self.cityName(city), country.utf8.count == 2,
                  country.utf8.allSatisfy({ (65...90).contains($0) })
            else { return nil }
            self.city = name
            self.country = country
        }

        var regionName: String {
            Locale.current.localizedString(forRegionCode: country) ?? country
        }

        var label: String {
            city.localizedCaseInsensitiveCompare(regionName) == .orderedSame ? city : "\(city), \(regionName)"
        }
    }

    let source: Source
    let place: Place?

    init(rows: [[String: Any]]) throws {
        guard rows.count == 1, let payload = rows[0]["payload"] as? [String: Any],
              let raw = payload["source"] as? String, let source = Source(rawValue: raw)
        else { throw URLError(.badServerResponse) }
        self.source = source
        switch source {
        case .inferred, .user:
            guard let city = payload["city"] as? String, let country = payload["country"] as? String,
                  let place = Place(city: city, country: country) else { throw URLError(.badServerResponse) }
            self.place = place
        case .empty, .cleared:
            guard payload["city"] is NSNull, payload["country"] is NSNull else { throw URLError(.badServerResponse) }
            place = nil
        }
    }
}

/// Hold only the current account's acknowledged value while Memories is mounted.
/// A delayed refresh must never replace a subsequent Confirm.
@MainActor final class HometownStore: ObservableObject {
    private(set) var owner: String?
    private(set) var countries: [String] = []
    @Published private(set) var value: MemoryHometown?
    private enum ReadState { case idle, refreshing, failed }
    @Published private var readState = ReadState.idle
    @Published private(set) var saving = false
    private var generation = 0

    // Opening the editor suspends dashboard reads. Keep the last city visible
    // during a refresh, but don't seed a draft from a stale suggestion.
    var canEdit: Bool { value != nil && readState == .idle && !saving }
    var failed: Bool { readState == .failed }

    func reset() {
        generation &+= 1
        owner = nil
        countries = []
        value = nil
        readState = .idle
        saving = false
    }

    private func current(_ owner: String, _ request: Int) -> Bool {
        !Task.isCancelled && request == generation && AccountScope.current == owner &&
            SupabaseAuth.shared.userID == owner && !SyncService.hasPendingDisconnect(owner: owner)
    }

    func refresh(owner: String) async {
        guard current(owner, generation) else { return }
        if self.owner != owner { reset() }
        guard !saving else { return }
        self.owner = owner
        generation &+= 1
        let request = generation
        readState = .refreshing
        defer {
            if request == generation && readState == .refreshing { readState = .idle }
        }
        do {
            let rows = try await PostgREST.callFunction("memory_hometown", expectedOwner: owner)
            guard current(owner, request) else { return }
            let result = try MemoryHometown(rows: rows)
            guard let body = rows.first?["payload"] as? [String: Any],
                  let codes = body["countries"] as? [String], !codes.isEmpty,
                  result.place.map({ codes.contains($0.country) }) ?? true
            else { throw URLError(.badServerResponse) }
            countries = codes
            value = result
        } catch {
            if current(owner, request) { readState = .failed }
        }
    }

    /// A clear is explicit. An unavailable server never counts as an empty hometown.
    func save(_ place: MemoryHometown.Place?, owner: String) async throws {
        guard self.owner == owner, value != nil, !saving, current(owner, generation)
        else { throw CancellationError() }
        if let place, !countries.contains(place.country) { throw MemoryHometown.ValidationError.invalidCountry }
        generation &+= 1
        let request = generation
        saving = true
        readState = .idle
        defer { if generation == request { saving = false } }
        let arguments: [String: Any] = [
            "p_city": place?.city as Any? ?? NSNull(),
            "p_country": place?.country as Any? ?? NSNull()
        ]
        let rows = try await PostgREST.callFunction("save_memory_hometown", arguments: arguments, expectedOwner: owner)
        guard current(owner, request) else { throw CancellationError() }
        let result = try MemoryHometown(rows: rows)
        guard result.place == place, result.source == (place == nil ? .cleared : .user)
        else { throw URLError(.badServerResponse) }
        value = result
    }
}
