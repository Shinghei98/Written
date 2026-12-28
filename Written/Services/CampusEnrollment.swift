#if WRITTEN_CAMPUS_STUDENT || (DEBUG && WRITTEN_STAGING)
import Foundation

#if !WRITTEN_STAGING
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

#endif

/// Notices cover one explicit connection on the account that opened Grow.
/// The photos and Personality sheets have their own final save controls.
/// A restored source can be described during review without being offered.
struct CampusConnectionReview {
    let owner: String
    let source: String
    let records: String

    static let details = [
        "apple_music": "Music, playlists, ratings, recommendations and recent listening, including songs and play counts from your device library.",
        "music_library": "Songs, artists, genres and play counts from your device library.",
        "apple_podcasts": "Shows and episodes in the media library on this device.",
        "youtube": "Channel subscriptions, liked videos, playlists and their contents, including titles and channel names.",
        "crunchyroll": "Viewing history for your chosen profile, including titles and watch dates when available.",
        "prime_video": "Viewing activity, titles and lists from your Prime Video profile. This may use your Amazon sign-in.",
        "apple_calendar": "Calendar events, including synced calendars, titles, dates, locations, notes, links and organizers. These may include other people’s information.",
        "google_calendar": "Calendar names and events, including titles, dates, locations, organizers and links. These may include other people’s information.",
        "outlook_calendar": "Calendar names, event titles and times, categories, availability, privacy and recurrence settings.",
        "amazon": "Order history, including products, links and purchase dates when available.",
        "duolingo": "Public profile, username, bio, courses, progress, achievements and activity streaks.",
        "steam": "Public profile, Steam ID, games you own or recently played, and playtime.",
        "twitch": "Profile, followed channels, follow dates and information about their streams.",
        "chewy": "Saved pet profiles, including available pet photos, names, breeds, birthdays and weights, and products you’ve bought.",
        "petco": "Saved pet details and purchase history, including product names and links.",
        "netflix": "Saved viewing history from an earlier connection.",
        "petsmart": "Saved pet profiles and purchase history from an earlier connection.",
        "twitter": "Previously imported follows, liked posts, bookmarks, posts and replies.",
        "chatgpt": "Your pasted reply, including any writing guide you kept.",
        "photos": "Your selected photos and available dates, favorites, image details and place labels."
    ]

    init?(source: String, owner: String) {
        guard UUID(uuidString: owner) != nil, let records = Self.details[source],
              !["music_library", "chatgpt", "photos", "netflix", "petsmart", "twitter"].contains(source)
        else { return nil }
        self.owner = owner
        self.source = source
        self.records = records
    }

    var savesLogin: Bool {
        ["amazon", "prime_video", "crunchyroll", "chewy", "petco"].contains(source)
    }

    func canConnect(currentOwner: String, available: [String]) -> Bool {
        owner == currentOwner && available.contains(source)
    }
}

#endif

#if WRITTEN_CAMPUS_STUDENT && !WRITTEN_STAGING
/// A frozen list approved in Written. Additional PhotoKit access, new photos
/// and older full-library imports must never enlarge an approved selection.
struct CampusPhotos {
    static let limit = 25
    static let jpegLimit = 1_000_000
    let identifiers: [String]
    #if WRITTEN_CAMPUS_ANCHORS
    private(set) var allowsUpload = true
    #endif

    init?(_ identifiers: [String]) {
        self.init(approved: identifiers, maximum: Self.limit)
    }

    private init?(approved identifiers: [String], maximum: Int) {
        guard (1...maximum).contains(identifiers.count),
              identifiers.allSatisfy({ !$0.isEmpty }), Set(identifiers).count == identifiers.count else { return nil }
        self.identifiers = identifiers
    }

    #if WRITTEN_CAMPUS_ANCHORS
    // Global admission caps an import at 402 calls and 4 GiB. Three
    // non-image calls leave 399 batches of up to 25 images each.
    static let backgroundLimit = (402 - 3) * 25
    static let reviewJPEGLimit = 400_000
    // Only the explicitly approved JPEG queue is persisted. The broader
    // randomized on-device review lives with the in-memory question offer.
    var uploadIdentifiers: [String] {
        allowsUpload ? Array(identifiers.prefix(Self.backgroundLimit)) : []
    }

    func withUploads() -> CampusPhotos {
        var copy = self
        copy.allowsUpload = true
        return copy
    }

    struct Draw {
        let selection: CampusPhotos
        var available: Int { selection.identifiers.count }

        init?<R: RandomNumberGenerator>(_ visible: [String], using random: inout R) {
            guard !visible.isEmpty,
                  var shuffled = CampusPhotos(approved: CampusPhotoPass.shuffled(visible, using: &random),
                                              maximum: visible.count) else { return nil }
            shuffled.allowsUpload = false
            selection = shuffled
        }
    }
    #endif

    private static func key(_ owner: String) -> String { "written.selectedPhotos.v1.\(owner)" }

    func save(owner: String, generation: String) {
        #if WRITTEN_CAMPUS_ANCHORS
        let ids = uploadIdentifiers
        guard !ids.isEmpty else { Self.forget(owner: owner); return }
        let record: [String: Any] = ["generation": generation, "ids": ids, "approvedCount": ids.count]
        #else
        let record: [String: Any] = ["generation": generation, "ids": identifiers]
        #endif
        UserDefaults.standard.set(record, forKey: Self.key(owner))
    }

    static func load(owner: String, generation: String?) -> Self? {
        guard let generation, generation.hasPrefix("selected-v1:"),
              let stored = UserDefaults.standard.dictionary(forKey: key(owner)),
              stored["generation"] as? String == generation,
              let identifiers = stored["ids"] as? [String] else { return nil }
        #if WRITTEN_CAMPUS_ANCHORS
        if let count = stored["approvedCount"] as? Int {
            guard identifiers.count == count else { return nil }
            return Self(approved: identifiers, maximum: Self.backgroundLimit)
        }
        #endif
        return Self(identifiers) // Older selections retain the 25-image ceiling.
    }

    static func forget(owner: String) { UserDefaults.standard.removeObject(forKey: key(owner)) }
}
#endif
