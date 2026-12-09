import Foundation

/// One branch of the profile tree: a facet of the user's digital footprint.
///
/// `rawValue` is the invasiveness order, lowest first — asking what someone
/// listens to is the smallest thing we can ask for, so music is case zero.
///
/// **It is no longer the unlock order, and the two must not be confused.**
/// `allCases` is given explicitly below and the raw values stay where they are,
/// because `TreeSkeleton` derives each branch's attachment height from
/// `rawValue`. Anything asking "in what order does the user meet these?" reads
/// `allCases`; only the drawing reads `rawValue`. `TreeState.connectedModalities`
/// got this wrong for one build and sent music to the top of the stack the
/// moment it was connected.
///
/// Four, against an illustration with four stages — bare soil plus one per
/// connected modality — so the fourth does not grow the plant again. It lights
/// the badge on the bough instead, the shoot that was already drawn with a bud
/// at its tip and had no app behind it. A modality with no distiller behind it
/// yet is still declared here — the user should be able to see what is coming —
/// and `isAvailable` is what says whether it can actually be connected.
enum Modality: Int, CaseIterable, Identifiable, Hashable {
    case music
    case media
    case lifestyle
    case plans
    /// Games (Apple Games, Steam later) and pets (PetSmart, Chewy later). After
    /// the four so no existing raw value moves. **Not offered yet** — no
    /// integration exists — so they reach nobody's plant except through the
    /// `-stage 5` preview, which is how the sapling and its two badges are seen.
    case games
    case pets

    var id: Int { rawValue }

    /// **The unlock sequence, and it is deliberately not the declaration order.**
    ///
    /// `allCases` is what every part of the app reads as "the order these are
    /// connected in" — `TreeState.nextModality`, `shootModality`, the preview
    /// stepper — so giving it explicitly moves the sequence in one place.
    ///
    /// The declaration order and the raw values stay where they are, and that is
    /// the point rather than laziness. `TreeSkeleton` derives a branch's
    /// attachment height from `modality.rawValue`, so renumbering the cases would
    /// move the branches — and the plant is supposed to look exactly as it did.
    /// Reordering the *sequence* changes which badge stands for what; reordering
    /// the *cases* would change the drawing.
    static let allCases: [Modality] = [.plans, .media, .music, .lifestyle, .games, .pets]

    /// The modalities actually put in front of somebody, in order.
    ///
    /// **`allCases` is still every modality, and that is the point of having
    /// two.** A branch that has been connected must keep resolving — its
    /// records need an owner (`owning(source:)`), its metrics need a slot
    /// (`TreeMetrics`), and the branch it already grew has to keep drawing.
    /// What `offered` decides is narrower: what gets asked for next.
    ///
    /// Anything answering "what am I offered, and in what order?" reads this;
    /// anything answering "what modalities exist?" reads `allCases`. Confusing
    /// them is how a hidden modality either reappears as a prompt or takes a
    /// connected user's branch away.
    static let offered: [Modality] = allCases.filter(\.isOffered)

    /// Whether this modality can be offered at all.
    ///
    /// **Everything is offered, and the hook is kept for the shape of the
    /// problem rather than for a current user.** Archiving normally happens in
    /// `sources` below — take a source out and it is never drawn, never
    /// connected, never distilled. That is the wrong lever when *every* source
    /// in a modality is gone, because the branch survives as a prompt for
    /// something with nothing behind it, and this is where that is answered.
    ///
    /// Media was archived here for build 25 and un-archived on 2026-08-07. The
    /// argument for hiding it was that YouTube's removal left Apple Podcasts
    /// alone standing for a whole branch; the argument against, which won, is
    /// that Podcasts is a live source and a branch with one source is still a
    /// branch. **Note what it costs**: the unresolved question on Podcasts is
    /// whether Apple auto-downloads episodes of followed shows, and if it does
    /// not, this branch is empty for nearly everybody who taps it.
    ///
    /// A hidden modality's shoot is drawn either way — it always had a bud at
    /// its tip and no app behind it — so hiding one takes the badge and leaves
    /// the stem, which reads as the drawing breaking rather than as growth
    /// being withheld.
    var isOffered: Bool {
        // Games and pets exist for the drawing — the sapling and its badges —
        // and are asked for by nobody until their integrations do.
        switch self {
        case .games, .pets: return false
        default: return true
        }
    }

    /// `DistilledRecord.source` values that feed this branch. Empty means the
    /// modality is declared for the shape of the tree but has no distiller yet.
    /// Whether a refused permission for this source is fixed in the Health app
    /// rather than in Settings.
    ///
    /// Health is the one permission not reachable from Written's own Settings
    /// page — it lives under Privacy & Security, or in Health under Profile ›
    /// Apps. Every other source's switch is on the app's page.
    var opensHealthApp: Bool { sources.contains("health") }

    /// Which sources each modality offers.
    ///
    /// **This array is the archive switch, and that is deliberate.** A source
    /// missing here is never drawn in `SourcePickerSheet`, never connected,
    /// never distilled and never synced — so taking one out is one line, and
    /// putting it back is one line, while its distiller, its OAuth provider and
    /// every read path that understands its rows stay compiled and correct.
    /// Deleting those instead would make restoring the source a rewrite.
    ///
    /// **`grep -rn "ARCHIVED-"` finds everything held back for the App Store
    /// build.** Two sources are, and for unrelated reasons:
    ///
    /// - **Spotify** — its Developer Terms forbid storing Spotify Content in a
    ///   third-party database, so it is the one source whose rows could never
    ///   be restored to a new device, and it cannot leave development mode
    ///   anyway (five testers; extended quota needs 250,000 monthly actives).
    ///   It was here for the data-collection beta only.
    /// - **YouTube** — needs Google OAuth verification and a quota extension,
    ///   which are weeks of review this build is not waiting for. Nothing about
    ///   the integration is wrong; see `CLAUDE.md` for the compliance work,
    ///   which stands and is what makes it liftable in one line.
    ///
    /// **The share sheet and the embedded player are not affected.** Those use
    /// public URLs and the IFrame player, never the Data API and never OAuth,
    /// so they need no verification and stay exactly as they are.
    var sources: [String] {
        switch self {
        // Order matters: this array drives the rows in `SourcePickerSheet` and
        // the marks in the "Connected to …" bars.
        //
        // Apple Music first: it is the one the product depends on, and the
        // picker draws these in order.
        // ARCHIVED-SPOTIFY — **lifted for the data-collection prototype.**
        // Spotify is offered alongside Apple Music so test users' listening can
        // be inspected together, and comes out again before the real launch.
        //
        // **It took two edits, not one**, and the second is the one to
        // remember when this is archived again: `AppShell` ran
        // `purgeArchivedSources()` on every launch, which deleted Spotify rows
        // locally *and* called `deleteSource` on the server. With the source
        // live that wiped the rows the moment they were distilled. That task is
        // suspended; restoring the archive means restoring it too.
        // Archived again for the App Store submission (2026-11-05): development
        // mode caps Spotify at five users, so a reviewer cannot connect it.
        // **The `.music` case is the Interests branch now** (owner, 2026-11-29:
        // "move apple music to media, and change music to interests, put
        // reddit, quora and x in interests"). The case keeps its name, as
        // `.plans` keeps its for "Events": renaming it would touch every switch
        // and stored raw value for a word nobody sees. Apple Music and its
        // device library moved to Media; Spotify, archived, would go with them.
        // The read-only X API pilot is visible only when its native client is configured.
        // ARCHIVED-QUORA: paused until the connector is reliable.
        // ARCHIVED-REDDIT: paused pending Reddit's access decision.
        case .music:
            return ["duolingo"] + (AppConfig.xReplayEnabled ? ["twitter"] : [])
        // **YouTube is back in every build (2026-11-26)**: Google verified the
        // OAuth consent screen for `youtube.readonly` and
        // `calendar.events.owned.readonly`, so the 100-account Testing
        // allowlist — the reason it was archived, since an off-list reviewer
        // got a 403 after a *successful* login — no longer applies. See
        // `docs/GOOGLE-VERIFICATION.md`. Changing the scopes or the consent
        // screen needs a new verification request.
        //
        // Apple Podcasts is the **second source not in `written_api.xlsx`**,
        // after Apple Calendar — a podcast is hours of attention given to one
        // show over weeks, which is a stronger claim about a person than a
        // follow costs.
        // Netflix and Crunchyroll (owner, 2026-11-28): signed in on their own
        // pages with a login kept on the phone — see `StreamingConnector`.
        // Apple TV is deliberately absent: no API reaches its history, and the
        // only route is an Apple ID password in a web view (owner, 2026-11-28).
        case .media: return ["apple_music" /* , "spotify" */, "apple_podcasts", "youtube", "netflix", "crunchyroll", "disney_plus", "hulu", "prime_video", "hbo_max"]
        // Not in `written_api.xlsx` — the first source that isn't. A calendar
        // is where a bought ticket lands by itself: Eventbrite, Ticketmaster
        // and Dice all write the booking straight in, so an event someone paid
        // to attend arrives without them doing anything. See `CalendarDistiller`.
        // **Google Calendar is back in every build (2026-11-26)**, verified with
        // YouTube — see `.media` above. It was archived for the same reason.
        //
        // **Apple Calendar first, Google Calendar beside it.** A Google account
        // added in iOS Settings already delivers its events through EventKit,
        // so someone with both connected collects each event twice; that is
        // deduped where it is shown (`ListeningHighlights.personalEvents`, by
        // title and start) and the row is offered either way — see
        // `SourceAvailability`.
        // **Outlook last, and its whole audience is the person EventKit
        // cannot reach.** That is narrower than it looks and was measured
        // rather than assumed: an Outlook.com or Microsoft 365 account added
        // in iOS Settings arrives through EventKit as `EKSourceType.exchange`,
        // and `CalendarDistiller` already collects it — 16 such events on a
        // real device on 2026-08-13, which Graph would have fetched again.
        // So this row is for somebody who uses the Outlook app and has never
        // added the account to their phone, for whom the alternative is a trip
        // to Settings → Apps → Calendar → Accounts.
        //
        // It was archived for a day: Microsoft requires an Entra tenant to
        // register an application and a personal Microsoft account can no
        // longer create one, so there was no client id to be had. An Azure
        // free account provisions a directory as part of its sign-up, which is
        // the one route left, and `AppConfig.microsoftClientID` came from it.
        // `AppConfig.isMicrosoftConfigured` still gates the row, so a build
        // whose id is a placeholder hides it rather than offering a sign-in
        // that cannot work.
        //
        // **Its rows will duplicate the Exchange events EventKit already
        // returns**, for anyone who has both. Deduped where it is shown, by
        // title and start, in `ListeningHighlights.personalEvents`; not deduped
        // in the vault, which is the known gap Google Calendar already has.
        case .plans: return ["apple_calendar", "google_calendar", "outlook_calendar"]
        // Apple Photos beside Health (owner, 2026-11-28): read on the phone,
        // summaries only — see `PhotosDistiller`.
        // ARCHIVED-SAFARI (owner, 2026-11-28: "hide safari for now"): not one
        // tap. BrowserKit's transfer is refused to non-browser apps
        // (browserkitd rejects the connection without the web-browser
        // entitlement) and the export file is ~five taps. `"safari"` comes
        // back here; its policy entry comes back with it.
        case .lifestyle: return ["health", "photos", "amazon"]
        // Steam first (owner, 2026-11-28): iOS cannot list installed apps,
        // so "Apple Games" has nothing to read; Steam's Web API has the whole
        // library. Pets has no integration yet: PetSmart / Chewy.
        // Twitch beside Steam (owner, 2026-11-28): followed channels and the
        // games they stream, through Twitch's own consent screen.
        // ARCHIVED-APPSTORE (owner, 2026-11-28: "hide the appstore for now,
        // since it's so unreliable"): `"app_store"` comes back here, and
        // `tools/app_store_probes.py` re-writes `LSApplicationQueriesSchemes`,
        // which was emptied so the shipped app declares no unused schemes.
        // ARCHIVED-XBOX: paused pending a documented full play history API.
        // ARCHIVED-PLAYSTATION: paused pending a documented full play history API.
        case .games: return ["steam", "twitch"]
        // Chewy and PetSmart (owner, 2026-11-28): signed in on their own pages
        // with the login kept on the phone, like Netflix — pets and products,
        // never payment, address or pharmacy details.
        case .pets: return ["chewy", "petsmart", "petco"]
        }
    }

    /// The apps a branch with no integration yet is waiting for, by name, so
    /// its card can open onto "coming soon" rather than onto a sheet that says
    /// nothing can be connected — which is true of the device and false of the
    /// plan. Names, not source codes: none of these is a source until it ships.
    var plannedApps: [String] {
        switch self {
        // Steam is live; nothing else for games is planned yet.
        case .games: return []
        case .pets: return []
        default: return []
        }
    }

    var label: String {
        switch self {
        case .music: return "Interests"
        case .media: return "Media"
        case .lifestyle: return "Lifestyle"
        // The case stays `.plans` and the label says "Events". Renaming the case
        // would touch every switch over `Modality` and every persisted raw value
        // for a word nobody sees — `label` is the only thing a user reads.
        case .plans: return "Events"
        case .games: return "Games"
        case .pets: return "Pets"
        }
    }

    var systemImage: String {
        switch self {
        case .music: return "lightbulb"
        case .media: return "play.rectangle"
        case .lifestyle: return "heart"
        case .plans: return "calendar"
        case .games: return "gamecontroller"
        case .pets: return "pawprint"
        }
    }

    /// False for modalities that exist in the metaphor but can't be connected
    /// yet. They are still offered — the bar appears in its turn — with the
    /// button disabled, rather than the flow simply ending.
    var isAvailable: Bool { !sources.isEmpty }

    /// Human-readable list of the apps behind this branch, for the prompt card.
    var sourceLabels: [String] {
        sources.map(Modality.displayName(forSource:))
    }

    /// Sources whose *records* belong to this branch, which is not the same
    /// question as which sources a person can connect.
    ///
    /// `sources` drives the picker: one row each, one tap each. `music_library`
    /// has no row — it rides the Apple Music connect, because MusicKit and
    /// MediaPlayer share the "Media & Apple Music" grant and offering the device
    /// library as a separate button would be a second tap for a permission
    /// already given. But its rows are still music, and everything that asks
    /// "is this a music record" — the artist ban, the ranking, the fixtures —
    /// has to say yes.
    ///
    /// Splitting the two is what stops a striking-off from missing half the
    /// library: `applyingBans` read `sources` and would have left a banned
    /// artist's locally-held songs untouched.
    var recordSources: [String] {
        switch self {
        // The device library follows Apple Music into Media.
        case .media: return sources + ["music_library"]
        default: return sources
        }
    }

    /// Which branch a source feeds. `nil` for a source no modality claims.
    static func owning(source: String) -> Modality? {
        allCases.first { $0.recordSources.contains(source) }
    }

    static func displayName(forSource source: String) -> String {
        switch source {
        case "youtube": return "YouTube"
        case "apple_music": return "Apple Music"
        case "apple_podcasts": return "Apple Podcasts"
        case "spotify": return "Spotify"
        case "health": return "Apple Health"
        case "apple_calendar": return "Apple Calendar"
        case "google_calendar": return "Google Calendar"
        case "outlook_calendar": return "Outlook Calendar"
        case "steam": return "Steam"
        case "twitch": return "Twitch"
        case "xbox": return "Xbox"
        case "playstation": return "PlayStation"
        case "app_store": return "App Store"
        case "photos": return "Apple Photos"
        case "amazon": return "Amazon"
        case "safari": return "Safari"
        case "netflix": return "Netflix"
        case "crunchyroll": return "Crunchyroll"
        case "chewy": return "Chewy"
        case "petsmart": return "PetSmart"
        case "petco": return "Petco"
        case "reddit": return "Reddit"
        case "duolingo": return "Duolingo"
        case "twitter": return "X"
        case "quora": return "Quora"
        case "disney_plus": return "Disney+"
        case "hulu": return "Hulu"
        case "prime_video": return "Prime Video"
        case "hbo_max": return "HBO Max"
        default: return source
        }
    }

    /// The mark shown for a connected app, once its modality's bar says so.
    static func icon(forSource source: String) -> String {
        switch source {
        case "youtube": return "play.rectangle.fill"
        case "apple_music": return "music.note"
        case "apple_podcasts": return "mic.fill"
        case "spotify": return "waveform"
        case "health": return "heart.fill"
        case "apple_calendar": return "calendar"
        case "google_calendar": return "calendar.badge.clock"
        case "outlook_calendar": return "calendar.badge.plus"
        case "steam": return "gamecontroller.fill"
        case "twitch": return "tv.and.mediabox"
        case "xbox": return "xbox.logo"
        case "playstation": return "playstation.logo"
        case "app_store": return "app.badge"
        case "photos": return "photo.on.rectangle"
        case "amazon": return "cart"
        case "safari": return "safari"
        case "netflix": return "tv.fill"
        case "crunchyroll": return "play.tv.fill"
        case "chewy": return "pawprint.fill"
        case "petsmart": return "cart.fill"
        case "petco": return "cart.fill"
        case "reddit": return "bubble.left.and.bubble.right"
        case "duolingo": return "character.book.closed"
        case "twitter": return "bird"
        case "quora": return "questionmark.bubble"
        case "disney_plus": return "play.tv"
        case "hulu": return "play.tv"
        case "prime_video": return "play.tv"
        case "hbo_max": return "play.tv"
        default: return "app"
        }
    }
}
