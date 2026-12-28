import CoreLocation
import Foundation
import SwiftUI
import UIKit

@MainActor
final class DistillViewModel: ObservableObject {

    @Published var youtubeStatus: SourceStatus = .idle
    @Published var appleMusicStatus: SourceStatus = .idle
    @Published var podcastStatus: SourceStatus = .idle
    @Published var healthStatus: SourceStatus = .idle
    @Published var calendarStatus: SourceStatus = .idle
    @Published var googleCalendarStatus: SourceStatus = .idle
    @Published var outlookCalendarStatus: SourceStatus = .idle
    /// Beta only; removed before the App Store build. See `Modality.sources`.
    @Published var spotifyStatus: SourceStatus = .idle
    @Published var steamStatus: SourceStatus = .idle
    @Published var twitchStatus: SourceStatus = .idle
    @Published var appStoreStatus: SourceStatus = .idle
    @Published var safariStatus: SourceStatus = .idle
    @Published var amazonStatus: SourceStatus = .idle
    @Published var orderImportSheet: OrderHistorySource?
    @Published private(set) var orderImportProgress: OrderImportProgress?
    @Published private var orderArchives: [OrderHistorySource: RawArchive.OrderArchiveStatus] = [:]
    @Published private(set) var activeOrderSource: OrderHistorySource?

    /// Restored archives update connection status. Only this session's import can show a receipt.
    var currentOrderArchive: RawArchive.OrderArchiveStatus? {
        guard let source = activeOrderSource, let run = orderImportRun,
              let archive = orderArchives[source], archive.isForRun(run, source: source) else { return nil }
        return archive
    }

    struct OrderImportProgress {
        enum Phase {
            case reading, preparing, interrupted(String)
        }

        var phase: Phase = .reading
        var count = 0
        var petCount = 0
        var recentPurchases: [AmazonOrderSnapshot.Purchase] = []
    }
    @Published var petcoStatus: SourceStatus = .idle
    @Published var disneyPlusStatus: SourceStatus = .idle
    @Published var huluStatus: SourceStatus = .idle
    @Published var primeVideoStatus: SourceStatus = .idle
    @Published var hboMaxStatus: SourceStatus = .idle
    @Published var twitterStatus: SourceStatus = .idle
    @Published var showsXActions = false
    @Published var activityExportSource: ActivityExportSource?
    @Published private(set) var xArchiveAccount: String?
    @Published var duolingoStatus: SourceStatus = .idle
    @Published var photosStatus: SourceStatus = .idle
    #if WRITTEN_CAMPUS_STUDENT
    @Published var showsCampusPhotos = false
    #endif
    private var photoAnalysisTask: Task<Void, Never>?
    private var photoSummaryUpload: Task<Void, Never>?
    @Published var crunchyrollStatus: SourceStatus = .idle
    @Published var chewyStatus: SourceStatus = .idle
    @Published var petsmartStatus: SourceStatus = .idle
    @Published private(set) var records: [DistilledRecord] = []

    @Published var isExporterPresented = false
    @Published var exportDocument: DataArchiveDocument?
    /// What the last assembled bundle held, so the confirmation can say it.
    private var exportedArchiveCount = 0
    private var exportedRecordCount = 0
    @Published var exportResultMessage: String?

    /// What the tree is grown from. Recomputed whenever records change, never
    /// per frame.
    @Published private(set) var treeState: TreeState = .empty
    @Published private(set) var personality: PersonalityAnalysis? = PersonalityAnalysis.cached()?.restored
    private var personalityRevision: UInt = 0
    // A cancelled attempt may unwind after its replacement has already started.
    @Published private var storyWork: [UUID: (owner: String, importID: UUID)] = [:]
    @Published private var storyCheckpoint = StoryCheckpoint.cached()
    #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
    @Published private var profileImports = PersonalityImportWindow()
    #if WRITTEN_CAMPUS_PROFILE
    @Published private(set) var campusProfile = CampusProfile()
    #if WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS
    @Published private(set) var campusAnchors = CampusAnchorQueue()

    func dismissAnchor(_ offer: CampusAnchor) {
        campusAnchors.dismiss(offer)
    }
    #endif
    #endif
    #endif
    @Published private(set) var skeleton = TreeSkeleton.make(from: .empty, seed: DistillViewModel.treeSeed)

    /// What the dashboard shows, on the same terms as `treeState`: derived once
    /// per distillation rather than per frame. A SwiftUI body runs on any state
    /// change — an image finishing, a scroll, an animation tick — and ranking a
    /// thousand records inside one is how a screen goes sticky.
    @Published private(set) var musicArtists: [MusicHighlights.Artist] = []
    /// The three cards added alongside Media's channels. Derived on the same
    /// terms as everything above: once when the records change, never in a body.
    @Published private(set) var podcastShows: [ListeningHighlights.Show] = []
    /// **The events, not the shape.** The card printed readings — how many were
    /// arranged, how many booked, the busiest day — and a person does not
    /// recognise their own year in a count. They recognise "Chichen Itza Premier
    /// Tour" and "Flight to Los Angeles". One row per distinct title, since a
    /// calendar is mostly repetition and fifty copies of "Gym" would bury the
    /// three things worth reading.
    @Published private(set) var events: [ListeningHighlights.Event] = []
    @Published private(set) var chronotype: LifestyleHighlights.Chronotype?
    @Published private(set) var hourlyActivity: [Double] = []
    @Published private(set) var sports: [LifestyleHighlights.Sport] = []
    @Published private(set) var averageDailySteps: Int?

    /// Who the profile belongs to: age and sex from Health, district and city
    /// from one location fix.
    @Published private(set) var identity = IdentitySummary()

    /// Why the last biographics edit didn't take, or `nil` if it did.
    ///
    /// The rows that own a column on `public.users` — name, age, gender,
    /// location — write the server first and the device only if it accepted, so
    /// that nothing is ever shown that Postgres never heard of. The cost of that
    /// trade was that a refusal looked *exactly* like the confirm button not
    /// working: the sheet closed, the row stayed empty, and nothing said why.
    /// Somebody hit it during onboarding and had no way to tell a rejected write
    /// from a broken button.
    ///
    /// So the trade keeps its good half and loses its bad one. The value still
    /// doesn't appear until the server has it; the *reason* it didn't appear now
    /// does. `SyncService.lastError` was already recorded for exactly this and
    /// simply never read — see the known gap in CLAUDE.md.
    ///
    /// **Named for the failure, not for the row.** It began as the biographics
    /// rows' banner and now carries the photographs' too, because they are the
    /// same event: something the user changed did not reach the server, and one
    /// banner in one place beats a second that can disagree with it.
    @Published var saveError: String?

    /// Why the last distillation did not reach Postgres, or nil if it did.
    ///
    /// **Deliberately not `saveError`.** That one is drawn by `AppShell` over
    /// every tab, and this must not interrupt the garden: the records are on
    /// the device, the plant has already grown, and a banner over it would
    /// report a working distillation as a failure. What was wrong was never
    /// that this went undrawn — it is that it went *unrecorded*, so a table
    /// emptier than expected had nothing to say for itself.
    ///
    /// A `nil` here means the last run landed. It is set on every run rather
    /// than only on failure, so a success clears the previous run's reason.
    @Published private(set) var syncFailure: String?

    /// Keep new imports paused across a lost response or an interrupted local purge.
    @Published private(set) var disconnectRequestRunning = false
    var isDisconnectingAll: Bool {
        disconnectRequestRunning || (disconnectAllError != nil && SyncService.hasPendingDisconnect(owner: AccountScope.current))
    }
    @Published private(set) var disconnectAllError: String?

    /// Bumped when a disconnect has finished retiring the server's claims.
    ///
    /// **A counter rather than a flag, because the event is the signal.** A
    /// `Bool` would have to be set and then unset by whoever read it, which is
    /// two writers for one fact and the shape that makes a second disconnect
    /// silently do nothing. Memories holds its own copy of the assertions and
    /// cannot see this view model's records, so it has to be told the ground
    /// moved rather than left to notice on the next appearance.
    @Published private(set) var distillationCleared: UInt = 0

    /// The example match on the profile screen. Derived from `identity` and the
    /// records together, so it is recomputed alongside everything else rather
    /// than being built in the view — a `body` that ranks songs would rebuild
    /// the ranking on every scroll tick.
    @Published private(set) var exampleProfile = ExampleProfile.make(
        identity: IdentitySummary(),
        records: [],
        interests: DatingPreferencesStore.saved?.genders ?? []
    )

    /// The chorus `LyricsService` found for the current top song, once it has.
    /// Held here rather than inside `ExampleProfile` so that stays a pure value
    /// built from records alone.
    private var fetchedHook: String?
    /// What `fetchedHook` belongs to, so a re-distill that changes the top song
    /// doesn't caption the new song with the old song's chorus.
    private var fetchedHookSong: MusicHighlights.Song?

    private let location = LocationDistiller()
    @Published private var isLocating = false
    // No restored profile yet (or a failed restore) is not an empty profile.
    private var firstLocationOwner: String?
    @Published private(set) var lastCollectedAt: Date?
    /// Sources that actually returned records, for `connectedSources(for:)`.
    private var returnedSources: Set<String> = []

    /// What the user has struck off. Published so the dashboard can redraw the
    /// moment something is removed.
    @Published private(set) var bans = BanList.load()

    private let googleOAuth = OAuthPKCEService(provider: .google)
    /// **A second service on the same Google client**, because the scopes and
    /// therefore the grants are different. Its refresh token is filed under a
    /// key derived from the provider's name, so the two cannot overwrite each
    /// other — see `OAuthProvider.googleCalendar`.
    private let googleCalendarOAuth = OAuthPKCEService(provider: .googleCalendar)
    private let outlookCalendarOAuth = OAuthPKCEService(provider: .outlookCalendar)
    // Used to clear credentials stored by earlier builds.
    private let xboxOAuth = OAuthPKCEService(provider: .xbox)
    private let spotifyOAuth = OAuthPKCEService(provider: .spotify)
    private let xOAuth = OAuthPKCEService(provider: .x)
    private var orderImportTask: Task<Void, Never>?
    private var orderAuthenticated = false
    private var orderImportRun: UUID?
    private var sourceTasks: [String: Task<Void, Never>] = [:]
    private var uploadTasks: [UUID: Task<Void, Never>] = [:]
#if DEBUG
    private var disneyDesktopTask: Task<Void, Never>?
    @Published var disneyDesktopBrowser: DisneyDesktopBrowserModel?
#endif

    init() {
        // The last snapshot, before anything draws. A connection is a durable
        // fact — "has been connected", not "is listening" — so the tree and the
        // connected bars have to be right on the first frame rather than
        // appearing a beat later or, as they used to, not at all.
        records = RecordStore.load()
        if !isHydrating { firstLocationOwner = AccountScope.current }
        if SyncService.hasPendingDisconnect(owner: AccountScope.current) {
            // The server may already have committed. Retry its original receipt
            // before showing a cached garden or restarting any old uploads.
            records.removeAll { $0.source != "user" }
            personality = nil
            storyCheckpoint = nil
            recomputeDerived()
            isHydrating = false
            disconnectAll()
            return
        }
        // Keep the cached figures as a fallback for accounts without saved activity rows.
        if let cached = LifestyleStore.load() {
            chronotype = cached.chronotype
            hourlyActivity = cached.hourlyActivity
            sports = cached.sports.filter { !bans.contains(.sport, $0.name) }
            averageDailySteps = cached.averageDailySteps
            knownConnections.insert("health")
        }
        // And every other source's connections, for the same reason Health
        // needed its own file: a source that returned nothing leaves nothing in
        // `records` to be inferred from, so without this it reads as never
        // connected until the server answers — and not at all offline.
        knownConnections.formUnion(ConnectionStore.load())
        if !records.isEmpty || !knownConnections.isEmpty || chronotype != nil || personality != nil { recomputeDerived() }

        // Then reconcile with the server, which is the actual record. The cache
        // above is what makes the first frame right; this is what makes a
        // reinstall or a new phone show the same garden as the old one, which
        // nothing did before — sync only ever pushed.
        restoreFromServer()

#if DEBUG
        // `-stage 3` on the launch line seeds the plant, so a stage can be
        // looked at without patching the source and rebuilding. See `DebugLaunch`.
        // After the load above, so a forced stage still wins.
        if let stage = DebugLaunch.forcedStage { applyPreview(connected: stage) }
#endif
    }

    var hasRecords: Bool { !records.isEmpty }

    /// Which sources are running, rather than whether any is.
    ///
    /// **A boolean cannot say "a different one started".** The watering can is
    /// driven by `onChange`, and `isDistilling` stays `true` from the first
    /// source's start to the last one's finish — so connecting Outlook while a
    /// calendar was still going changed nothing to observe, and the can never
    /// appeared. Reported as no animation when distilling several apps one
    /// after another, which is exactly the case where the boolean is already
    /// true when the next run begins.
    ///
    /// A set changes when a source is added *or* removed, so the view can tell
    /// a new run starting from an old one ending and only restart for the
    /// former.
    var runningSources: Set<String> {
        var running: Set<String> = []
        for source in ["youtube", "apple_music", "health", "apple_podcasts",
                       "apple_calendar", "google_calendar", "outlook_calendar",
                       "spotify", "steam", "photos", "crunchyroll", "chewy", "petsmart", "twitch", "app_store", "safari", "amazon", "petco", "disney_plus", "hulu", "prime_video", "hbo_max", "twitter", "duolingo"]
            where status(for: source).isRunning {
            running.insert(source)
        }
        return running
    }

    var isDistilling: Bool { !runningSources.isEmpty }

    /// A cancelled connector can finish long after its successor has started.
    /// Only the current task may release that connector's slot.
    private func runImport(_ source: String, operation: @escaping @MainActor () async -> Void) {
        sourceTasks[source]?.cancel()
        // Scheduled refreshes run silently, without entering .running.
        let connecting = status(for: source).isRunning
        let owner = AccountScope.current
        sourceTasks[source] = Task {
            guard !Task.isCancelled else { return }
            await operation()
            guard !Task.isCancelled else { return }
            sourceTasks[source] = nil
            if connecting { notifyConnection(source, owner: owner) }
        }
    }

    private func notifyConnection(_ source: String, owner: String) {
        #if WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS
        campusAnchors.endConnection(source, owner: owner)
        #endif
        guard !isDisconnectingAll,
              let event = GrowCompletion.connection(source: source, status: status(for: source), tree: treeState)
        else { return }
        PushService.finished(event, owner: owner)
    }

    @discardableResult
    private func runUpload(
        priority: TaskPriority, imported: Bool = true,
        operation: @escaping @Sendable () async -> Void
    ) -> Task<Void, Never> {
        let id = UUID()
        let task = Task.detached(priority: priority) { [weak self] in
            if !Task.isCancelled { await operation() }
            await self?.releaseUpload(id)
        }
        if imported { uploadTasks[id] = task }
        return task
    }

    private func releaseUpload(_ id: UUID) { uploadTasks[id] = nil }

    private func cancelImports() {
        for task in sourceTasks.values { task.cancel() }
        sourceTasks.removeAll()
        for task in uploadTasks.values { task.cancel() }
        uploadTasks.removeAll()
        cancelPhotoAnalysis()
        resetOrderImport()
        activityExportSource = nil
        orderImportSheet = nil
        googleOAuth.cancelInteractiveSignIn()
        googleCalendarOAuth.cancelInteractiveSignIn()
        outlookCalendarOAuth.cancelInteractiveSignIn()
        xOAuth.cancelInteractiveSignIn()
        spotifyOAuth.cancelInteractiveSignIn()
        youtubeStatus = .idle
        appleMusicStatus = .idle
        podcastStatus = .idle
        healthStatus = .idle
        calendarStatus = .idle
        googleCalendarStatus = .idle
        outlookCalendarStatus = .idle
        spotifyStatus = .idle
        steamStatus = .idle
        twitchStatus = .idle
        appStoreStatus = .idle
        safariStatus = .idle
        twitterStatus = .idle
        duolingoStatus = .idle
        for source in StreamingCredentials.services { setStreamingStatus(source, .idle) }
#if DEBUG
        disneyDesktopTask?.cancel()
        disneyDesktopBrowser = nil
        DisneyDesktopSession.Configuration.forget()
#endif
    }

    func status(for source: String) -> SourceStatus {
        switch source {
        case "youtube": return youtubeStatus
        case "apple_music": return appleMusicStatus
        case "health": return healthStatus
        case "apple_podcasts": return podcastStatus
        case "apple_calendar": return calendarStatus
        case "google_calendar": return googleCalendarStatus
        case "outlook_calendar": return outlookCalendarStatus
        case "spotify": return spotifyStatus
        case "steam": return steamStatus
        case "twitch": return twitchStatus
        case "app_store": return appStoreStatus
        case "photos": return photosStatus
        case "safari": return safariStatus
        case "amazon": return amazonStatus
        case "petco": return petcoStatus
        case "disney_plus": return disneyPlusStatus
        case "hulu": return huluStatus
        case "prime_video": return primeVideoStatus
        case "hbo_max": return hboMaxStatus
        case "twitter": return twitterStatus
        case "duolingo": return duolingoStatus
        case "crunchyroll": return crunchyrollStatus
        case "chewy": return chewyStatus
        case "petsmart": return petsmartStatus
        default: return .idle
        }
    }

    /// Beta only; removed before the App Store build. Shaped like the other
    /// OAuth distillers, and its records sync like every other source's — which
    /// is the part Spotify's Developer Terms do not allow and the reason this
    /// has a removal date rather than a home. See CLAUDE.md.
    func distillSpotify() {
        guard !spotifyStatus.isRunning, !isDisconnectingAll else { return }
        spotifyStatus = .running
        runImport("spotify") { [self] in
            do {
                let distiller = SpotifyDistiller(oauth: spotifyOAuth)
                let newRecords = try await distiller.distill()
                guard !Task.isCancelled else { return }
                replaceRecords(from: "spotify", with: newRecords)
                spotifyStatus = .done(count: newRecords.count)
            } catch {
                guard !Task.isCancelled else { return }
                spotifyStatus = Self.status(after: error)
            }
        }
    }

    /// Entry point for the tree UI, which thinks in sources rather than methods.
    /// What a source's status becomes when its distillation threw.
    ///
    /// **A cancelled sign-in is a decision, not a failure.**
    /// `ASWebAuthenticationSession` reports the sheet being dismissed as
    /// `.canceledLogin` and `OAuthPKCEService` surfaces it as
    /// `OAuthError.cancelled`. Drawn as `.failed` it puts an error on a card
    /// because somebody changed their mind — and the second-order effect is
    /// worse: `failureMessage(for:)` returns the *first* failed source in a
    /// modality, so backing out of Spotify made the whole **Music** card report
    /// a failure while Apple Music had just distilled 1,225 rows successfully.
    /// That is this codebase's "a failure has to be drawn against the branch
    /// that was attempted" defect, arriving through a source nobody tapped on
    /// purpose.
    ///
    /// Back to `.idle`, which is where a source that was never connected sits —
    /// because that is exactly what it is.
    private static func status(after error: Error) -> SourceStatus {
        if let oauth = error as? OAuthPKCEService.OAuthError,
           case .cancelled = oauth {
            return .idle
        }
        return .failed(message: error.localizedDescription)
    }

    /// Every connect tap arrives here. **Robust to leaving the app** (owner,
    /// 2026-11-29): the connection runs under `ContinuedWork`, so on iOS 26 it
    /// carries on off screen with the system's progress indicator (and ~30 s of
    /// grace everywhere else), ended the moment its status stops running.
    func distill(source: String) {
        guard !isDisconnectingAll else { return }
        #if WRITTEN_CAMPUS_STUDENT
        guard let owner = SupabaseAuth.storedUserID, owner == AccountScope.current,
              source != "health", source != "location" else { return }
        let generation = distillationCleared
        Task {
            do { try await CampusEnrollment.requireActiveRoute(owner: owner) }
            catch {
                guard !Task.isCancelled, AccountScope.current == owner,
                      generation == distillationCleared, !isDisconnectingAll else { return }
                saveError = error is CampusEnrollment
                    ? CampusEnrollment.unavailable.localizedDescription
                    : "Couldn’t check your invitation. Check your connection and try again."
                return
            }
            guard !isDisconnectingAll, generation == distillationCleared,
                  owner == SupabaseAuth.storedUserID, owner == AccountScope.current,
                  !status(for: source).isRunning else { return }
            dispatchDistill(source: source)
            #if WRITTEN_CAMPUS_ANCHORS
            if status(for: source).isRunning { campusAnchors.connect(source, owner: owner) }
            #endif
            keepGoingOffScreen(source)
        }
        #else
        dispatchDistill(source: source)
        keepGoingOffScreen(source)
        #endif
    }

    /// Sources read inside a hidden web page, which iOS freezes off screen —
    /// a system progress indicator would promise what cannot happen, so they
    /// get the grace time only.
    private func readsInWebPage(_ source: String) -> Bool {
        return ["crunchyroll", "disney_plus", "hulu", "prime_video", "hbo_max",
                "amazon", "chewy", "petsmart", "petco"].contains(source)
    }

    private func keepGoingOffScreen(_ source: String) {
        guard status(for: source).isRunning else { return }   // refused to start
        let name = Modality.displayName(forSource: source)
        let work: AnyObject
        // Photos finishes connecting at inventory. Its uploader owns the
        // single continued-processing request through the last batch.
        if source == "photos" || readsInWebPage(source) {
            work = BackgroundTime.begin("connect-\(source)")
        } else {
            work = ContinuedWork.begin(source, title: "Connecting \(name)",
                                       subtitle: "Written keeps going if you leave",
                                       continues: UIApplication.shared.applicationState == .active)
        }
        Task { @MainActor [weak self] in
            while let self, self.status(for: source).isRunning {
                try? await Task.sleep(nanoseconds: 1_000_000_000)
            }
            let failed: Bool
            if case .failed = self?.status(for: source) { failed = true } else { failed = false }
            (work as? ContinuedWork)?.end(success: !failed)
            (work as? BackgroundTime)?.end()
        }
    }

    private func dispatchDistill(source: String) {
        if AppConfig.internalAPIReplayEnabled, let export = ActivityExportSource(rawValue: source),
           Modality.allCases.contains(where: { $0.sources.contains(source) }) {
            if !isDisconnectingAll { activityExportSource = export }
            return
        }
        switch source {
        case "youtube": distillYouTube()
        case "apple_music": distillAppleMusic()
        #if !WRITTEN_CAMPUS_STUDENT
        case "health": distillHealth()
        #endif
        case "apple_podcasts": distillPodcasts()
        case "apple_calendar": distillCalendar()
        case "google_calendar": distillGoogleCalendar()
        case "outlook_calendar": distillOutlookCalendar()
        case "spotify": distillSpotify()
        case "steam": distillSteam()
        case "twitch": distillTwitch(archive: AppConfig.internalAPIReplayEnabled)
        case "twitter":
            guard AppConfig.xReplayEnabled else { return }
            if knownConnections.contains("twitter") {
                showsXActions = true
            } else {
                connectXArchive()
            }
        case "duolingo": distillDuolingo()
        case "app_store": distillAppStore()
        case "photos":
            #if WRITTEN_CAMPUS_STUDENT
            if !photosStatus.isRunning { showsCampusPhotos = true }
            #else
            distillPhotos()
            #endif
        case "safari": distillSafari()
        case "amazon", "chewy", "petsmart":
            if AppConfig.internalAPIReplayEnabled {
                if orderImportTask == nil, !status(for: source).isRunning, !isDisconnectingAll {
                    orderImportSheet = OrderHistorySource(rawValue: source)
                }
            } else if source != "petsmart" {
                distillStreaming(source)
            }
        case "petco": distillStreaming("petco")
        case "disney_plus": distillStreaming("disney_plus")
        case "hulu": distillStreaming("hulu")
        case "prime_video": distillStreaming("prime_video")
        case "hbo_max": distillStreaming("hbo_max")
        case "crunchyroll": distillStreaming(source)
        default: break
        }
    }

    /// How deep the dashboard's ranked lists go, now that they scroll.
    static let rankedEntries = 60

    private static var treeSeedKey: String { AccountScope.key("written.tree.seed") }

    /// Fixed per account, so a given person's tree keeps the same character
    /// across launches instead of reshuffling every time it is drawn.
    ///
    /// A `var`, not the `let` it was: a `static let` is resolved once per
    /// process, so after signing out and into a different account the second
    /// person's tree was drawn from the first person's seed until the app was
    /// killed. Reading it each time costs a `UserDefaults` lookup.
    static var treeSeed: UInt64 {
        if let stored = UserDefaults.standard.object(forKey: treeSeedKey) as? NSNumber {
            return stored.uint64Value
        }
        let seed = UInt64.random(in: 1...UInt64.max)
        UserDefaults.standard.set(NSNumber(value: seed), forKey: treeSeedKey)
        return seed
    }

    /// Leaves nothing on this device.
    ///
    /// Signing out is still not disconnecting — a connection is a snapshot that
    /// was taken once, and that stays true. What changed is *where* the fact
    /// lives: Postgres holds the records, the connections, the ban list and the
    /// user object, so signing back in restores the garden exactly as it was
    /// without the phone having kept a thing in the meantime.
    ///
    /// The device copy is a cache in front of that, and a cache that outlived
    /// the session would be retention with extra steps.
    func signOutLocalState() {
        disconnectAllError = nil
        cancelImports()
        LibraryPhotoUploader.forgetVision(owner: AccountScope.current)
        googleOAuth.disconnect()
        googleCalendarOAuth.disconnect()
        outlookCalendarOAuth.disconnect()
        xboxOAuth.disconnect()
        xOAuth.disconnect()
        XReplayStore.clear(owner: AccountScope.current)
        xArchiveAccount = nil
        // Kept streaming logins go with the account that kept them.
        StreamingCredentials.deleteAll()
        DuolingoDistiller.forget()
        PhotoPlaces.forget()
        BanList.clear()
        RecordStore.clear()
        LifestyleStore.clear()
        ConnectionStore.clear()
        // The chat cache holds *other people's* words, which makes it the one
        // store on this device with somebody else's data in it. If this line is
        // ever dropped it becomes the only thing that survives a sign-out.
        ChatStore.clear()
        // And their faces, which is the same argument one step further: the
        // photo cache holds pictures fetched under an authorisation that ends
        // with the session, from a bucket that is private precisely so a face
        // cannot escape it.
        ProfilePhotoCache.clear()
        UserDefaults.standard.removeObject(forKey: Self.treeSeedKey)
        // Unsent work rather than a cache, so keeping it would be defensible —
        // but signing out leaves nothing on this device, and of everything here
        // a photograph is the last thing to make an exception for. What makes
        // that acceptable is that sign-out flushes first, while the token is
        // still good; this discards only what a failure left behind.
        PendingPhotoStore.clear()
        pendingPhotos = [:]

        // Same reasoning, and if anything less arguable: a queued batch holds
        // calendar titles and workout records for an account that is no longer
        // signed in here. `AccountScope` already keys the directory, so this is
        // a second line rather than the only one.
        PendingEnvelopeStore.clear()
        try? PendingHealthReplayStore.forAccount(AccountScope.current).clear()

        // **The raw archive is the strongest form of the same argument.** It is
        // whole calendars and whole libraries as the sources gave them, for an
        // account that is no longer signed in on this phone. Detached because
        // `RawArchive` is an actor and this method is not async — and a
        // sign-out must not wait on a directory walk.
        let archiveOwner = AccountScope.current
        Task.detached { await RawArchive.shared.forget(owner: archiveOwner) }

        // The next person on this phone must be asked rather than inherit an
        // answer — a consent decision is the last thing to carry across.
        FitnessPurposeGrantService.clear()

        clearInMemoryState()
    }

    /// What `signOutLocalState` used to be, kept apart because a restore needs
    /// exactly this and none of the erasing above.
    private func clearInMemoryState() {
        firstLocationOwner = nil
        cancelPhotoAnalysis()
        #if WRITTEN_CAMPUS_PROFILE
        campusProfile = CampusProfile()
        #if WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS
        campusAnchors = CampusAnchorQueue()
        #endif
        #endif
        #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
        profileImports = PersonalityImportWindow()
        PersonalityImportWindow.unstagedSources = []
        #endif
        bans = BanList()
        records = []
        returnedSources = []
        knownConnections = []
        setPersonality(nil)
        chronotype = nil
        hourlyActivity = []
        sports = []
        averageDailySteps = nil
        recomputeDerived()
    }

    /// Everything this device holds for the account being deleted.
    ///
    /// Identical to signing out now that signing out erases the device too —
    /// what differs is on the server, which `SupabaseAuth.deleteAccount` handles.
    /// Kept as its own name because the call sites mean different things and one
    /// of them is irreversible.
    ///
    /// Called *before* the session goes away, because `AccountScope` reads the
    /// stored user id to know which files and Keychain items to remove — after
    /// sign-out it would resolve to `local` and clear the wrong ones.
    func deleteAccountLocalState() {
        signOutLocalState()
    }

    // MARK: - Restoring from the server

    /// Applies what `RestoreService` fetched.
    ///
    /// The server is the source of truth, so this replaces rather than merges —
    /// with one exception. The lifestyle figures are only overwritten when the
    /// server actually has them: a distillation that just happened is newer than
    /// anything a restore can know, and blanking a freshly connected Health
    /// account because the upload hasn't landed yet would be the restore
    /// undoing the work.
    func apply(_ snapshot: RestoreService.Snapshot) {
        // **Rows that never upload have to be carried across, or they live
        // exactly one launch.** The server is the source of truth and this
        // replaces the cache with its copy — which is right for everything that
        // travels and fatal for anything that does not. `health/biological_sex`
        // is withheld at the wire on purpose, so the snapshot cannot contain it,
        // and without this the next hydration would delete the row a distill had
        // just written. Refusing to send it and refusing to forget it are one
        // decision, so `SyncService` owns both halves.
        let heldBack = records.filter(SyncService.isLocalOnly)
        bans = snapshot.bans
        records = (snapshot.records + heldBack).map(applyingBans)
        bans.save()
        knownConnections.formUnion(snapshot.connectedSources.subtracting([ChatGPTDistiller.source]))
        // Written down, not just held: this is the restore that reinstates a
        // reinstalled phone, and the *next* launch should not have to wait for
        // the network to learn the same thing again. Nothing else writes this
        // file for a source that left no rows.
        ConnectionStore.save(knownConnections)

        if let seed = snapshot.treeSeed {
            UserDefaults.standard.set(NSNumber(value: seed), forKey: Self.treeSeedKey)
        } else {
            // First restore for an account that predates the column — send this
            // device's seed up so the next device draws the same plant.
            let seed = Self.treeSeed
            Task.detached(priority: .utility) {
                await SyncService.shared.pushUserObject(treeSeed: seed)
            }
        }

        // Older accounts can restore a saved summary even if they have no activity rows.
        let fallback = snapshot.lifestyle.map { lifestyle in
            LifestyleHighlights.Summary(
                chronotype: lifestyle.chronotype,
                hourlyActivity: lifestyle.hourlyActivity,
                sports: lifestyle.sports.filter { !bans.contains(.sport, $0.name) },
                averageDailySteps: lifestyle.averageDailySteps
            )
        }
        recomputeDerived(fallbackLifestyle: fallback)

        // Age and sex live on the user object; district still arrives as a
        // record, so only fill what `recomputeDerived` couldn't.
        if identity.age == nil { identity.age = snapshot.identity.age }
        if identity.sex == nil { identity.sex = snapshot.identity.sex }
        if identity.place == nil { identity.place = snapshot.identity.place }

        RecordStore.save(records)
    }

    /// Pulls the account down, replacing whatever the cache had.
    /// True until the server's snapshot has landed (or failed to).
    ///
    /// **The garden needs this to tell a restore from a growth.** `GrowProfileView`
    /// animates whenever `treeState` changes, which is right for a source being
    /// connected and wrong for the moment a signed-in account's own plant
    /// arrives. Without it the sequence on sign-in is: draw the seedling because
    /// nothing has hydrated yet, mark that as the first draw, then hydrate — and
    /// the second draw is treated as *growth*, so the plant dissolves, regrows
    /// and pops its badges in on their timers. Reported as the plant
    /// reassembling with the icons moving around until they land.
    @Published private(set) var isHydrating = SupabaseAuth.hasStoredSession

    func restoreFromServer() {
        let initialOwner = SupabaseAuth.storedUserID
        let revision = personalityRevision
        let disconnects = distillationCleared
        Task {
            defer { isHydrating = false }
            // On a clean launch the Keychain can restore a session before the
            // account ID has been repopulated in preferences.
            guard let owner = await SupabaseAuth.shared.currentUserID(),
                  initialOwner == nil || initialOwner == owner else { return }
            if SyncService.hasPendingDisconnect(owner: owner) {
                resumeDisconnectIfNeeded()
                return
            }
            let current: @MainActor @Sendable () -> Bool = {
                AccountScope.current == owner && !self.isDisconnectingAll
                    && self.distillationCleared == disconnects && !Task.isCancelled
            }
            guard current() else { return }
            let showConnections: @MainActor @Sendable (Set<String>) -> Void = { sources in
                guard current() else { return }
                let additions = sources.subtracting([ChatGPTDistiller.source, "user"])
                    .subtracting(self.knownConnections)
                guard !additions.isEmpty else { return }
                self.knownConnections.formUnion(additions)
                ConnectionStore.save(self.knownConnections)
                self.recomputeDerived()
            }
            var saved = await RestoreService.shared.hydrate(owner: owner, onConnections: showConnections)
            if saved == nil, current() {
                try? await Task.sleep(for: .seconds(1))
                guard current() else { return }
                saved = await RestoreService.shared.hydrate(owner: owner, onConnections: showConnections)
            }
            guard let snapshot = saved, current() else { return }
            // An upload or analysis result can arrive while a large library restores.
            if revision == personalityRevision && !isDisconnectingAll {
                setPersonality(snapshot.personality?.restored)
            }
            queueMissingHealthSummaries(from: snapshot, owner: owner)
            apply(snapshot)
            // A profile-only place can be absent from later record summaries.
            firstLocationOwner = identity.place == nil ? owner : nil
            isHydrating = false
            resumePhotoAnalysisIfNeeded()
            // After the server's version has landed, not before: adopting first
            // would compare against an empty cache, write two rows, and then be
            // overwritten by the very snapshot it should have been checked
            // against. Idempotent, so the shell's own call costs nothing here.
            adoptStoredCommunicationStyle()
            adoptStoredIdentity()
            repairIdentityPush(snapshot)
            await retryPendingHealthReplay()
        }
    }

    /// Re-sends a birthday or gender the device holds and the server does not.
    ///
    /// **Both facts are written by a detached `Task` whose result nobody
    /// reads**, and both write their local copy *first* — `BirthdayEntryView`
    /// and `GenderEntryView` on the way through onboarding, `setBirthday` and
    /// `setGender` from Memories. `needsBirthday` and `needsGender` are answered
    /// from those local copies, so a push that failed is never retried and never
    /// re-asked: the answer exists on one device and nowhere else, and the next
    /// phone finds no age at all.
    ///
    /// That is the tenth instance of this codebase's recurring shape — a call
    /// that can fail, a result nobody reads, and the symptom surfacing somewhere
    /// else — and it is worth repairing rather than re-plumbing, because the
    /// original trade is right: onboarding should not block on a round trip for
    /// a value Postgres cannot refuse.
    ///
    /// The same idiom as `adoptStoredCommunicationStyle`, and for the same
    /// reason: it runs on every launch, it is guarded on the server already
    /// disagreeing, and a launch with nothing to do writes nothing.
    ///
    /// **Silent**, unlike the sheets themselves. A failure here is about a value
    /// entered in some earlier session and explains nothing the user can act on
    /// — the same reasoning `PendingPhotoStore`'s ordinary-launch retry follows.
    /// It simply tries again next launch.
    func repairIdentityPush(_ snapshot: RestoreService.Snapshot) {
        // Only where the server has *no* exact date. A server that holds one has
        // already overwritten the local copy on the way past (`applyProfile`),
        // so the two cannot disagree in the other direction.
        if let birthday = Identity.birthday, !snapshot.hasExactBirthday {
            let year = Calendar.current.component(.year, from: birthday)
            Task { await SyncService.shared.pushUserObject(birthDate: birthday, birthYear: year) }
        }

        // `sex` nil rather than merely different: a column holding something is
        // not this function's business, and overwriting one would make a repair
        // into an opinion.
        let genders = Identity.genders
        if !genders.isEmpty, snapshot.identity.sex == nil {
            Task { await SyncService.shared.pushUserObject(sex: Identity.columnValue(genders)) }
        }

        // The three `0034` added, on the same terms. They need repairing more
        // than the two above, not less: the onboarding pages that first write
        // them run *before* `AppShell` exists, so they save to their local store
        // with no view model to push from and nothing else to notice.
        if let interested = DatingPreferencesStore.saved?.genders,
           !interested.isEmpty, !snapshot.hasInterest {
            let values = DatingPreferences.Gender.allCases
                .filter(interested.contains)
                .map(\.rawValue)
            Task { await SyncService.shared.pushUserObject(interestedIn: values) }
        }

        if let style = CommunicationStyleStore.saved, !snapshot.hasCommunicationStyle {
            Task {
                await SyncService.shared.pushUserObject(
                    flirtLevel: style.flirt.rawValue,
                    responseTime: style.response.rawValue
                )
            }
        }

        // **Forward only, like the adoption side.** A device that has explored
        // and a server that says otherwise means a push was lost; the reverse
        // is not a disagreement this can see, because the local flag is what
        // let the app get here at all.
        if SupabaseAuth.shared.hasExplored, !snapshot.hasExplored {
            Task { await SyncService.shared.pushUserObject(hasExplored: true) }
        }
    }

    /// The apps of a modality that have been connected — what its
    /// "Connected to …" bar shows marks for.
    ///
    /// Not read off the statuses, because "connected" means *has been connected*
    /// — a durable fact about a snapshot that was taken, not a claim that
    /// anything is listening now. A status is only about the current session and
    /// would forget by morning.
    ///
    /// Two sources of truth, unioned, and the second is why this changed:
    /// `returnedSources` is what came back from records, which stopped being able
    /// to speak for Health the moment its raw rows were discarded — a connected
    /// Health account has no records at all, so the lifestyle branch would have
    /// read as never grown. `connectedSources` comes from `source_connections`
    /// on the server, which records the *fact* of a connection independently of
    /// whether any rows survived it.
    func connectedSources(for modality: Modality) -> [String] {
        if modality == .personality { return personality.map { [$0.provider.rawValue] } ?? [] }
        return modality.sources.filter { source in
            // Both libraries share one picker row. Older imports could register
            // both sources with just an account status and zero music.
            if source == "apple_music" {
                return returnedSources.contains("apple_music") || returnedSources.contains("music_library")
            }
            return returnedSources.contains(source) || knownConnections.contains(source)
        }
    }

    /// Sources known to have been connected regardless of what they left behind.
    ///
    /// Seeded by the restore from `source_connections`, and added to the moment a
    /// distillation succeeds. The second half matters for the case that has no
    /// records at all: someone who grants workouts and activity but declines
    /// date of birth and biological sex leaves Health with nothing, and the
    /// branch would sit ungrown until a restore said otherwise.
    @Published private(set) var knownConnections: Set<String> = []

    /// Why this modality's last connection attempt came to nothing, if it did.
    ///
    /// Statuses were being set and never read: a failed distillation played the
    /// watering can, left the tree the same size and said nothing, which reads
    /// as a button that doesn't work. Apple Health hits this the most — an empty
    /// Health app and a declined read both come back as no records — so the
    /// modality most likely to fail was the one failing most silently.
    ///
    /// Only the *current* attempt's failure counts: a source that has since been
    /// distilled successfully is no longer failing, whatever it did before.
    func failureMessage(for modality: Modality) -> String? {
        for source in modality.sources {
            if case .failed(let message) = status(for: source) { return message }
        }
        return nil
    }

    /// What a modality got, minus what it should have got.
    ///
    /// **`failureMessage` cannot carry this, because nothing failed.** A source
    /// can finish, report a count, grow the plant and still have lost half of
    /// itself: Apple Music asks nine endpoints best-effort, so three refusals
    /// cost five data types and the run reports success. Measured on a device —
    /// one distillation carried four data types, the next carried nine, and
    /// nothing anywhere marked the difference.
    ///
    /// Names what is missing rather than counting it. "Three endpoints failed"
    /// is not something anybody can act on; "your library songs and playlists
    /// didn't load" is, and the action is the same button that is already there.
    func shortfallMessage(for modality: Modality) -> String? {
        for source in modality.sources {
            guard case .partial(_, let missing) = status(for: source), !missing.isEmpty else {
                continue
            }
            // `library_playlist` and `playlist_item` both read as "your
            // playlists", and a sentence that says it twice reads as a bug.
            var names: [String] = []
            for name in missing.compactMap(Self.readableDataType) where !names.contains(name) {
                names.append(name)
            }
            guard !names.isEmpty else { continue }
            if source == "steam" {
                if missing == ["steam_game_details"] {
                    return "Steam didn't share your game library. Check Game details in Steam's privacy settings."
                }
                return "The Steam import was incomplete. Missing " + names.joined(separator: ", ") + "."
            }
            if source == "youtube" {
                return "The YouTube import was incomplete. Try again for " + names.joined(separator: ", ") + "."
            }
            if ["disney_plus", "hulu"].contains(source), missing.contains("viewing_history") {
                return "This \(Modality.displayName(forSource: source)) connection has limited coverage. Unavailable: " + names.joined(separator: ", ") + "."
            }
            return "Some of \(modality.label.lowercased()) didn't load — "
                + names.joined(separator: ", ")
                + ". Everything else was saved; try again to fill in the rest."
        }
        return nil
    }

    /// The source's own vocabulary, in words somebody would use.
    ///
    /// Deliberately not exhaustive: a `data_type` with no entry is left out of
    /// the sentence rather than printed raw, because "recently_added didn't
    /// load" reads as a bug report about the app rather than a fact about
    /// somebody's music.
    private static func readableDataType(_ dataType: String) -> String? {
        switch dataType {
        case "library_song": return "your songs"
        case "library_album": return "your albums"
        case "library_artist": return "your artists"
        case "library_playlist", "playlist", "playlist_item": return "your playlists"
        case "subscription": return "your subscriptions"
        case "channel_details": return "channel details"
        case "liked_video": return "your liked videos"
        case "steam_player_summaries": return "your profile"
        case "steam_steam_level": return "your Steam level"
        case "steam_game_details", "steam_owned_games": return "your game library"
        case "steam_recently_played": return "recently played games"
        case "x_following": return "accounts you follow"
        case "x_likes": return "liked posts"
        case "x_bookmarks": return "bookmarks"
        case "x_authored": return "posts and replies"
        case "raw_archive": return "the raw capture"
        case "viewing": return "recent viewing activity"
        case "watchlist": return "your watchlist"
        case "viewing_history": return "full viewing history"
        case "library_music_video": return "your music videos"
        case "recently_added": return "recently added"
        case "recently_played": return "recently played"
        case "heavy_rotation": return "heavy rotation"
        case "recommendation": return "recommendations"
        case "rating": return "your likes"
        default: return nil
        }
    }

    /// Why this source cannot work *before* it is tried, where that is knowable.
    ///
    /// Only Calendar today, and only because EventKit will report its
    /// authorization without prompting. HealthKit will not: read authorization
    /// is hidden by design, so a declined Health read and an empty Health app
    /// are the same answer — which is exactly why `HealthError.noData` is named
    /// for the symptom. There is no equivalent here and inventing one would mean
    /// guessing.
    func blockedMessage(for modality: Modality) -> String? {
        guard modality.sources.contains("apple_calendar"), CalendarDistiller.isBlocked else {
            return nil
        }
        return CalendarDistiller.CalendarError.notAuthorized.localizedDescription
    }

    var recordCountBySource: [(source: String, count: Int)] {
        Dictionary(grouping: records, by: \.source)
            .map { (source: $0.key, count: $0.value.count) }
            .sorted { $0.source < $1.source }
    }

    // MARK: - Personality

    var storyPhase: StoryPhase? {
        guard let report = personality, !report.completed, !isDisconnectingAll else { return nil }
        let active = storyWork.values.contains { $0.owner == AccountScope.current && $0.importID == report.importID }
        #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
        guard active || profileImports.hasUploads else { return nil }
        #else
        guard active else { return nil }
        #endif
        guard let storyCheckpoint, storyCheckpoint.owner == AccountScope.current,
              storyCheckpoint.importID == report.importID else { return .gathering }
        return storyCheckpoint.phase
    }

    private func keepCheckpoint(_ next: StoryCheckpoint?) {
        guard next != storyCheckpoint else { return }
        storyCheckpoint = next
        StoryCheckpoint.cache(next)
    }

    #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
    /// Invalidate the on-screen list as soon as the user changes a connection.
    var questionRevision: UUID { profileImports.revision }

    /// The shell owns the task so switching tabs or dismissing the garden
    /// cannot lose the request. Every new batch cancels the old task.
    var pendingAnalysis: PersonalityImportWindow.Request? {
        #if DEBUG && targetEnvironment(simulator)
        if DebugLaunch.personalityFixture != nil { return nil }
        #endif
        guard let owner = SupabaseAuth.storedUserID, AccountScope.current == owner else { return nil }
        return profileImports.request(owner: owner, report: personality,
                                      busy: isHydrating || isDisconnectingAll || isDistilling || isLocating)
    }

    private func profileChanged() {
        profileImports.connected()
        keepCheckpoint(nil)
        guard let previous = personality else { return }
        // A receipt for this same report can predate a new source.
        setPersonality(PersonalityAnalysis(importID: previous.importID, completed: false,
                                           provider: previous.provider))
    }

    private func finishSummary(_ ticket: UUID, owner: String, source: String, saved: Bool) {
        guard AccountScope.current == owner,
              profileImports.finishUpload(ticket, source: source), !isDisconnectingAll else { return }
        #if WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS
        campusAnchors.finished(ticket, owner: owner, source: source, saved: saved)
        #endif
        guard saved else { return }
        PersonalityImportWindow.unstagedSources.remove(source)
        if source != "health" {
            try? PendingHealthReplayStore.forAccount(owner).removeSummary(source)
        }
    }

    private func finishProfileUploads(_ request: PersonalityImportWindow.Request) async -> PersonalityImportWindow.UploadState {
        let owner = request.owner
        if let source = PersonalityImportWindow.unstagedSources.first {
            syncFailure = "Couldn’t save the \(Modality.displayName(forSource: source)) upload. Please reconnect it."
            return .blocked
        }
        guard await InternalImport.shared.record(owner: owner) else { return .blocked }
        do {
            let store = try PendingHealthReplayStore.forAccount(owner)
            while let (source, rows) = try store.nextSummary() {
                guard !Task.isCancelled, pendingAnalysis == request,
                      await SyncService.shared.push(source: source, records: rows, expectedOwner: owner) == nil,
                      pendingAnalysis == request else { return .blocked }
                try store.removeSummary(source)
            }
        } catch {
            syncFailure = "Couldn’t read a pending upload. Written will try again."
            return .blocked
        }
        guard !Task.isCancelled, pendingAnalysis == request,
              await SyncService.shared.flushHealthReplay(owner: owner) == nil else { return .blocked }
        if AppConfig.xReplayEnabled {
            await retryXArchive()
            guard await XReplayStore.shared.pendingReport(owner: owner) == nil else { return .blocked }
        }
        guard !Task.isCancelled, pendingAnalysis == request else { return .blocked }
        // Photos are optional at handoff. The request captures the confirmed
        // subset, independent of any JPEGs still preparing or in transit.
        let archives = await RawArchive.shared.finishImports(owner: owner)
        return !Task.isCancelled && pendingAnalysis == request ? archives : .blocked
    }

    #if WRITTEN_CAMPUS_PROFILE
    var campusScope: CampusProfile.Scope? {
        guard let owner = SupabaseAuth.storedUserID, AccountScope.current == owner,
              let personality, !personality.completed else { return nil }
        // A stop must stay available even while another upload is finishing.
        let request = PersonalityImportWindow.Request(owner: owner, importID: personality.importID,
                                                       revision: profileImports.revision)
        return CampusProfile.Scope(request: request, connections: knownConnections)
    }

    var campusWork: CampusProfile.Work? {
        guard !isDisconnectingAll, let scope = campusScope,
              scope.stopping || pendingAnalysis == scope.request else { return nil }
        return campusProfile.work(for: scope)
    }

    func approveCampusProfile(_ scope: CampusProfile.Scope) {
        guard campusScope == scope, pendingAnalysis == scope.request else { return }
        campusProfile.approve(scope)
    }

    func refreshCampusProfile(_ scope: CampusProfile.Scope) {
        guard campusScope == scope else { return }
        campusProfile.refresh(scope)
    }

    func stopCampusProfile(_ scope: CampusProfile.Scope) {
        guard campusScope == scope else { return }
        campusProfile.stop(scope)
    }

    /// Directed by the shell so returning to Grow or dismissing the consent
    /// sheet cannot open a second job. Reconnects perform status reads only.
    func runCampusProfile(_ work: CampusProfile.Work) async {
        let scope = work.scope
        let request = scope.request
        func current() -> Bool { !Task.isCancelled && campusWork == work }
        guard current() else { return }
        let action = campusProfile.begin(work)
        let ticket = UUID()
        defer { storyWork.removeValue(forKey: ticket) }
        do {
            var manifest: PhotoManifest.Row?
            if action == .request {
                campusProfile.show(.submitting, for: work)
                while current() {
                    let uploads = await finishProfileUploads(request)
                    guard current() else { return }
                    if uploads == .ready { break }
                    if uploads == .blocked {
                        campusProfile.show(.syncFailed, for: work)
                        return
                    }
                    try await Task.sleep(for: .seconds(3))
                }
                guard current() else { return }
                manifest = try await InternalImport.shared.campusManifest(scope)
            } else {
                campusProfile.show(action == .revoke ? .stopping : .checking, for: work)
            }
            guard current() else { return }
            var state = try await CampusProfile.call(action, scope: scope, manifest: manifest)
            guard current() else { return }
            #if WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS
            // The server freezes the included answers at global admission.
            // Keep the offers if admission failed or has not been confirmed.
            if state == .queued || state == .running || (action == .request && state == .complete) {
                campusAnchors = CampusAnchorQueue()
            }
            #endif
            if action == .revoke {
                guard state == .revoked || state == .complete else {
                    campusProfile.show(.stopUnconfirmed, for: work)
                    return
                }
                scope.clearStop()
            }
            var queuedChecks = 0
            while current() {
                // An upgrade may have a valid receipt but no cloud admission.
                // Never consult a legacy result to bypass a hold or withdrawal.
                if state != .absent { campusProfile.show(.server(state), for: work) }
                let waiting = state == .queued || state == .running
                guard waiting || state == .absent || state == .complete, let pending = personality else { return }
                if waiting { storyWork[ticket] = (request.owner, request.importID) }
                let revision = personalityRevision
                let status = try await InternalImport.shared.storyStatus(owner: request.owner, report: pending)
                guard current(), revision == personalityRevision, personality == pending else { return }
                if let (report, checkpoint) = status,
                   CampusProfile.published(status, state: state, for: request, pending: pending) {
                    GardenDraw(owner: request.owner, importID: request.importID)
                        .refreshAfterAnalysis(revision: checkpoint.revision)
                    setPersonality(report)
                    return
                }
                guard waiting else {
                    campusProfile.show(state == .absent ? .server(.absent) : .unknown, for: work)
                    return
                }
                if let (_, checkpoint) = status, checkpoint.advances(storyCheckpoint) {
                    keepCheckpoint(checkpoint)
                }
                queuedChecks = state == .queued ? queuedChecks + 1 : 0
                try await Task.sleep(for: .seconds(CampusProfile.pollDelay(queuedChecks: queuedChecks)))
                guard current() else { return }
                state = try await CampusProfile.call(.status, scope: scope)
            }
        } catch {
            guard current() else { return }
            campusProfile.show(scope.stopping ? .stopUnconfirmed : .unknown, for: work)
        }
    }
    #else
    func requestProfileAnalysis(_ request: PersonalityImportWindow.Request, inBackground: Bool) async {
        // Hand off as soon as this revision's uploads settle.
        let background = inBackground ? BackgroundTime.begin("profile-analysis") : nil
        defer { background?.end() }
        let ticket = UUID()
        defer { storyWork.removeValue(forKey: ticket) }
        var retry: UInt64 = 3
        while !Task.isCancelled, pendingAnalysis == request {
            if storyWork[ticket] == nil { storyWork[ticket] = (request.owner, request.importID) }
            let uploads = await finishProfileUploads(request)
            if uploads == .ready,
               await InternalImport.shared.requestAnalysis(request, photosConnected: knownConnections.contains("photos")),
               !Task.isCancelled, pendingAnalysis == request {
                if inBackground { return }
                // A source change can supersede a running job. Renew the same
                // request without replacing its accepted photo cutoff.
                await pollForPersonality(request.importID, maxPolls: 10)
                guard !Task.isCancelled, pendingAnalysis == request else { return }
                retry = 3
                continue
            }
            if inBackground { return }
            // File transfers can continue during this sleep. A rejected request
            // or a failed prerequisite is idle until the next attempt.
            if uploads != .transferring { storyWork.removeValue(forKey: ticket) }
            do { try await Task.sleep(nanoseconds: retry * 1_000_000_000) } catch { return }
            retry = min(retry * 2, 20)
        }
    }
    #endif
    #endif

    private func setPersonality(_ value: PersonalityAnalysis?) {
        if value == nil || value?.completed == true || storyCheckpoint?.importID != value?.importID {
            keepCheckpoint(nil)
        }
        personalityRevision &+= 1
        personality = value
        #if DEBUG && targetEnvironment(simulator)
        if DebugLaunch.personalityFixture != nil { return }
        #endif
        PersonalityAnalysis.cache(value)
    }

    func connectPersonality(_ document: ChatGPTImport.Document, provider: PersonalityProvider, owner: String) async throws {
        guard treeState.canOpen(.personality), !isDisconnectingAll, !document.rows.isEmpty,
              AccountScope.current == owner else { throw ChatGPTDistiller.Failure.accountChanged }
        let disconnects = distillationCleared
        let id = UUID()
        let record = ChatGPTDistiller.record(document, id: id, provider: provider)
        #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
        let ticket = profileImports.beginUpload(source: ChatGPTDistiller.source)
        defer { profileImports.finishUpload(ticket, source: ChatGPTDistiller.source) }
        #endif
        let time = BackgroundTime.begin("connect-personality")
        defer { time.end() }
        #if DEBUG && targetEnvironment(simulator)
        let preview = DebugLaunch.personalityFixture != nil
        #else
        let preview = false
        #endif
        if !preview {
            guard await SupabaseAuth.shared.currentUserID() == owner, !isDisconnectingAll,
                  AccountScope.current == owner, disconnects == distillationCleared else {
                throw ChatGPTDistiller.Failure.accountChanged
            }
            #if WRITTEN_CAMPUS_STUDENT
            // Do not create a private evaluation marker just for pasting
            // a reply. Approval will finish the import before admission.
            try await CampusEnrollment.requireActiveRoute(owner: owner)
            guard !isDisconnectingAll, disconnects == distillationCleared,
                  AccountScope.current == owner else { throw ChatGPTDistiller.Failure.accountChanged }
            #elseif WRITTEN_INTERNAL_RECALL
            guard await InternalImport.shared.record(owner: owner), !isDisconnectingAll,
                  disconnects == distillationCleared else { throw ChatGPTDistiller.Failure.save }
            #endif
            if await SyncService.shared.push(source: ChatGPTDistiller.source, records: [record],
                                             expectedOwner: owner) != nil {
                throw ChatGPTDistiller.Failure.save
            }
        }
        guard AccountScope.current == owner, !isDisconnectingAll, disconnects == distillationCleared,
              treeState.canOpen(.personality) else { throw ChatGPTDistiller.Failure.accountChanged }
        #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
        profileImports.connected()
        #endif
        setPersonality(PersonalityAnalysis(importID: id, completed: false, provider: provider))
        treeState.branches[.personality] = ModalityMetrics.none
    }

    /// Only a matching result receipt can open this report's deck.
    func waitForPersonality(_ id: UUID) async {
        guard let pending = personality, pending.importID == id, !pending.completed, !Task.isCancelled else { return }
        let ticket = UUID()
        storyWork[ticket] = (AccountScope.current, id)
        defer { storyWork.removeValue(forKey: ticket) }
        await pollForPersonality(id, maxPolls: .max)
    }

    private func readStoryStatus(owner: String, report: PersonalityAnalysis, poll: Int) async
        -> (PersonalityAnalysis, StoryCheckpoint?)? {
        #if DEBUG && targetEnvironment(simulator)
        if let fixture = DebugLaunch.personalityFixture {
            guard let result = DebugLaunch.analysisReceipt(for: report.importID, provider: report.provider,
                                                            fixture: fixture, poll: poll) else { return nil }
            let phase = fixture == "story-stages" ? StoryPhase(rawValue: min(poll, 4)) : nil
            return (result, phase.map { StoryCheckpoint(owner: owner, importID: report.importID,
                                                        revision: "fixture", phase: $0) })
        }
        #endif
        #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
        guard let status = try? await InternalImport.shared.storyStatus(owner: owner, report: report) else { return nil }
        return (status.0, status.1)
        #else
        guard let result = try? await RestoreService.shared.personalityAnalysis(owner: owner) else { return nil }
        return (result, nil)
        #endif
    }

    private func pollForPersonality(_ id: UUID, maxPolls: Int) async {
        let owner = AccountScope.current
        let revision = personalityRevision
        guard let pending = personality, pending.importID == id, !pending.completed else { return }
        var delay: UInt64 = 3
        var polls = 0
        while polls < maxPolls, !Task.isCancelled, personality == pending,
              AccountScope.current == owner, !isDisconnectingAll {
            polls += 1
            let status = await readStoryStatus(owner: owner, report: pending, poll: polls)
            guard !Task.isCancelled, AccountScope.current == owner, personality == pending, revision == personalityRevision,
                  !isDisconnectingAll else { return }
            if let (result, checkpoint) = status, result.importID == id, result.provider == pending.provider {
                if result.completed {
                    #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
                    if let checkpoint, checkpoint.owner == owner, checkpoint.importID == id {
                        GardenDraw(owner: owner, importID: id).refreshAfterAnalysis(revision: checkpoint.revision)
                    }
                    #endif
                    setPersonality(result)
                    return
                }
                if let checkpoint, checkpoint.advances(storyCheckpoint) {
                    keepCheckpoint(checkpoint)
                }
            }
            do { try await Task.sleep(nanoseconds: delay * 1_000_000_000) } catch { return }
            delay = min(delay * 2, 6)
        }
    }

    // MARK: - Distillation

    func distillYouTube() {
        guard !youtubeStatus.isRunning, !isDisconnectingAll else { return }
        youtubeStatus = .running
        let owner = AccountScope.current
        runImport("youtube") { [self] in
            defer { Task(priority: .utility) { await RawArchive.shared.flushReplayArchives() } }
            do {
                let report = try await YouTubeDistiller(oauth: googleOAuth).distill()
                guard !Task.isCancelled, AccountScope.current == owner, !isDisconnectingAll else { return }
                let missing = report.missingDataTypes
                let missingLists = Set(missing).intersection(["subscription", "liked_video", "playlist", "playlist_item"])
                // Keep a previous projection when a later import could not read an entire list.
                // Its original date still governs retention.
                if missingLists.isEmpty || !knownConnections.contains("youtube") {
                    replaceRecords(from: "youtube", with: report.records, missing: missing)
                }
                youtubeStatus = missing.isEmpty
                    ? .done(count: report.records.count)
                    : .partial(count: report.records.count, missing: missing)
            } catch {
                guard !Task.isCancelled, AccountScope.current == owner, !isDisconnectingAll else { return }
                youtubeStatus = Self.status(after: error)
            }
        }
    }

    /// Erases everything read from YouTube, and optionally ends the grant.
    ///
    /// **Two controls rather than one, because they answer different
    /// questions.** "I regret this import" and "I want Google to stop trusting
    /// this app" are not the same wish, and offering only the second makes
    /// somebody revoke a connection they were happy with in order to clear a
    /// distillation they were not. YouTube's Developer Policies treat them
    /// separately too: III.E.4.g is a deletion request, III.D.2.c.1 is
    /// revocation through the client, and both carry 7 calendar days.
    ///
    /// **The server first, and the local state only if it agreed.** Same trade
    /// as the biographics rows: Postgres is the record, so nothing is shown as
    /// gone that is not gone. A device that cleared its own copy on a failed
    /// request would show an erased source while the rows sat on the server —
    /// which is precisely the state the user asked not to be in, wearing the
    /// appearance of success.
    ///
    /// Revocation is the exception and runs *first*, unconditionally: it throws
    /// away the token, and a token we have thrown away cannot be used for a
    /// retry we are not going to offer.
    func deleteYouTube(revoking: Bool) {
        guard !youtubeStatus.isRunning, !isDisconnectingAll else { return }
        #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
        try? PendingHealthReplayStore.forAccount(AccountScope.current).removeSummary("youtube")
        PersonalityImportWindow.unstagedSources.remove("youtube")
        #endif
        youtubeStatus = .running
        runImport("youtube") { [self] in
            if revoking { await googleOAuth.revoke() }
            guard !Task.isCancelled else { return }
            let archiveFailure = await RawArchive.shared.eraseCurrentAccount(source: .youtube)
            guard !Task.isCancelled else { return }
            let sourceFailure = await SyncService.shared.deleteSource("youtube")
            guard !Task.isCancelled else { return }
            if let failure = archiveFailure ?? sourceFailure {
                // Nothing local has changed, so the source still reads as
                // connected — which is true, and is why this is surfaced rather
                // than swallowed.
                //
                // **Through `saveError`, not only `youtubeStatus`.** The status
                // is drawn on the source's card in the garden, and this button
                // is on the dashboard — somebody who taps delete here would
                // watch the row disappear from the dialog and be told nothing.
                // `saveError` is the one banner `AppShell` draws over every tab.
                // A deletion the user asked for and did not get is the last
                // failure in this app that should be quiet.
                youtubeStatus = .failed(message: failure)
                saveError = "Couldn't delete your YouTube data — \(failure)"
                return
            }

            records.removeAll { $0.source == "youtube" }
            knownConnections.remove("youtube")
            #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
            profileChanged()
            #endif
            ConnectionStore.save(knownConnections)
            RecordStore.save(records)
            recomputeDerived()
            youtubeStatus = .idle

            // The card is rebuilt from what is left. It carries no YouTube
            // subjects either way — see `publishDiscoveryCard` — but it does
            // carry a `record_count`-shaped view of this person, and leaving a
            // stale one behind is the same class of mistake as leaving the rows.
            publishDiscoveryCard()
        }
    }

    /// Apple Podcasts, through the media library. Shaped like Apple Music
    /// because it is the same framework family and the same one system dialog.
    func distillPodcasts() {
        guard !podcastStatus.isRunning, !isDisconnectingAll else { return }
        podcastStatus = .running
        let owner = AccountScope.current
        runImport("apple_podcasts") { [self] in
            defer { Task(priority: .utility) { await RawArchive.shared.flushReplayArchives() } }
            do {
                let report = try await PodcastDistiller().distill()
                guard !Task.isCancelled, AccountScope.current == owner, !isDisconnectingAll else { return }
                replaceRecords(from: "apple_podcasts", with: report.records)
                podcastStatus = report.archiveStaged
                    ? .done(count: report.records.count)
                    : .partial(count: report.records.count, missing: ["raw_archive"])
            } catch {
                guard !Task.isCancelled, AccountScope.current == owner else { return }
                podcastStatus = isDisconnectingAll ? .idle : .failed(message: Self.detail(of: error))
            }
        }
    }

    func distillAppleMusic() {
        guard !appleMusicStatus.isRunning, !isDisconnectingAll else { return }
        appleMusicStatus = .running
        runImport("apple_music") { [self] in
            let result = await AppleMusicDistiller().distill()
            guard !Task.isCancelled else { return }
            for batch in result.batches {
                replaceRecords(from: batch.source, with: batch.records, missing: batch.missing)
            }
            appleMusicStatus = result.status
        }
    }

    /// An error's sentence, with its identity attached in debug builds only.
    ///
    /// MusicKit's `localizedDescription` for a token failure is "Failed to
    /// request developer token" and nothing else — the same string whether the
    /// App ID lacks the MusicKit service, the request never left the device, or
    /// Apple refused it. The domain and code are what tell those apart, and they
    /// are worth having while developing; they are not worth showing a tester,
    /// who can do nothing with `[ICError 4]` except mistrust the app.
    private static func detail(of error: Error) -> String {
#if DEBUG
        let nsError = error as NSError
        var line = error.localizedDescription
        line += "\n[\(nsError.domain) \(nsError.code)]"
        if let underlying = nsError.userInfo[NSUnderlyingErrorKey] as? NSError {
            line += " ← [\(underlying.domain) \(underlying.code)]"
        }
        if let reason = nsError.localizedFailureReason { line += "\n\(reason)" }
        return line
#else
        return error.localizedDescription
#endif
    }

    /// **A Health retry always runs, even though it cannot grant anything.**
    ///
    /// A guard here once refused to re-distil after an empty run, on the
    /// reasoning that HealthKit shows its permission sheet only once so nothing
    /// could change. True of the *permission* and wrong about the *point*: the
    /// sequence that matters is read the message, go and turn the categories on
    /// in Health, come back and tap. Blocking the retry breaks precisely the
    /// person who did what they were told.
    func distillHealth() {
        #if !WRITTEN_CAMPUS_STUDENT
        guard !healthStatus.isRunning, !isDisconnectingAll else { return }
        healthStatus = .running
        // Stamped here, on the main actor, at the moment the tap is handled —
        // the distiller cannot see this and the gap between the two is the
        // thing under suspicion. See `HealthKitDistiller.requestAuthorization`.
        let requestedAt = Date()
        let owner = AccountScope.current
        runImport("health") { [self] in
            do {
                // Off the main actor deliberately. This class is `@MainActor`,
                // so an unqualified `Task` inherits it and every HealthKit await
                // suspends the main thread — which is how a stuck permission
                // request wedged the whole app, timeout included: the timeout
                // fired on a background task but could never resume `distill()`,
                // because resuming it needed the main thread the request was
                // holding.
                let newRecords = try await Task.detached(priority: .userInitiated) {
                    try await HealthKitDistiller().distill(requestedAt: requestedAt)
                }.value
                guard !Task.isCancelled, AccountScope.current == owner, !isDisconnectingAll else { return }

                // HealthKit reports a declined read as no data rather than as an
                // error, so a zero-record distill is the one case worth naming —
                // otherwise the branch grows on an empty permission and the user
                // is told nothing. **That check now lives in the distiller**,
                // which is the only place that knows whether the user was ever
                // shown the sheet, and so the only place that can say which of
                // the two empty results this is. It arrives through `catch`.

                // Keep the workouts and the daily and hourly summaries that HealthKit returned.
                let extracted = newRecords.filter { Self.healthKeptTypes.contains($0.dataType) }
                knownConnections.insert("health")
                replaceRecords(from: "health", with: extracted)
                pushDemographics(from: extracted)

                healthStatus = .done(count: newRecords.count)
            } catch {
                guard !Task.isCancelled, AccountScope.current == owner, !isDisconnectingAll else { return }
                healthStatus = .failed(message: error.localizedDescription)
            }
        }
        #endif
    }

    /// The HealthKit rows that outlive the distillation that produced them.
    ///
    /// **Everything, and the list survives being complete.** It could be deleted
    /// now that it excludes nothing, and should not be: it is the gate a future
    /// HealthKit type has to pass. Reading a new type and having it kept, synced
    /// and exported by default is how a permission sheet grows without anybody
    /// deciding it should, and this app's rule is that the sheet lists only what
    /// is actually read.
    ///
    /// Kept is not the same as uploaded. `biological_sex` is here and is refused
    /// at the wire by `SyncService.localOnlyTypes` — it is a protected
    /// characteristic, nothing downstream asks for it, and `public.users.sex`
    /// already means the gender somebody *chose*.
    private static let healthKeptTypes: Set<String> = [
        "age", "biological_sex", "workout", "activity_day", "activity_hour"
    ]

    private func applyLifestyle(_ summary: LifestyleHighlights.Summary) {
        guard chronotype != summary.chronotype || hourlyActivity != summary.hourlyActivity
                || sports != summary.sports || averageDailySteps != summary.averageDailySteps else { return }
        chronotype = summary.chronotype
        hourlyActivity = summary.hourlyActivity
        sports = summary.sports
        averageDailySteps = summary.averageDailySteps
        LifestyleStore.save(summary)
    }

    /// The birth year up to the user object, where it is the only copy.
    ///
    /// Health rows are never uploaded, so without this a restored account would
    /// know a person's music and not their age. `birth_year` rather than a date:
    /// `HealthKitDistiller` deliberately keeps only the year, and uploading more
    /// precision than the app itself holds would be inventing it.
    ///
    /// **It used to send `sex` as well, and that was a live bug.** `users.sex`
    /// is written by two things in the same vocabulary meaning different
    /// things: the gender step, through `Identity.columnValue`, records the
    /// gender somebody *chose*, and this recorded what the Health app says
    /// their biological sex is. Last write wins, and Health re-distills every
    /// time it is connected — so HealthKit would eventually overwrite a chosen
    /// gender, silently and repeatedly. Somebody who selected Female and later
    /// connected Apple Health could find the column flipped, which corrupted
    /// the dashboard's gender row and, once the icebreaker started reading it,
    /// would have misgendered them to a match every time the thread opened.
    ///
    /// So **`users.sex` now means the gender they chose and nothing else.** The
    /// `biological_sex` record is still distilled and still in
    /// `distilled_records` for anything that genuinely wants biological sex,
    /// which is a different question and should have to ask for it by name.
    private func pushDemographics(from records: [DistilledRecord]) {
        let birthYear = records
            .first { $0.dataType == "age" }?
            .extraValue("birth_year")
            .flatMap(Int.init)

        guard let birthYear else { return }
        Task.detached(priority: .utility) {
            await SyncService.shared.pushUserObject(birthYear: birthYear)
        }
    }

    func distillCalendar() {
        distillCalendarSource("apple_calendar", status: \.calendarStatus) {
            try await CalendarDistiller().distill()
        }
    }

    func distillGoogleCalendar() {
        distillCalendarSource("google_calendar", status: \.googleCalendarStatus,
                              emptyMessage: "No events in that Google Calendar.") {
            try await GoogleCalendarDistiller(oauth: self.googleCalendarOAuth).distill()
        }
    }

    /// **Outlook, which is the third calendar and the second one that can fail
    /// for a reason the person cannot fix.**
    ///
    /// Duolingo archives the provider response before creating learning rows.
    func distillDuolingo() {
        guard sourceTasks["duolingo"] == nil, !isDisconnectingAll else { return }
        let owner = AccountScope.current
        let previous = records.filter { $0.source == "duolingo" }
        duolingoStatus = .running
        runImport("duolingo") { [self] in
            do {
                let result = try await DuolingoDistiller().distill(previous: previous)
                guard !Task.isCancelled, AccountScope.current == owner, !isDisconnectingAll else { return }
                saveDuolingoRecords(result, reportsStatus: true)
            } catch {
                guard !Task.isCancelled, AccountScope.current == owner else { return }
                if case DuolingoDistiller.DuolingoError.cancelled = error {
                    duolingoStatus = .idle
                } else {
                    duolingoStatus = isDisconnectingAll || error is CancellationError ? .idle : Self.status(after: error)
                }
            }
        }
    }

    func refreshDuolingoIfDue() {
        #if WRITTEN_CAMPUS_PROFILE
        // Even unchanged batches advance the source timestamp, invalidating
        // an import with one-time consent. Explicit reconnects stay available.
        guard !isHydrating, personality == nil else { return }
        #if WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS
        guard !campusAnchors.offers.contains(where: { $0.source == "duolingo" }) else { return }
        #endif
        #endif
        guard sourceTasks["duolingo"] == nil, !isDisconnectingAll, DuolingoDistiller.isDue else { return }
        let owner = AccountScope.current
        let previous = records.filter { $0.source == "duolingo" }
        runImport("duolingo") { [self] in
            guard let result = await DuolingoDistiller.refresh(previous: previous, owner: owner),
                  !Task.isCancelled, AccountScope.current == owner, !isDisconnectingAll else { return }
            saveDuolingoRecords(result, reportsStatus: false)
        }
    }

    private func saveDuolingoRecords(_ result: DuolingoDistiller.ImportResult, reportsStatus: Bool) {
        let missing = result.archiveStaged ? [] : ["raw_archive"]
        replaceRecords(from: "duolingo", with: result.records, missing: missing)
        if reportsStatus {
            duolingoStatus = missing.isEmpty
                ? .done(count: result.records.count)
                : .partial(count: result.records.count, missing: missing)
        }
        if result.archiveStaged {
            Task(priority: .utility) { await RawArchive.shared.flushReplayArchives() }
        }
    }

    func distillTwitch(archive: Bool = false) {
        guard !twitchStatus.isRunning, !isDisconnectingAll else { return }
        let owner = AccountScope.current
        twitchStatus = .running
        runImport("twitch") { [self] in
            do {
                let newRecords = try await TwitchDistiller().distill(owner: owner, archive: archive)
                try Task.checkCancellation()
                guard AccountScope.current == owner, !isDisconnectingAll else { return }
                replaceRecords(from: "twitch", with: newRecords)
                twitchStatus = .done(count: newRecords.count)
            } catch {
                guard !Task.isCancelled, AccountScope.current == owner else { return }
                if case TwitchDistiller.TwitchError.cancelled = error {
                    twitchStatus = .idle
                } else {
                    twitchStatus = isDisconnectingAll || error is CancellationError ? .idle : Self.status(after: error)
                }
            }
        }
    }

    /// **Safari**: Safari's own Export screen, then the exported file — see
    /// `SafariHistoryDistiller`. Read once; there is nothing to refresh from.
    func distillSafari(token: UUID? = nil) {
        guard !safariStatus.isRunning, !isDisconnectingAll else { return }
        safariStatus = .running
        runImport("safari") { [self] in
            do {
                let distiller = SafariHistoryDistiller()
                let newRecords: [DistilledRecord]
                if let token { newRecords = try await distiller.distill(token: token) } else { newRecords = try await distiller.distill() }
                guard !Task.isCancelled else { return }
                replaceRecords(from: "safari", with: newRecords)
                safariStatus = .done(count: newRecords.count)
            } catch SafariHistoryDistiller.SafariError.cancelled {
                guard !Task.isCancelled else { return }
                safariStatus = .idle
            } catch {
                guard !Task.isCancelled else { return }
                safariStatus = Self.status(after: error)
            }
        }
    }

    /// A Safari transfer that arrived with nobody waiting — started from
    /// Safari's side — imported as soon as the app is active.
    func importSafariIfDelivered() {
        if let token = SafariImportBroker.shared.takeUnsolicited() { distillSafari(token: token) }
    }

    /// **App Store**: which of the fifty listed popular games are installed —
    /// see `AppStoreDistiller`. Instant and on the phone; a short pause keeps
    /// the watering visible, as a real read would.
    func distillAppStore() {
        guard !appStoreStatus.isRunning, !isDisconnectingAll else { return }
        appStoreStatus = .running
        runImport("app_store") { [self] in
            try? await Task.sleep(nanoseconds: 1_200_000_000)
            guard !Task.isCancelled else { return }
            do {
                let newRecords = try AppStoreDistiller().distill()
                replaceRecords(from: "app_store", with: newRecords)
                appStoreStatus = .done(count: newRecords.count)
            } catch {
                appStoreStatus = Self.status(after: error)
            }
        }
    }

    private func distillSteam() {
        guard !steamStatus.isRunning, !isDisconnectingAll else { return }
        let owner = AccountScope.current
        steamStatus = .running
        runImport("steam") { [self] in
            do {
                let result = try await SteamDistiller().distill(owner: owner, archive: AppConfig.internalAPIReplayEnabled)
                try Task.checkCancellation()
                guard AccountScope.current == owner, !isDisconnectingAll else { return }
                if result.missing.isEmpty {
                    replaceRecords(from: "steam", with: result.records)
                    steamStatus = .done(count: result.records.count)
                } else {
                    steamStatus = .partial(count: result.records.count, missing: result.missing)
                }
            } catch {
                guard !Task.isCancelled, AccountScope.current == owner else { return }
                if case SteamDistiller.SteamError.cancelled = error {
                    steamStatus = .idle
                } else {
                    steamStatus = isDisconnectingAll || error is CancellationError ? .idle : Self.status(after: error)
                }
            }
        }
    }

    private func cancelPhotoAnalysis() {
        #if WRITTEN_CAMPUS_STUDENT
        showsCampusPhotos = false
        #endif
        photoAnalysisTask?.cancel()
        photoAnalysisTask = nil
        photoSummaryUpload?.cancel()
        photoSummaryUpload = nil
        photosStatus = .idle
    }

    private func resumePhotoAnalysisIfNeeded() {
        #if WRITTEN_CAMPUS_STUDENT
        guard !isHydrating, !isDisconnectingAll, knownConnections.contains("photos") else { return }
        // Never synthesize a new selection on an upgrade or a new device.
        LibraryPhotoUploader.resumeIfOwed()
        #else
        guard !isHydrating, !isDisconnectingAll, photoAnalysisTask == nil, photoSummaryUpload == nil,
              knownConnections.contains("photos"), PhotosDistiller.hasAccess,
              LibraryPhotoUploader.needsInventory(owner: AccountScope.current) else { return }
        distillPhotos(resuming: true)
        #endif
    }

    #if WRITTEN_CAMPUS_STUDENT
    func connectCampusPhotos(_ selection: CampusPhotos, owner: String) {
        guard AccountScope.current == owner, SupabaseAuth.storedUserID == owner,
              photoAnalysisTask == nil, !photosStatus.isRunning, !isDisconnectingAll else { return }
        let disconnects = distillationCleared
        photosStatus = .running
        photoAnalysisTask = Task(priority: .utility) {
            defer { if !Task.isCancelled { photoAnalysisTask = nil } }
            do {
                try await CampusEnrollment.requireActiveRoute(owner: owner)
                let images = try await PhotosDistiller.inventory(selection: selection)
                guard !Task.isCancelled, AccountScope.current == owner, !isDisconnectingAll,
                      distillationCleared == disconnects else { return }
                #if WRITTEN_CAMPUS_ANCHORS
                guard let nonce = LibraryPhotoUploader.startAfterImport(owner: owner, selection: selection)
                else { throw CancellationError() }
                campusAnchors.connect("photos", owner: owner, selection: nonce, photoIDs: selection.identifiers)
                replaceRecords(from: "photos", with: [PhotosDistiller.inventoryRecord(count: images.count, sample: nonce)])
                #else
                LibraryPhotoUploader.startAfterImport(owner: owner, selection: selection)
                replaceRecords(from: "photos", with: [PhotosDistiller.inventoryRecord(count: images.count)])
                #endif
                photosStatus = .done(count: images.count)
                notifyConnection("photos", owner: owner)
            } catch {
                guard !Task.isCancelled, AccountScope.current == owner else { return }
                photosStatus = isDisconnectingAll || distillationCleared != disconnects ? .idle : Self.status(after: error)
            }
        }
        keepGoingOffScreen("photos")
    }
    #else
    /// Connect as soon as a readable library exists. The pilot records one
    /// inventory row. No later photo summary can restart a running analysis.
    func distillPhotos(resuming: Bool = false) {
        guard photoAnalysisTask == nil, !photosStatus.isRunning, !isDisconnectingAll else { return }
        let owner = AccountScope.current
        let disconnects = distillationCleared
        photosStatus = .running
        photoAnalysisTask = Task(priority: .utility) {
            defer { if !Task.isCancelled { photoAnalysisTask = nil } }
            do {
                let connected = knownConnections.contains("photos")
                let images = try await PhotosDistiller.inventory(replacing: connected)
                guard !Task.isCancelled, AccountScope.current == owner, !isDisconnectingAll,
                      distillationCleared == disconnects else { return }
                LibraryPhotoUploader.startAfterImport(owner: owner, resuming: resuming)
                #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
                let recordInventory = !connected || !resuming
                #else
                let recordInventory = !connected
                #endif
                if recordInventory {
                    replaceRecords(from: "photos", with: [PhotosDistiller.inventoryRecord(count: images.count)])
                }
                photosStatus = .done(count: images.count)
                if !resuming { notifyConnection("photos", owner: owner) }
                #if !WRITTEN_INTERNAL_RECALL && !WRITTEN_CAMPUS_STUDENT
                let newRecords = try await PhotosDistiller().distill(owner: owner, images: images)
                guard !Task.isCancelled, AccountScope.current == owner, !isDisconnectingAll,
                      distillationCleared == disconnects else { return }
                replaceRecords(from: "photos", with: newRecords)
                photosStatus = .done(count: newRecords.count)
                LibraryPhotoUploader.finishVision(owner: owner)
                #endif
            } catch {
                guard !Task.isCancelled, AccountScope.current == owner else { return }
                photosStatus = isDisconnectingAll || distillationCleared != disconnects ? .idle : Self.status(after: error)
            }
        }
    }

    #endif

    /// Signs in on the service's own page with
    /// the login kept on this phone; reconnecting asks for it again, so a
    /// changed password can be put right. See `StreamingConnector`.
    func distillStreaming(_ source: String) {
        guard !isDisconnectingAll, Modality.owning(source: source)?.sources.contains(source) == true,
              !status(for: source).isRunning else { return }
#if DEBUG
        if source == "disney_plus", DebugLaunch.usesDisneyDesktopBrowser,
           DisneyDesktopSession.Configuration.isPaired {
            distillDisneyDesktop()
            return
        }
#endif
        setStreamingStatus(source, .running)
        runImport(source) { [self] in
            do {
                let hadLogin = StreamingCredentials.read(source) != nil
                let report = try await StreamingDistiller(service: source)
                    .distill(askAgain: hadLogin && returnedSources.contains(source))
                guard !Task.isCancelled else { return }
                replaceRecords(from: source, with: report.records, missing: report.missing)
                if report.missing.isEmpty {
                    setStreamingStatus(source, .done(count: report.records.count))
                } else {
                    let count = report.records.filter { $0.dataType != "history_scan" }.count
                    setStreamingStatus(source, .partial(count: count, missing: report.missing))
                }
            } catch WebHistoryImporter.ImportError.cancelled {
                guard !Task.isCancelled else { return }
                setStreamingStatus(source, .idle)
            } catch {
                guard !Task.isCancelled else { return }
                setStreamingStatus(source, Self.status(after: error))
            }
        }
    }

#if DEBUG
    private func distillDisneyDesktop() {
        guard AppConfig.internalAPIReplayEnabled, let owner = SupabaseAuth.storedUserID,
              disneyDesktopTask == nil, !isDisconnectingAll else { return }
        let browser = DisneyDesktopBrowserModel()
        disneyDesktopBrowser = browser
        disneyPlusStatus = .running
        disneyDesktopTask = Task {
            defer {
                disneyDesktopTask = nil
                disneyDesktopBrowser = nil
            }
            do {
                let report = try await StreamingDistiller(service: "disney_plus").distillDisneyDesktop(owner: owner, browser: browser)
                guard SupabaseAuth.storedUserID == owner, !isDisconnectingAll, !Task.isCancelled else { return }
                replaceRecords(from: "disney_plus", with: report.records, missing: report.missing)
                let count = report.records.filter { $0.dataType != "history_scan" }.count
                disneyPlusStatus = .partial(count: count, missing: report.missing)
            } catch {
                guard SupabaseAuth.storedUserID == owner, !isDisconnectingAll else { return }
                disneyPlusStatus = Task.isCancelled ? .idle : Self.status(after: error)
            }
        }
    }

    func cancelDisneyDesktop() {
        guard disneyDesktopBrowser?.isSaving == false else { return }
        disneyDesktopBrowser = nil
        disneyDesktopTask?.cancel()
    }
#endif

    func distillAccountOrders(source: OrderHistorySource, in container: UIView) {
        guard orderImportTask == nil, !status(for: source.rawValue).isRunning, !isDisconnectingAll else { return }
        guard let owner = SupabaseAuth.storedUserID else {
            setStreamingStatus(source.rawValue, .failed(message: "Sign in to Written to save your \(source.name) history."))
            return
        }
        setStreamingStatus(source.rawValue, .running)
        activeOrderSource = source
        orderAuthenticated = false
        orderImportRun = nil
        orderImportProgress = nil
        StreamingCredentials.delete(source.rawValue)
        orderImportTask = Task {
            var background: ContinuedWork?
            var cancelCollection: (() -> Void)?
            var batchesRead = 0
            var capturedPets: [DistilledRecord] = []
            var uploadConfirmed = false
            let signInTime = BackgroundTime.begin("connect-\(source.rawValue)-sign-in")
            defer {
                background?.end(success: uploadConfirmed)
                cancelCollection = nil
                signInTime.end()
                orderImportTask = nil
            }
            var run: UUID?
            let collection = Task {
                try await StreamingDistiller.collectAccountOrders(source: source, in: container) { event in
                    guard self.isOrderImportActive(owner: owner) else { throw CancellationError() }
                    switch event.kind {
                    case .authenticated:
                        guard run == nil else { return }
                        guard self.orderImportSheet == source else { throw CancellationError() }
                        let capture = try await RawArchive.shared.beginOrders(owner: owner, source: source)
                        guard !Task.isCancelled, self.isOrderImportActive(owner: owner), self.orderImportSheet == source else {
                            try? await RawArchive.shared.interruptOrders(run: capture, owner: owner, source: source)
                            throw CancellationError()
                        }
                        run = capture
                        self.orderImportRun = capture
                        self.orderAuthenticated = true
                        self.orderImportProgress = OrderImportProgress()
                        background = ContinuedWork.begin(
                            source.rawValue, title: "Importing \(source.name)", subtitle: "Reading your account",
                            reportsProgress: true,
                            continues: source == .amazon && UIApplication.shared.applicationState == .active
                        ) { cancelCollection?() }
                        signInTime.end()
                        self.orderImportSheet = nil
                    case .needsForeground:
                        background?.report(0, subtitle: "Open Written to continue")
                    case .orders:
                        guard let run, let purchases = event.orders else {
                            throw WebHistoryImporter.ImportError.failed("Written received an incomplete \(source.name) batch.")
                        }
                        let added = try await RawArchive.shared.appendOrders(purchases, run: run, owner: owner, source: source)
                        guard self.isOrderImportActive(owner: owner), var progress = self.orderImportProgress else {
                            throw CancellationError()
                        }
                        batchesRead += 1
                        let madeProgress = 1 - 1 / (1 + Double(batchesRead) / 6)
                        background?.report(0.85 * madeProgress, subtitle: "\(progress.count + added.count) records captured")
                        if !added.isEmpty {
                            progress.count += added.count
                            let pets = StreamingDistiller.savedPetRows(added, source: source, collectedAt: Date())
                            capturedPets += pets
                            progress.petCount += pets.count
                            if source.includesPetProfiles {
                                progress.recentPurchases = Array((progress.recentPurchases + added).suffix(3))
                            }
                            self.orderImportProgress = progress
                        }
                    }
                }
            }
            cancelCollection = { collection.cancel() }
            do {
                let result = try await withTaskCancellationHandler {
                    try await collection.value
                } onCancel: {
                    collection.cancel()
                }
                guard let run, isOrderImportActive(owner: owner) else { throw CancellationError() }
                orderImportProgress?.phase = .preparing
                background?.report(0.9, subtitle: "Preparing the CSV")
                try await RawArchive.shared.finishOrders(
                    run: run, owner: owner, source: source, coverage: result.snapshot.coverage,
                    expectedCount: result.snapshot.orders.count
                )
                guard isOrderImportActive(owner: owner) else { return }

                var orders = result.records
                let missing = orderMissing(result.snapshot.coverage)
                if !missing.isEmpty {
                    orders += previousOrderRecords(source: source, excluding: orders).filter {
                        return result.snapshot.coverage != .profilesUnverified || $0.dataType == "pet"
                    }
                }
                replaceRecords(from: source.rawValue, with: orders, missing: missing)
                setStreamingStatus(source.rawValue, .partial(
                    count: result.snapshot.orders.count, missing: missing + ["cloud archive upload"]
                ))
                background?.report(0.95, subtitle: "Saving the CSV")
                await saveOrderArchive(run: run, source: source, owner: owner)
                let archive = orderArchives[source]
                uploadConfirmed = archive?.isForRun(run, source: source) == true && archive?.saved == true
            } catch {
                guard AccountScope.current == owner, !isDisconnectingAll else { return }
                if let run, isOrderImportActive(owner: owner) {
                    orderImportProgress?.phase = .interrupted("The scan stopped before it could finish.")
                    do {
                        try await RawArchive.shared.interruptOrders(run: run, owner: owner, source: source)
                    } catch {
                        orderImportProgress?.phase = .interrupted("The CSV could not be prepared. Written will retry from this device.")
                    }
                    if source.includesPetProfiles, !capturedPets.isEmpty {
                        let existing = previousOrderRecords(source: source, excluding: capturedPets)
                        replaceRecords(from: source.rawValue, with: existing + capturedPets, missing: ["remaining account history"])
                    }
                    setStreamingStatus(source.rawValue, Self.status(after: error))
                    await saveOrderArchive(run: run, source: source, owner: owner)
                } else {
                    setStreamingStatus(source.rawValue, error is CancellationError ? .idle : Self.status(after: error))
                }
            }
        }
    }

    private func previousOrderRecords(source: OrderHistorySource, excluding captured: [DistilledRecord]) -> [DistilledRecord] {
        let keys = Set(captured.map { "\($0.dataType)|\($0.itemID)" })
        let legacyPets = Set(captured.filter { $0.dataType == "pet" }.map { "\($0.name)|\($0.creator)" })
        return records.filter { record in
            record.source == source.rawValue && !keys.contains("\(record.dataType)|\(record.itemID)")
                && (record.dataType != "pet" || !legacyPets.contains(record.itemID))
        }
    }

    private func orderMissing(_ coverage: AmazonOrderSnapshot.Coverage) -> [String] {
        switch coverage {
        case .advertisedYears, .accountHistory: return []
        case .visibleRange: return ["older order history"]
        case .interrupted: return ["remaining account history"]
        case .profilesUnverified: return ["pet profiles"]
        }
    }

    private func isOrderImportActive(owner: String) -> Bool {
        !Task.isCancelled && AccountScope.current == owner && !isDisconnectingAll && orderImportTask?.isCancelled == false
    }

    private func saveOrderArchive(run: UUID, source: OrderHistorySource, owner: String) async {
        await refreshOrderArchives()
        await RawArchive.shared.flushReplayArchives()
        await refreshOrderArchives()
        guard let status = orderArchives[source], status.isForRun(run, source: source), !status.saved else { return }
        try? await Task.sleep(for: .seconds(2))
        guard isOrderImportActive(owner: owner), orderArchives[source]?.saved == false else { return }
        await RawArchive.shared.flushReplayArchives()
        await refreshOrderArchives()
    }

    func refreshOrderArchives() async {
        guard AppConfig.internalAPIReplayEnabled, let owner = SupabaseAuth.storedUserID, !isDisconnectingAll else { return }
        let disconnects = distillationCleared
        for source in OrderHistorySource.allCases {
            let archive = await RawArchive.shared.orderArchiveStatus(for: owner, source: source)
            guard !Task.isCancelled, AccountScope.current == owner, !isDisconnectingAll,
                  disconnects == distillationCleared else { return }
            if orderArchives[source] != archive { orderArchives[source] = archive }
            if orderImportProgress != nil, activeOrderSource == source, currentOrderArchive != nil {
                orderImportProgress = nil
            }
            if let archive, !status(for: source.rawValue).isRunning {
                var missing = orderMissing(archive.coverage)
                if (archive.portraitFailures ?? 0) > 0 { missing.append("pet portraits") }
                if !archive.saved { missing.append("cloud archive upload") }
                let status: SourceStatus = missing.isEmpty
                    ? .done(count: archive.count) : .partial(count: archive.count, missing: missing)
                if self.status(for: source.rawValue) != status {
                    setStreamingStatus(source.rawValue, status)
                    // Match the current run, including a queued upload that
                    // just finished. Restoring an older archive stays silent.
                    if activeOrderSource == source, currentOrderArchive == archive, archive.saved {
                        notifyConnection(source.rawValue, owner: owner)
                    }
                }
            }
        }
    }

    func closeOrderImport() {
        if !orderAuthenticated { orderImportTask?.cancel() }
    }

    private func resetOrderImport() {
        orderImportTask?.cancel()
        orderAuthenticated = false
        orderImportRun = nil
        orderImportProgress = nil
        activeOrderSource = nil
        orderArchives = [:]
        amazonStatus = .idle
        chewyStatus = .idle
        petsmartStatus = .idle
    }

    private func setStreamingStatus(_ source: String, _ status: SourceStatus) {
        switch source {
        case "crunchyroll": crunchyrollStatus = status
        case "chewy": chewyStatus = status
        case "amazon": amazonStatus = status
        case "petco": petcoStatus = status
        case "disney_plus": disneyPlusStatus = status
        case "hulu": huluStatus = status
        case "prime_video": primeVideoStatus = status
        case "hbo_max": hboMaxStatus = status
        case "petsmart": petsmartStatus = status
        default: break
        }
    }

    /// The weekly refresh of a kept streaming login, from `AppShell` when the
    /// app comes to the foreground. Silent: no watering, no status, nothing on
    /// screen if it cannot finish alone.
    func refreshStreamingIfDue() {
        guard !isDisconnectingAll else { return }
        // A tester's photo upload that iOS cut short carries on.
        LibraryPhotoUploader.resumeIfOwed()
        resumePhotoAnalysisIfNeeded()
        #if WRITTEN_CAMPUS_PROFILE
        // The frozen photo set tolerates later transfers. Other source
        // timestamps are part of the sealed report, including on relaunch.
        guard !isHydrating, personality == nil else { return }
        #endif
        guard !isDistilling else { return }
        refreshDuolingoIfDue()
        for source in StreamingCredentials.services {
            if AppConfig.internalAPIReplayEnabled, OrderHistorySource(rawValue: source) != nil { continue }
            guard Modality.owning(source: source)?.sources.contains(source) == true,
                  StreamingCredentials.isDue(source) else { continue }
            runImport(source) { [self] in
                if let report = await StreamingDistiller(service: source).refresh(), !Task.isCancelled {
                    replaceRecords(from: source, with: report.records, missing: report.missing)
                }
            }
        }
    }

    private func connectXArchive() {
        guard AppConfig.xReplayEnabled, !twitterStatus.isRunning, !isDisconnectingAll,
              let owner = SupabaseAuth.storedUserID else { return }
        twitterStatus = .running
        StreamingCredentials.delete("twitter")
        runImport("twitter") { [self] in
            do {
                let entry = try await XDistiller(oauth: xOAuth).collect(owner: owner)
                guard !Task.isCancelled, AccountScope.current == owner, !isDisconnectingAll else { return }
                let result = await XReplayStore.shared.flush(owner: owner, expecting: entry.capture.runID)
                guard result != .discarded else { throw XReplaySnapshot.Failure.archiveInterrupted }
                try Task.checkCancellation()
                guard AccountScope.current == owner, !isDisconnectingAll else { return }
                applyXArchiveStatus(entry, uploaded: result == .saved)
            } catch {
                guard !Task.isCancelled, AccountScope.current == owner else { return }
                twitterStatus = isDisconnectingAll || error is CancellationError ? .idle : Self.status(after: error)
            }
        }
    }

    func refreshXArchive() {
        connectXArchive()
        keepGoingOffScreen("twitter")
    }

    func disconnectXArchive() {
        guard AppConfig.xReplayEnabled, !twitterStatus.isRunning, !isDisconnectingAll,
              let owner = SupabaseAuth.storedUserID else { return }
        twitterStatus = .running
        runImport("twitter") { [self] in
            await xOAuth.revoke()
            guard !Task.isCancelled else { return }
            do {
                try await XReplayStore.shared.erase(owner: owner)
                guard !Task.isCancelled, AccountScope.current == owner else { return }
                xArchiveAccount = nil
                knownConnections.remove("twitter")
                ConnectionStore.save(knownConnections)
                #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
                profileChanged()
                #endif
                recomputeDerived()
                twitterStatus = .idle
            } catch {
                guard !Task.isCancelled, AccountScope.current == owner else { return }
                twitterStatus = .failed(message: Self.detail(of: error))
            }
        }
    }

    func retryXArchive() async {
        guard AppConfig.xReplayEnabled, !isDisconnectingAll, !twitterStatus.isRunning,
              let owner = SupabaseAuth.storedUserID else { return }
        let disconnects = distillationCleared
        let entry = await XReplayStore.shared.pendingReport(owner: owner)
        let result = await XReplayStore.shared.flush(owner: owner, expecting: entry?.capture.runID)
        guard result == .saved, let entry, AccountScope.current == owner,
              !isDisconnectingAll, !twitterStatus.isRunning, disconnects == distillationCleared else { return }
        let finishing = twitterStatus.count != nil
        applyXArchiveStatus(entry, uploaded: true)
        if finishing { notifyConnection("twitter", owner: owner) }
    }

    private func applyXArchiveStatus(_ entry: XReplaySnapshot.Entry, uploaded: Bool) {
        guard let report = entry.report else { return }
        xArchiveAccount = entry.capture.username
        if uploaded {
            knownConnections.insert("twitter")
            ConnectionStore.save(knownConnections)
            #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
            profileChanged()
            #endif
            recomputeDerived()
        }
        let missing = report.shortfalls.map { "x_\($0.endpoint.rawValue)" }
            + (uploaded ? [] : ["raw_archive"])
        twitterStatus = missing.isEmpty ? .done(count: report.count) : .partial(count: report.count, missing: missing)
    }

    func distillOutlookCalendar() {
        distillCalendarSource("outlook_calendar", status: \.outlookCalendarStatus,
                              emptyMessage: "No events in that Outlook calendar.") {
            try await OutlookCalendarDistiller(oauth: self.outlookCalendarOAuth).distill()
        }
    }

    private func distillCalendarSource(
        _ source: String, status: ReferenceWritableKeyPath<DistillViewModel, SourceStatus>,
        emptyMessage: String? = nil, load: @escaping () async throws -> CalendarImportReport
    ) {
        guard !self[keyPath: status].isRunning, !isDisconnectingAll else { return }
        self[keyPath: status] = .running
        let owner = AccountScope.current
        runImport(source) { [self] in
            defer { Task(priority: .utility) { await RawArchive.shared.flushReplayArchives() } }
            do {
                let report = try await load()
                guard !Task.isCancelled, AccountScope.current == owner, !isDisconnectingAll else { return }
                if let emptyMessage, !report.records.contains(where: { $0.dataType == "event" }) {
                    self[keyPath: status] = .failed(message: emptyMessage)
                    return
                }
                replaceRecords(from: source, with: report.records)
                self[keyPath: status] = report.archiveStaged
                    ? .done(count: report.records.count)
                    : .partial(count: report.records.count, missing: ["raw_archive"])
            } catch {
                guard !Task.isCancelled, AccountScope.current == owner else { return }
                self[keyPath: status] = isDisconnectingAll ? .idle : Self.status(after: error)
            }
        }
    }

    private func replaceRecords(
        from source: String,
        with newRecords: [DistilledRecord],
        missing: [String] = []
    ) {
        guard source == "user" || (!Task.isCancelled && !isDisconnectingAll) else { return }
        // **Reaching here is what "connected" means**, and it is deliberately
        // not "left some rows behind". A YouTube account with no likes and no
        // subscriptions distils perfectly and returns nothing; so does a
        // Podcasts library with nothing downloaded, which is the *normal* case
        // rather than an edge one. Inferring the connection from the row count
        // left those people with an ungrown branch, a prompt still asking for
        // the same modality, and no error to explain either — reported as the
        // flow never moving on.
        //
        // Calendar and Health never reach this line on an empty result: both
        // throw first, because for them an empty answer and a refused
        // permission are indistinguishable and saying so is right. That
        // difference is why this belongs here rather than in each distiller.
        if !knownConnections.contains(source) {
            knownConnections.insert(source)
            ConnectionStore.save(knownConnections)
        }
        records.removeAll { $0.source == source }
        // **A batch may carry rows belonging to another source, and they have to
        // replace rather than pile up.** The Apple Music subscription record
        // is one: it is produced by the Apple Music run but filed under `user`,
        // so that the subscription reads as a fact about the person rather than
        // as a library row. The line above only removes rows matching the source
        // being replaced, so every re-distill appended another identical copy —
        // measured at three in one real export, one per distillation, growing
        // forever with nothing on screen to show it.
        //
        // Keyed on the whole identity rather than the id alone, because item ids
        // are only unique within a source.
        let arriving = Set(newRecords.lazy
            .filter { $0.source != source }
            .map { "\($0.source)|\($0.dataType)|\($0.itemID)" })
        if !arriving.isEmpty {
            records.removeAll { arriving.contains("\($0.source)|\($0.dataType)|\($0.itemID)") }
        }
        // Freshly fetched rows know nothing of what the user struck off last
        // time, so the bans are re-applied here. Without this a re-distill
        // quietly resurrects everything they removed.
        let applied = newRecords.map(applyingBans)
        records += applied
        recomputeDerived(fallbackLifestyle: source == "health" ? .empty : nil)
        // The single point every source's records pass through, so one call here
        // keeps the device copy and the server copy honest about all of them.
        RecordStore.save(records)
        sync(source: source, records: applied, missing: missing)
    }

    private func queueMissingHealthSummaries(from snapshot: RestoreService.Snapshot, owner: String) {
        #if !WRITTEN_CAMPUS_STUDENT
        guard SupabaseAuth.storedUserID == owner, !isDisconnectingAll,
              snapshot.connectedSources.contains("health") else { return }
        let missing = PendingHealthReplayStore.missingSummaries(local: records, cloud: snapshot.records)
        guard !missing.isEmpty else { return }
        do {
            let store = try PendingHealthReplayStore.forAccount(owner)
            if try store.next() == nil {
                try store.stage(missing, updatesSignals: false)
            }
        } catch {
            syncFailure = "Couldn't queue the missing Apple Health summaries."
        }
        #endif
    }

    /// Retry previously captured activity without invoking HealthKit.
    func retryPendingHealthReplay() async {
        #if !WRITTEN_CAMPUS_STUDENT
        guard !isDisconnectingAll, let owner = SupabaseAuth.storedUserID,
              let store = try? PendingHealthReplayStore.forAccount(owner) else { return }
        do {
            guard try store.next() != nil else { return }
            let failure = await SyncService.shared.flushHealthReplay(owner: owner)
            guard AccountScope.current == owner, !isDisconnectingAll else { return }
            syncFailure = failure
        } catch {
            syncFailure = "Couldn't read the saved Apple Health upload."
        }
        #endif
    }

    /// Pushes the derived health figures on their own.
    ///
    /// They used to travel only as part of a distillation, which was fine while
    /// they were recomputed from records — anything that changed them changed
    /// the records too. Striking off a sport now changes the figures without
    /// touching a single record, so it needs its own way up.
    private func syncLifestyle() {
        #if !WRITTEN_CAMPUS_STUDENT
        let chronotype = self.chronotype
        let sports = self.sports
        let hourly = self.hourlyActivity
        let steps = self.averageDailySteps
        let owner = AccountScope.current

        runUpload(priority: .utility) {
            await SyncService.shared.pushHealthSignals(
                chronotype: chronotype,
                sports: sports,
                hourlyActivity: hourly,
                averageDailySteps: steps,
                expectedOwner: owner
            )
        }
        #endif
    }

    /// Struck-off entries follow the records up, so the server knows what the
    /// user rejected rather than re-learning it from a fresh distill.
    private func syncBans() {
        let snapshot = bans
        Task.detached(priority: .utility) { await SyncService.shared.pushBans(snapshot) }
    }

    /// Pushes what just landed, without the screen waiting on it.
    ///
    /// Detached and unawaited on purpose: the records are already on the device
    /// and the garden should grow the moment they arrive. A failed upload is
    /// something to retry, not something to hold the plant still for — and this
    /// is the one place every source's records pass through, so one call here
    /// covers all of them.
    ///
    /// **Health is no longer an exception, and the history is worth keeping.**
    /// It used to branch away from `push` and send only its derived figures, so
    /// `distilled_records` held zero rows with `source == "health"` for every
    /// account that had ever connected it — measured 2026-08-10 against five
    /// connected accounts and six `health_signals` rows. Nothing looked wrong,
    /// because the half that failed was the invisible half.
    ///
    /// The comment here used to explain that by saying the raw rows were "gone
    /// by the time this runs, discarded in `distillHealth`". They were not, and
    /// `distillHealth` is precisely the function that keeps them. The keep half
    /// of that change landed; the send half was never written, and this comment
    /// described the intention rather than the code.
    ///
    /// One row still stays behind: `SyncService.localOnlyTypes` withholds
    /// `health/biological_sex` at the wire, and `apply(_:)` carries it across a
    /// hydration so it survives more than one launch. It is a protected
    /// characteristic, `public.users.sex` already means the gender somebody
    /// *chose*, and its owner can still see it in their own export.
    ///
    /// **Revisit this at Phase 1.** The v0.3.1 contract wants HealthKit
    /// transfer gated on a recorded `fitness_connection` purpose grant, and
    /// `semantic_private.healthkit_use_grants` already exists to hold one —
    /// nothing in Swift writes it yet. This path is the legacy one, and it is
    /// what the typed envelopes replace.
    private func sync(source: String, records: [DistilledRecord], missing: [String] = []) {
        let chronotype = self.chronotype
        let sports = self.sports
        let hourly = self.hourlyActivity
        let steps = self.averageDailySteps

        let currentBans = bans
        let owner = AccountScope.current
        #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
        let ticket = source == "user" ? nil : profileImports.beginUpload(source: source)
        #if WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS
        if let ticket {
            campusAnchors.uploading(source, owner: owner, ticket: ticket,
                                    hasRecords: records.contains { $0.source == source })
        }
        #endif
        if ticket != nil {
            if source != "health", UUID(uuidString: owner) != nil {
                // Stage before launching the detached upload. A later hydrate
                // may replace the record cache, even after a force quit.
                do {
                    try PendingHealthReplayStore.forAccount(owner).stageSummary(records, source: source)
                    PersonalityImportWindow.unstagedSources.remove(source)
                } catch {
                    PersonalityImportWindow.unstagedSources.insert(source)
                }
            }
            profileChanged()
        }
        #endif
        let stagedHealth: Bool
        if source == "health", let account = SupabaseAuth.storedUserID, account == owner {
            do {
                stagedHealth = try PendingHealthReplayStore.forAccount(owner).stage(records)
                #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
                if stagedHealth { PersonalityImportWindow.unstagedSources.remove(source) }
                #endif
            } catch {
                stagedHealth = false
                #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
                PersonalityImportWindow.unstagedSources.insert(source)
                #endif
                syncFailure = "Couldn't queue the Apple Health upload. Written will try to send it now."
            }
        } else {
            stagedHealth = false
        }

        // Keep the final summary behind the initial library row, even for a
        // tiny library on a slow connection.
        let prior = source == "photos" ? photoSummaryUpload : nil
        let upload = runUpload(priority: .utility, imported: source != "user") { [weak self] in
            await prior?.value
            guard !Task.isCancelled, AccountScope.current == owner else { return }
            // The Health queue checkpoints both uploads. If local staging fails,
            // the existing direct sync still gets a chance to save the rows.
            var failure: String?
            if stagedHealth {
                failure = await SyncService.shared.flushHealthReplay(owner: owner)
            } else {
                let rows = source == "health" ? PendingHealthReplayStore.cloudRecords(in: records) : records
                failure = await SyncService.shared.push(
                    source: source, records: rows, expectedOwner: UUID(uuidString: owner) == nil ? nil : owner
                )

                if source == "health", !Task.isCancelled {
                    let signals = await SyncService.shared.pushHealthSignals(
                        chronotype: chronotype,
                        sports: sports,
                        hourlyActivity: hourly,
                        averageDailySteps: steps,
                        expectedOwner: owner
                    )
                    if failure == nil { failure = signals }
                }
            }
            guard !Task.isCancelled, AccountScope.current == owner else { return }
            #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
            if let ticket {
                await self?.finishSummary(ticket, owner: owner, source: source, saved: failure == nil)
            }
            #endif
            // The ban list rides along, not only when it changes.
            //
            // Pushing solely on `bans.save()` meant anything struck off before
            // this device had an account — or before sync existed at all —
            // never reached the server. The removals themselves survive, baked
            // into each record's `extra`, but the *list* is what re-applies them
            // to a future distill, so without it a reinstall resurrects
            // everything the user rejected.
            if source != "health" || AccountScope.current == owner {
                let bansFailure = await SyncService.shared.pushBans(currentBans)
                if failure == nil { failure = bansFailure }
            }

            let outcome = failure
            await MainActor.run { [weak self] in
                guard !Task.isCancelled, AccountScope.current == owner else { return }
                self?.syncFailure = outcome
            }
        }

        if source == "photos" { photoSummaryUpload = upload }
        dualWriteToVault(source: source, records: records, missing: missing)
        publishDiscoveryCard()
    }

    /// The v0.3.1 half of the same distillation — Phase 1's dual-write.
    ///
    /// **Its own task, and deliberately not the one above.** The legacy push is
    /// what the product depends on; this is on shadow and reads nothing back.
    /// Sharing a task would let a slow endpoint delay `syncFailure`, and
    /// sharing `syncFailure` would report a shadow problem as a lost
    /// distillation. `.background` rather than `.utility` for the same reason:
    /// it must never compete with the path that matters.
    ///
    /// Does nothing at all while `AppConfig.semanticIngestionEnabled` is false,
    /// which is its shipping state.
    private func dualWriteToVault(
        source: String,
        records: [DistilledRecord],
        missing: [String]
    ) {
        // Per source, not per build. See `AppConfig.semanticIngestionSources`:
        // shadow running compares one source's two paths against each other,
        // and a disagreement found across nine at once is a shrug rather than
        // a diagnosis.
        guard AppConfig.semanticIngestionSources.contains(source) else { return }

        // **HealthKit needs a recorded purpose grant and the vault refuses it
        // without one.** A refused batch is permanent to
        // `SemanticIngestionService`, which drops it — so sending without a
        // grant would lose the rows rather than defer them. Asking first is the
        // difference between not sending and losing.
        let needsFitnessGrant = source == "health"

        // Everything that does not depend on the answer is done before it, so
        // the common case pays nothing for HealthKit's extra question.
        let sendable = records.filter { !SyncService.isLocalOnly($0) }
        let withheld = records.count - sendable.count
        let ingestionID = UUID()

        // **The same rows are withheld here as at the legacy wire, and this is
        // not a detail.** `health/biological_sex` never leaves the device —
        // that is a promise in `PrivacyInfo.xcprivacy` and on the website, and
        // a second upload path is exactly how such a promise stops being true
        // without anybody deciding to break it. `SyncService.isLocalOnly` is
        // the one place that decision lives, so it is asked rather than
        // reimplemented.
        runUpload(priority: .background) {
            if needsFitnessGrant {
                // `??` cannot hold an `await` on its right-hand side — it is
                // an autoclosure — so the fallback is spelled out. The cached
                // answer first, the server only when this device has never
                // asked.
                var granted = await FitnessPurposeGrantService.shared.isGranted
                if granted == nil {
                    granted = await FitnessPurposeGrantService.shared.refresh()
                }
                guard granted == true else {
                    Self.reportCoverage(
                        source: source, ingestionID: ingestionID, legacy: records.count,
                        withheld: withheld, refusals: ["no fitness purpose grant": records.count],
                        summary: nil
                    )
                    return
                }
            }

            guard let connector = SemanticSource.forAppSource(source) else {
                Self.reportCoverage(
                    source: source, ingestionID: ingestionID, legacy: records.count,
                    withheld: withheld, refusals: ["unknown connector source": records.count],
                    summary: nil
                )
                return
            }

            var envelopes: [SourceEnvelope] = []
            var refusals: [String: Int] = [:]
            for record in sendable {
                switch SourceEnvelope.derive(
                    from: record, ingestionID: ingestionID, connectorSource: connector
                ) {
                case .success(let envelope):
                    envelopes.append(envelope)
                case .failure(let refusal):
                    // **Counted, never swallowed.** A `data_type` nobody has
                    // mapped would otherwise show up as a batch that is quietly
                    // smaller than the distillation it came from, which is the
                    // hardest kind of gap to notice — the numbers still look
                    // plausible.
                    refusals[refusal.label, default: 0] += 1
                }
            }

            // **A lost data type has no rows, so it would otherwise leave no
            // trace at all** — the run would simply look smaller. Declaring the
            // scope with `truncated` and nothing in it says "asked and got
            // nothing", which is a different fact from "never looked" and the
            // only one a query can find later. Both `truncated` and `partial`
            // refuse expiry, so this changes what the run *records*, never what
            // it deletes.
            let truncated: [SemanticIngestionService.TruncatedScope] = missing.compactMap {
                guard case .actions(let actions) = connector.mapping(for: $0),
                      let action = actions.first else { return nil }
                return .init(dataType: $0, actionType: action.rawValue)
            }

            // **The comparison Phase 1 asks for, sent where it can be kept.**
            // Only the device knows how many rows the same distillation gave
            // the legacy path, how many envelopes it could build, what it
            // withheld at the wire, or what it could not describe; the server
            // knows only what arrived. `ingestion_runs.metrics` holds both
            // halves side by side, and a disagreement between them is the whole
            // point of running a shadow at all.
            //
            // This was a `print` in a DEBUG build until now, which is not a
            // record — and it cost twice: once when a short run could not be
            // told apart from dropped batches, and once when every request was
            // failing while the device queued them quietly.
            let coverage = SemanticIngestionService.Coverage(
                legacyRecords: records.count,
                envelopes: envelopes.count,
                withheldLocalOnly: withheld,
                refused: refusals
            )

            guard !Task.isCancelled else { return }
            let summary = await SemanticIngestionService.shared.submit(
                envelopes, connector: connector, ingestionID: ingestionID,
                truncated: truncated, coverage: coverage
            )
            Self.reportCoverage(
                source: source, ingestionID: ingestionID, legacy: records.count,
                withheld: withheld, refusals: refusals, summary: summary
            )

            // **The raw archive rides the same detached task and shares nothing
            // with it.** Not the summary, not `saveError`, not the coverage
            // report — a copy that could break a distillation is not worth
            // keeping, which is the rule dual-write is already held to: *a
            // shadow path that can break the live one is not a shadow.* The
            // files are on disk before this runs, so a refused upload costs a
            // retry next time rather than the data.
            await RawArchive.shared.flush()
        }
    }

    /// §8's Phase 1 asks to "compare record/source/action coverage" between the
    /// two paths. This is that comparison, and it is printed rather than stored.
    ///
    /// **There is deliberately no consumer yet.** The comparison is a human
    /// reading two numbers during shadow; giving it a table, a published
    /// property or a surface would be building Phase 2 early, and this codebase
    /// has a standing defect of results nobody reads. Phase 2 is where it earns
    /// somewhere durable to live.
    /// `nonisolated` because it reads nothing on the view model — the whole
    /// point of dual-write is that it runs off the main actor and touches no
    /// state the UI depends on. Hopping to the main actor to print a line would
    /// put shadow work on the thread drawing the plant.
    private nonisolated static func reportCoverage(
        source: String,
        ingestionID: UUID,
        legacy: Int,
        withheld: Int,
        refusals: [String: Int],
        summary: SemanticIngestionService.Summary?
    ) {
        #if DEBUG
        var line = "[vault] \(source) run \(ingestionID.uuidString.prefix(8)) "
            + "legacy=\(legacy) withheld=\(withheld)"
        if let summary {
            line += " received=\(summary.received) stored=\(summary.stored)"
                + " duplicates=\(summary.duplicates)"
                + " batches(sent/kept/dropped)="
                + "\(summary.batchesSent)/\(summary.batchesKept)/\(summary.batchesDropped)"
            if let failure = summary.firstFailure { line += " failure=\(failure)" }
        }
        if !refusals.isEmpty {
            line += " refused=" + refusals.sorted { $0.key < $1.key }
                .map { "\($0.key)×\($0.value)" }.joined(separator: ",")
        }
        print(line)
        #endif
    }

    /// Puts this person into the pool other people are shown from.
    ///
    /// **This is the half of discovery that never existed.** `DiscoveryService`
    /// reads `discovery_cards`, `tools/seed_synthetic.py` writes six of them
    /// with the secret key, and the app wrote none — so the synthetic accounts
    /// were discoverable and every real signup was invisible. `0007` has carried
    /// the `own row` insert and update policies since the beginning; only the
    /// caller was missing.
    ///
    /// Called from `sync` so it rides the same moment as everything else that
    /// leaves the device — a card is only worth publishing once there is a
    /// distillation behind it, and this is where one has just landed.
    ///
    /// **Subjects only.** Things a sentence can be *about*. The songs and
    /// videos they came from stay behind the policy that has always guarded
    /// them. See the header of `0007_discovery.sql` — this table is readable by
    /// every signed-in user, which is true of nothing else in this schema, and
    /// it stays worth that only by staying this thin.
    ///
    /// **Which is also why it is narrower than "subjects".** Being publishable
    /// takes two things, not one: the subject has to be something a sentence
    /// can be about *and* something the source's terms allow a stranger to see.
    /// Apple Music artists pass both. YouTube channels pass the first and fail
    /// the second — see the note at the call site. Any source added here needs
    /// the second question asked as well, and it is the one that is easy to
    /// forget, because nothing in the schema or the type system asks it.
    func publishDiscoveryCard() {
        #if !WRITTEN_CAMPUS_STUDENT
        guard let name = SupabaseAuth.shared.firstName, !name.isEmpty else { return }

        let age = identity.age
        let district = identity.place
        var interests: [(domain: String, subject: String, source: String)] = []
        interests += musicArtists.map {
            (Ontology.Domain.music.rawValue, $0.name, "applemusic")
        }
        // **YouTube channels are deliberately absent, and this is a rule rather
        // than a simplification.** The YouTube API Services Developer Policies
        // III.E.3.b: an API Client "must not display or allow access to
        // Authorized Data to anyone other than the authorizing user or agents
        // expressly approved by that user". A subscription list is Authorized
        // Data, and a channel name lifted straight out of it does not stop being
        // Authorized Data by being called a subject — `discovery_cards` is the
        // one table in this schema every signed-in user may read, so a channel
        // written here is shown to strangers by construction.
        //
        // It used to append `mediaChannels` as `(domain, channel.name,
        // "youtube")`, so every real card carried them.
        //
        // **This is the interim shape of what the hub design fixes properly.**
        // Once YouTube records are summarised into keyword hubs and each is put
        // to the user for approval, what travels is Written's own vocabulary
        // rather than a copy of a YouTube record, and it can be published — the
        // test being whether a reader can recover the channel from the keyword.
        // "Long-form science" cannot; "Kurzgesagt-style space animation" can,
        // and is still Authorized Data wearing a different hat.
        //
        // Apple Music is untouched: `applemusic` subjects are covered by no
        // such term. `podcastShows` is the obvious substitute for the lost
        // richness and is deliberately *not* added here — publishing a new
        // category of subject about somebody is its own decision, not a
        // consolation prize for this one.

        // **The mix is domains, and that is a different decision from the
        // subjects above.** A subject names a thing ("Ado"); a domain names a
        // shape ("Music"), which reveals strictly less than the artist list
        // already beside it — so the paragraph above does not extend to it, and
        // podcasts and calendar events *are* counted here even though their
        // subjects are not published.
        //
        // YouTube is absent by construction rather than by filter:
        // `Ontology.mix` takes no YouTube parameter, because applying a term
        // list to a channel name is the inference III.E.4.h prohibits.
        let mix = Ontology.mix(
            musicArtists: musicArtists,
            podcastShows: podcastShows,
            events: events,
            sports: sports
        )

        // **The three figures the dynamic profile draws, and they are subjects
        // rather than domains.** "Music, 83%" is a shape anybody could infer
        // from the artist names beside it; "Bach, 22%" is the thing the page
        // exists to show. Computed from the raw records rather than from
        // `musicArtists` because a row's subject is the `subject=` its distiller
        // stamped on it, and the summary carries only a name and a count.
        //
        // `mix` is still computed and still published: the caption fallback on
        // that page is `Domain.sharedLine`, which needs domains, and nothing
        // about naming subjects removes the need to say two people share Music
        // when they share no particular artist.
        let topSubjects = Ontology.subjects(records: records)

        runUpload(priority: .utility) { [weak self, interests] in
            // Read from the server rather than from anything local: the photos
            // may have been uploaded on a different device, or in a session
            // before this one. `PhotoService.paths` is the authority, and an
            // empty answer is what keeps somebody with no face out of the pool.
            //
            // **`nil` is not an empty answer, and conflating the two un-listed
            // people who had photographs.** An empty list is a decision — no
            // face, no card — while a failed read is no information at all. Ask
            // again on the next distillation or photo flush rather than
            // concluding from a dropped request that somebody has no face.
            guard let photoPaths = await PhotoService.shared.paths(), !Task.isCancelled else { return }

            let card = DiscoveryCardService.Card(
                displayName: name,
                age: age,
                district: district,
                interests: interests,
                photoPaths: photoPaths,
                domains: mix.map { ($0.domain.rawValue, $0.share) },
                topSubjects: topSubjects.map { ($0.subject, $0.share) }
            )
            let published = await DiscoveryCardService.shared.publish(card)

            // **The third time this project has recorded an error nobody
            // reads.** `SyncService.lastError` and `PhotoService.lastError`
            // were the first two, and both cost a session to find. Being
            // absent from discovery is invisible *and* consequential — nobody
            // can find you — so a genuine refusal from the server is worth
            // saying.
            //
            // Only a genuine one: `publish` returns false with `lastError` nil
            // when it declines to publish a faceless card, which is a decision
            // rather than a fault and must not raise a banner on every
            // distillation.
            if !published, let reason = await DiscoveryCardService.shared.lastError {
                await MainActor.run { [weak self] in
                    if !Task.isCancelled { self?.saveError = "Couldn't update your profile card — \(reason)" }
                }
            }
        }
        #endif
    }

    /// Photographs changed on the dashboard, owed to the server.
    ///
    /// Position to what should happen to it. A dictionary rather than a list of
    /// events so **the last write to a slot wins**: pick, swap, then remove
    /// collapses to one delete, and the intermediate pictures are never uploaded
    /// at all. That is the whole point of batching.
    ///
    /// Mirrored to disk by `PendingPhotoStore` as it is written, so it survives
    /// the app dying — this map is the working copy, not the record.
    private var pendingPhotos: [Int: PendingPhotoStore.Entry] = [:]

    /// Staging encodes, which takes a moment, and leaving the tab must not
    /// outrun it. `flushPhotos` awaits these before deciding it has nothing to
    /// do — otherwise a picture chosen and immediately walked away from would
    /// be missed by the very flush that its own departure fired.
    private var stagingTasks: [Task<Void, Never>] = []

    /// Two triggers can arrive together — leaving the tab and backgrounding are
    /// one gesture apart — and both would otherwise take the same entries.
    private var isFlushingPhotos = false

    /// Keeps the app running long enough to finish, when the flush is the last
    /// thing it does. See `beginPhotoBackgroundTask`.
    private var photoBackgroundTask: UIBackgroundTaskIdentifier = .invalid

    /// A photograph added or removed on the dashboard. Recorded, not sent.
    ///
    /// **Onboarding has a Continue button and this page does not**, which is why
    /// the two surfaces differ at all. `RootView` uploaded on Continue and that
    /// was the app's only call site, so for a while the dashboard's grid edited
    /// an array that led nowhere. Saving on every edit fixed that and overshot:
    /// somebody rearranging six pictures paid an upload for each intermediate
    /// state. The save belongs at the moment they are finished, which is
    /// `flushPhotos`.
    func stagePhoto(_ media: PickedMedia?, at position: Int) {
        let task = Task { @MainActor in
            guard let media else {
                pendingPhotos[position] = .remove
                PendingPhotoStore.stage(nil, at: position)
                return
            }
            // Encoded here rather than at send time, so what lands on disk is
            // exactly what will be uploaded — a retry after a crash sends the
            // same bytes rather than re-deriving them from an image that is
            // gone.
            guard let data = await PhotoService.shared.encoded(media) else {
                saveError = "Couldn't prepare that photo."
                return
            }
            pendingPhotos[position] = .upload(data)
            PendingPhotoStore.stage(data, at: position)
        }
        stagingTasks.append(task)
    }

    /// Whether a slot is waiting to be saved — read by the hydration pass, which
    /// must not refill a photograph somebody has just removed.
    func hasPendingPhoto(at position: Int) -> Bool {
        pendingPhotos[position] != nil
    }

    /// Work left over from a previous launch, put back in the queue.
    ///
    /// Returns the pictures among it, so the grid can draw what the user last
    /// intended rather than what the server last accepted. Without this a photo
    /// added offline and then force-quit would come back missing, be silently
    /// re-uploaded by the retry, and reappear a moment later — which reads as
    /// the app losing it and then finding it.
    func restorePendingPhotos() -> [Int: Data] {
        var images: [Int: Data] = [:]
        for (position, entry) in PendingPhotoStore.load() {
            // Anything staged this launch is newer than anything on disk.
            guard pendingPhotos[position] == nil else { continue }
            pendingPhotos[position] = entry
            if case .upload(let data) = entry { images[position] = data }
        }
        return images
    }

    /// Sends what was staged. Called on leaving Memories, on the app going away,
    /// and before signing out.
    ///
    /// **Driven by staged edits, never by the array's contents.** A grid that has
    /// not hydrated yet is six empty slots, and anything that reconciled the
    /// array against the server would read that as "delete everything". Nothing
    /// here infers intent from what the grid holds.
    ///
    /// A failed entry goes back into the queue rather than being dropped, so the
    /// next departure retries it — but the reason is shown now, because a save
    /// that will be attempted again is still a save that has not happened.
    func flushPhotos(announcing: Bool = true) async {
        // Before the emptiness check, not after: a picture picked a moment ago
        // may still be encoding, and this is the flush its departure fired.
        let staging = stagingTasks
        stagingTasks = []
        for task in staging { await task.value }

        guard !isFlushingPhotos, !pendingPhotos.isEmpty else { return }
        isFlushingPhotos = true
        beginPhotoBackgroundTask()
        defer {
            isFlushingPhotos = false
            endPhotoBackgroundTask()
        }

        let work = pendingPhotos
        pendingPhotos = [:]

        var firstFailure: String?
        var landed = false

        // Sorted so the order is the order of the grid rather than the
        // dictionary's, which makes a failure mid-run comprehensible.
        for position in work.keys.sorted() {
            guard let entry = work[position] else { continue }
            let reason: String?
            switch entry {
            case .upload(let data):
                reason = await PhotoService.shared.upload(data, at: position)
            case .remove:
                reason = await PhotoService.shared.remove(position: position)
            }

            if let reason {
                firstFailure = firstFailure ?? reason
                // Back in the queue — unless the user has since changed this
                // slot again, in which case their newer intent is the one that
                // should survive, and its file has already replaced this one's.
                if pendingPhotos[position] == nil { pendingPhotos[position] = entry }
            } else {
                landed = true
                PendingPhotoStore.clear(position: position)
            }
        }

        // **Silent when nobody asked.** The retry on launch is not a thing the
        // user just did, and opening the app to a complaint about a photograph
        // chosen yesterday explains nothing they can act on. It still retries;
        // it just doesn't announce. A departure they performed does.
        if let firstFailure {
            if announcing { saveError = "Couldn't save that photo — \(firstFailure)" }
        } else {
            saveError = nil
        }
        // Once per flush, not once per photograph: the card carries all the
        // paths, so republishing per file is six writes to say one thing.
        if landed { publishDiscoveryCard() }
    }

    /// Time to finish after the app leaves the foreground.
    ///
    /// **Taken here rather than around the call**, which is where it was and
    /// where it protected nothing: a flush already running from the tab change
    /// turned the backgrounding call away at the re-entrancy guard, so the
    /// assertion was taken and released around a function that returned
    /// immediately while the real work went unprotected. Around the work, every
    /// trigger's flush is covered and a re-entrant call adds nothing.
    ///
    /// An unclaimed background gives a few seconds; this gives closer to thirty,
    /// which is the difference between an upload finishing and being cut off.
    /// The expiration handler is not optional — a task that runs out with no
    /// handler takes the app down with it. Ending it there leaves whatever is
    /// still queued for the next departure, which is what the retry is for.
    private func beginPhotoBackgroundTask() {
        guard photoBackgroundTask == .invalid else { return }
        photoBackgroundTask = UIApplication.shared.beginBackgroundTask(withName: "photos") {
            Task { @MainActor [weak self] in self?.endPhotoBackgroundTask() }
        }
    }

    private func endPhotoBackgroundTask() {
        guard photoBackgroundTask != .invalid else { return }
        UIApplication.shared.endBackgroundTask(photoBackgroundTask)
        photoBackgroundTask = .invalid
    }

    #if !WRITTEN_CAMPUS_STUDENT
    /// One location fix, the first time the dashboard needs it.
    ///
    /// Not part of a distillation run: nothing else asks for a permission when a
    /// screen appears, and this one does because the row it fills is meant to be
    /// there without being asked for. It runs once — a decline is remembered by
    /// the system, and re-asking on every appearance would be nagging.
    func captureLocationIfNeeded() {
        guard let owner = firstLocationOwner, !isLocating, !location.isDenied else { return }
        let disconnects = distillationCleared
        func stillNeeded() -> Bool {
            !isHydrating && !isDisconnectingAll && disconnects == distillationCleared
                && firstLocationOwner == owner && AccountScope.current == owner
                && identity.place == nil && !knownConnections.contains("location")
                && !returnedSources.contains("location")
        }
        guard stillNeeded() else { return }
        isLocating = true
        Task {
            defer { isLocating = false }
            guard let record = try? await location.distill(), stillNeeded() else { return }
            firstLocationOwner = nil
            replaceRecords(from: "location", with: [record])
        }
    }

    #endif
    /// A birthday the user typed in, replacing whatever age Health reported.
    ///
    /// The floor the Terms of Service have always stated, enforced rather than
    /// assumed. See `setBirthday`.
    static let minimumAge = 18

    /// Stored as a record like everything else, so it exports with the rest and
    /// the ontology stage can see that this figure was entered rather than
    /// distilled. `nil` when the three fields don't make a real date — 31
    /// February is not a birthday, and `DateComponents` will happily build one
    /// unless it is asked to validate.
    @discardableResult
    func setBirthday(month: Int, day: Int, year: Int) -> Bool {
        var components = DateComponents()
        components.month = month
        components.day = day
        components.year = year

        let calendar = Calendar.current
        guard components.isValidDate(in: calendar),
              let birthday = calendar.date(from: components),
              let age = calendar.dateComponents([.year], from: birthday, to: Date()).year,
              (0...130).contains(age) else {
            saveError = "That doesn't look like a real date."
            return false
        }

        // **Eighteen, and it is enforced here or nowhere.** The Terms have said
        // "you must be 18 or older" since they were written and nothing checked
        // it — a rule with no mechanism, the same shape as `users.phone` being
        // unique and never written. This is the only place an age enters the
        // app, so it is the only place the rule can live.
        //
        // Apple's June 2026 guidance is explicit that an app children or teens
        // may reach must be age-appropriate in itself rather than relying on
        // platform parental controls, and a dating app is the clearest case
        // there is. Reviewers test it by typing a birth date.
        //
        // **It says why.** Returning false alone left the sheet sitting open
        // with nothing to explain it, which is indistinguishable from the
        // confirm button being broken — precisely how the biographics failures
        // were reported before `saveError` existed.
        guard age >= Self.minimumAge else {
            saveError = "You must be 18 or older to use Written."
            return false
        }

        // The server first, and the local copy only if it took. Postgres is the
        // record; a device that showed an age the server never received would be
        // telling the user something untrue, and it would survive right up until
        // the next restore quietly replaced it.
        //
        // The `Bool` this returns is still only about the date being a real
        // date, so an impossible one keeps the sheet open exactly as before. A
        // rejected *write* is not the sheet's problem: it closes, and the row
        // keeps the value the server still holds.
        //
        // Exact, because they typed it — this is the one path that knows the day
        // as well as the year, and `birth_date` wins over `birth_year` on read.
        // Mirrored locally as well, and *before* the push: `needsBirthday` reads
        // it to decide whether the onboarding gate has been answered, and this
        // is the only other door into the same fact. Somebody who set a birthday
        // here and was asked for one again at the next launch would rightly read
        // that as the app having lost it.
        Identity.save(birthday: birthday)

        Task {
            guard await accepted(
                SyncService.shared.pushUserObject(birthDate: birthday, birthYear: year)
            ) else { return }
            let record = DistilledRecord(
                source: "user", dataType: "age", itemID: "age",
                name: "\(age)", creator: "", detail: "",
                extra: "birth_year=\(year);entered_by_user=1", collectedAt: Date()
            )
            replaceRecords(from: "user", with: userRecords(replacing: "age", with: record))
        }
        return true
    }

    /// A gender the user chose, which stands ahead of Health's biological sex.
    /// The two are not the same question, and only one of them was asked here.
    func setGender(_ label: String) {
        Task {
            guard await accepted(SyncService.shared.pushUserObject(sex: label)) else { return }
            // Keep the onboarding answer in step where the two vocabularies
            // meet. This sheet offers twelve options and the onboarding page
            // three, so "Genderqueer" has no set to be written into — and
            // `Identity` is only ever read to decide whether the question has
            // been asked, which it plainly has by then. Leaving it alone there
            // is right; leaving it *stale* when it could be right is not.
            if let mapped = DatingPreferences.Gender.allCases.first(
                where: { $0.label.caseInsensitiveCompare(label) == .orderedSame }
            ) {
                Identity.save([mapped])
            }
            let record = DistilledRecord(
                source: "user", dataType: "gender", itemID: "gender",
                name: label, creator: "", detail: "", extra: "entered_by_user=1", collectedAt: Date()
            )
            replaceRecords(from: "user", with: userRecords(replacing: "gender", with: record))
        }
    }

    /// The two onboarding sliders, written as one pass.
    ///
    /// One `replaceRecords` rather than two `setUserFact` calls: that would sync
    /// the `user` source twice for a single act, and the second run would send
    /// the first's row up again for the change-only trigger to discard. Same
    /// result, twice the round trips.
    ///
    /// Local-first and instant, like `setEducation` and for the same reason —
    /// neither owns a column on `public.users`, so there is no server value for
    /// a local one to contradict. That matters more here than there: this is
    /// collected during onboarding, and onboarding must not depend on a network.
    func setCommunicationStyle(_ style: CommunicationStyle) {
        let flirt = DistilledRecord(
            source: "user", dataType: "flirt_level", itemID: "flirt_level",
            name: style.flirt.rawValue, creator: "", detail: "",
            // The position rides in `extra`, which is where platform-specific
            // context belongs rather than widening the schema. It restores the
            // slider; the band is the answer.
            extra: "position=\(String(format: "%.3f", style.flirtPosition));entered_by_user=1",
            collectedAt: Date()
        )
        let response = DistilledRecord(
            source: "user", dataType: "response_time", itemID: "response_time",
            name: style.response.rawValue, creator: "", detail: "",
            extra: "position=\(String(format: "%.3f", style.responsePosition));entered_by_user=1",
            collectedAt: Date()
        )
        let untouched = records.filter {
            $0.source == "user" && !["flirt_level", "response_time"].contains($0.dataType)
        }
        replaceRecords(from: "user", with: untouched + [flirt, response])

        // **The bands also go to their own columns**, which is duplication with
        // a reason: these two decide whether the sliders get asked again, and
        // `loadProfile` has to read that back in the one request that settles
        // the launch route. A `user` record cannot answer in time — it arrives
        // with `RestoreService.hydrate()`, which needs `AppShell`, which needs
        // the route. See `0034`.
        //
        // The record stays the richer copy: it carries the slider position,
        // which the column deliberately does not.
        Task {
            await SyncService.shared.pushUserObject(
                flirtLevel: style.flirt.rawValue,
                responseTime: style.response.rawValue
            )
        }
    }

    /// Copies what onboarding collected into the record system, once.
    ///
    /// The sliders are answered before `AppShell` exists, so they land in
    /// `CommunicationStyleStore` with no view model to put them in. This is the
    /// hand-off, and it runs on every launch because it is also the repair: a
    /// sync that failed, or a reinstall whose restore has not yet landed, leaves
    /// the store holding an answer the records don't have.
    ///
    /// Guarded on the records already agreeing, so a launch that has nothing to
    /// do writes nothing — otherwise every launch would push two rows for the
    /// change-only trigger to throw away.
    func adoptStoredCommunicationStyle() {
        guard let stored = CommunicationStyleStore.saved else { return }
        guard identity.flirtLevel != stored.flirt || identity.responseTime != stored.response
        else { return }
        setCommunicationStyle(stored)
    }

    /// Copy the onboarding identity answers into `user` records.
    ///
    /// **The same fact was in the export or not depending on which screen it was
    /// set from**, which is the defect this fixes. The gender step writes
    /// `Identity` and pushes `users.sex`; the interest step writes
    /// `DatingPreferencesStore`. Neither makes a record, because both run two
    /// screens ahead of any view model — so the dashboard's editors produced
    /// `user/gender` and `user/gender_preference` rows while onboarding, which is
    /// how almost everybody answers, produced none. The CSV is `records`, so
    /// those people exported no gender at all.
    ///
    /// Adopted here rather than written there, exactly as
    /// `adoptStoredCommunicationStyle` does and for the same reason: onboarding
    /// must not wait on a view model, and running on every launch fixes accounts
    /// that predate this as a side effect. Idempotent — the guards compare
    /// against what the records already say, and `append_source_records`'
    /// change-only trigger would discard an identical row anyway.
    ///
    /// **`Identity.columnValue` is the one vocabulary**, so the record says what
    /// `users.sex` says. Two spellings of one answer is how HealthKit's
    /// biological sex came to overwrite a chosen gender, and this is the same
    /// column.
    func adoptStoredIdentity() {
        let chosen = Identity.genders
        if !chosen.isEmpty {
            let label = Identity.columnValue(chosen)
            if userFact("gender") != label {
                setUserFact("gender", label)
            }
        }

        // Declaration order rather than set order, matching how
        // `DatingPreferences` is already written — a row that has not changed
        // must not look changed to the change-only trigger.
        if let wanted = DatingPreferencesStore.saved?.genders, !wanted.isEmpty {
            let value = DatingPreferences.Gender.allCases
                .filter(wanted.contains)
                .map(\.rawValue)
                .joined(separator: "|")
            if userFact("gender_preference") != value {
                setUserFact("gender_preference", value)
            }
        }
    }

    /// What a `user` record of this type currently says, or nil for none.
    private func userFact(_ dataType: String) -> String? {
        records.first { $0.source == "user" && $0.dataType == dataType && !$0.isRemovedByUser }?.name
    }

    /// Every school somebody has attended, as they wrote it.
    func setEducation(_ text: String) { setUserFact("education", text) }

    /// What they do now — "Student" included, which is why the sheet says so.
    func setOccupation(_ text: String) { setUserFact("occupation", text) }

    /// The one line somebody writes about themselves, shown on their dynamic
    /// profile to people they have matched with.
    ///
    /// **Capped at 30 characters here as well as at the keyboard.** The sheet
    /// stops the 31st keystroke, which is where a limit belongs; this is the
    /// backstop for a value arriving any other way — a paste that outruns the
    /// binding, or a later caller. Truncated rather than refused, because a
    /// refusal at this depth cannot explain itself to anybody.
    static let maximumBioLength = 30

    func setBio(_ text: String) {
        setUserFact("bio", String(text.prefix(Self.maximumBioLength)))
    }

    /// This account's own side of a comparison, for `MatchProfileService`.
    ///
    /// **Computed here rather than read there**, because that actor
    /// deliberately touches no app state — the same rule `DiscoveryCardService`
    /// follows, so there is one place to look when asking what leaves the
    /// device. Nothing in it is sent anywhere: it is matched against the other
    /// person's card locally and the result is a sentence.
    ///
    /// Lowercased at the boundary so no caller has to remember to.
    func viewerForMatching() -> MatchProfileService.Viewer {
        MatchProfileService.Viewer(
            subjects: Set(musicArtists.map { $0.name.lowercased() }),
            domains: Set(
                Ontology.mix(
                    musicArtists: musicArtists,
                    podcastShows: podcastShows,
                    events: events,
                    sports: sports
                ).map { $0.domain.rawValue.lowercased() }
            )
        )
    }

    /// The shared half of the two rows above.
    ///
    /// **No `pushUserObject` here, unlike `setGender` and `setPlace`.** Those
    /// mirror a column on `public.users` and so have to wait for the server to
    /// accept before showing anything. These two have no column: they travel as
    /// ordinary `user` records, which `replaceRecords` already syncs through
    /// `append_source_records` — so they need no migration, and the change-only
    /// trigger means retyping the same answer writes nothing.
    ///
    /// The consequence is that they apply locally first and reconcile after,
    /// which is the opposite trade from the biographics that own a column. It is
    /// the right one here: there is no column for a stale value to contradict.
    private func setUserFact(_ dataType: String, _ text: String) {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        let record = DistilledRecord(
            source: "user", dataType: dataType, itemID: dataType,
            name: trimmed, creator: "", detail: "", extra: "entered_by_user=1",
            collectedAt: Date()
        )
        replaceRecords(from: "user", with: userRecords(replacing: dataType, with: record))
    }

    #if !WRITTEN_CAMPUS_STUDENT
    /// Where the phone is, for centring the map. `nil` when location is off.
    func currentCoordinate() async -> CLLocationCoordinate2D? {
        try? await location.currentCoordinate()
    }

    /// Somewhere the user picked on the map, rather than where the phone is.
    func setPlace(at coordinate: CLLocationCoordinate2D) async {
        // Choosing a pin takes precedence over an outstanding automatic fix.
        firstLocationOwner = nil
        guard let record = try? await location.place(at: coordinate) else {
            saveError = "Couldn't look that place up. Try again."
            return
        }
        guard await accepted(SyncService.shared.pushUserObject(place: record.name)) else { return }
        replaceRecords(from: "location", with: [record])
    }

    #endif
    /// Records why a biographics write was refused, and answers whether it was.
    ///
    /// Written as a filter over the push's own result so the call sites keep
    /// reading as one line — `guard await accepted(...) else { return }` — and so
    /// there is exactly one place that decides what a failure says.
    private func accepted(_ didPush: Bool) async -> Bool {
        guard !didPush else {
            saveError = nil
            return true
        }
        // `lastError` is the transport or PostgREST message. It is absent when
        // the push never got as far as trying — no session, or nothing to send —
        // which from the outside is the same "it didn't save" and wants saying.
        let reason = await SyncService.shared.lastError
        saveError = reason.map { "Couldn't save that — \($0)" }
            ?? "Couldn't save that. Check your connection and try again."
        return false
    }

    /// `replaceRecords` clears a whole source, and the user source holds more
    /// than one kind of row — an age and a gender have to survive each other.
    private func userRecords(replacing dataType: String, with record: DistilledRecord) -> [DistilledRecord] {
        records.filter { $0.source == "user" && $0.dataType != dataType } + [record]
    }

    // MARK: - Editing

    /// Strike an artist off: they leave the dashboard, their songs stop counting
    /// toward anything, and the rows say so on the way out.
    ///
    /// The next artist down takes their place without any extra work — the
    /// rankings are computed from the records and only *then* cut to six, so
    /// removing one promotes whoever was seventh.
    func banArtist(_ name: String) {
        bans.add(.artist, name)
        bans.save()
        syncBans()
        records = records.map(applyingBans)
        recomputeDerived()
        // The removal is written into each record's `extra`, so the struck-off
        // state is part of the snapshot and has to be saved with it.
        RecordStore.save(records)
    }

    func banChannel(_ channel: MediaHighlights.Channel) {
        // Both, because liked videos identify their channel by id while
        // subscriptions and older records only carry the title.
        bans.add(.channel, channel.name)
        if !channel.channelID.isEmpty { bans.add(.channel, channel.channelID) }
        bans.save()
        syncBans()
        records = records.map(applyingBans)
        recomputeDerived()
        // The removal is written into each record's `extra`, so the struck-off
        // state is part of the snapshot and has to be saved with it.
        RecordStore.save(records)
    }

    /// Strikes a podcast show off, and every episode of it with it.
    func banShow(_ show: ListeningHighlights.Show) {
        // Both, exactly as channels do: the show row carries an id and the
        // episodes only ever carry the name.
        bans.add(.show, show.name)
        if !show.showID.isEmpty { bans.add(.show, show.showID) }
        bans.save()
        syncBans()
        records = records.map(applyingBans)
        recomputeDerived()
        RecordStore.save(records)
    }

    /// Strikes a calendar event off by its title.
    ///
    /// **Nothing calls this today, and it is kept deliberately.** It was written
    /// when the dashboard listed event titles; that card now shows only the
    /// shape — how much was arranged, how much booked ahead, evenings, weekends
    /// — so there is no row to long-press and nothing to strike.
    ///
    /// It stays because the *ban* still works: `applyingBans` honours
    /// `BanList.Kind.event`, the list is synced and restored, and a ban set on
    /// another device or in an earlier build still hides those rows here. Losing
    /// this method would leave that kind unreachable while its effects remained,
    /// which is worse than an uncalled function. If titles ever come back to a
    /// screen, the strike-off is already built.
    ///
    /// By title rather than id, so a recurring appointment stays gone when next
    /// week's occurrence arrives with a new id — see `BanList.Kind.event`.
    func banEvent(_ event: ListeningHighlights.Event) {
        bans.add(.event, event.name)
        bans.save()
        syncBans()
        records = records.map(applyingBans)
        recomputeDerived()
        RecordStore.save(records)
    }

    func banSport(_ name: String) {
        bans.add(.sport, name)
        bans.save()
        syncBans()
        records = records.map(applyingBans)
        recomputeDerived(fallbackLifestyle: .init(
            chronotype: chronotype,
            hourlyActivity: hourlyActivity,
            sports: sports.filter { !bans.contains(.sport, $0.name) },
            averageDailySteps: averageDailySteps
        ))
        RecordStore.save(records)
        // The lifestyle figures are no longer part of the record snapshot, so
        // the server needs telling separately that this sport is gone.
        syncLifestyle()
    }

    /// Blocks a person: they leave Explore and the chat list, for good.
    ///
    /// **Nothing touches the records**, unlike the other three. Those strike
    /// content out of your own distillation, so each has to re-map the rows and
    /// re-save the snapshot; this one hides somebody else, which no record of
    /// yours mentions. The ban list is the whole of the state.
    ///
    /// **One-sided, and that is a gap rather than a simplification.** Their side
    /// is untouched, so somebody you reported can still write into a thread you
    /// can no longer see. Making it mutual needs a policy that lets one account
    /// affect another's reads, which this schema does not have anywhere — see
    /// the Discovery section of CLAUDE.md for why that bar is set where it is.
    func banPerson(_ personID: String) {
        bans.add(.person, personID)
        bans.save()
        syncBans()
    }

    func hasBanned(_ personID: String) -> Bool { bans.contains(.person, personID) }

    // MARK: - The settings page

    /// Everyone this account has blocked, however they were blocked.
    ///
    /// One list rather than two: a person struck off from a profile and a name
    /// typed into the block list are the same fact, and a settings page that
    /// showed only the ones typed here would look like it had lost the others.
    var blockedKeys: Set<String> { bans.keys(.person) }

    var filteredWords: Set<String> { bans.keys(.word) }

    /// Blocks by whatever the user typed. **Not the same key space as
    /// `banPerson`**, which uses a user id — this is a name or a number
    /// somebody wrote down, and there may be no account behind it at all.
    /// Both live under `.person` because both answer "do not show me this",
    /// and a match on either is a match.
    func block(name: String) {
        let key = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !key.isEmpty else { return }
        bans.add(.person, key)
        bans.save()
        syncBans()
    }

    /// The contacts import, in one write rather than one per name.
    ///
    /// An address book runs to hundreds of entries and `syncBans` pushes the
    /// whole list, so blocking them one at a time would be hundreds of
    /// identical uploads of a list that grew by one each time.
    func block(names: [String]) {
        var changed = false
        for name in names {
            let key = name.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !key.isEmpty, !bans.contains(.person, key) else { continue }
            bans.add(.person, key)
            changed = true
        }
        guard changed else { return }
        bans.save()
        syncBans()
    }

    func unblock(key: String) {
        bans.remove(.person, key)
        bans.save()
        syncBans()
    }

    /// Stored lowercased so the match does not have to care about capitals —
    /// somebody filtering a word means the word, not one spelling of it.
    func filter(word: String) {
        let key = word.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !key.isEmpty else { return }
        bans.add(.word, key)
        bans.save()
        syncBans()
    }

    func unfilter(word: String) {
        bans.remove(.word, word)
        bans.save()
        syncBans()
    }

    /// Whether an invitation's note trips the filter.
    ///
    /// Read-side rather than server-side: the note has already crossed the wire
    /// by the time anything could filter it, so this needs no policy change and
    /// no migration. The test itself is `BanList.filters(note:)`, because
    /// `ChatModel` — which actually draws the admirers — owns no view model.
    func isFiltered(note: String?) -> Bool { bans.filters(note: note) }

    /// Dating preferences, saved locally by the settings page and synced here.
    ///
    /// They own no column, so they travel as `user` records and apply at once —
    /// the asymmetry `setEducation` and `setOccupation` already follow. Nothing
    /// reads them yet; see `DatingPreferences`.
    ///
    /// **Pause is the exception and is not just a record.** It has to change
    /// what other people see, so it withdraws the discovery card. Republishing
    /// on unpause goes through the same `publishDiscoveryCard` every
    /// distillation uses, so there is one definition of what a card contains.
    func syncDatingPreferences(_ preferences: DatingPreferences) {
        let now = Date()
        let rows = [
            // Declaration order rather than set order, so a row that has not
            // changed does not look changed to `append_source_records` — which
            // compares against the newest version and would otherwise write a
            // new one every launch for somebody who picked two.
            ("gender_preference",
             DatingPreferences.Gender.allCases
                .filter(preferences.genders.contains)
                .map(\.rawValue)
                .joined(separator: "|")),
            ("matching_radius_miles", String(preferences.radiusMiles)),
            ("age_range", "\(preferences.minAge)-\(preferences.maxAge)"),
            ("paused", preferences.isPaused ? "1" : "0"),
        ].map { key, value in
            DistilledRecord(
                source: "user", dataType: key, itemID: key,
                name: value, creator: "", detail: "", extra: "", collectedAt: now
            )
        }

        // Every other `user` row survives: `replaceRecords` swaps the whole
        // source, so handing it only these four would erase the name, the
        // education and everything else that shares it.
        let replaced = Set(rows.map(\.dataType))
        let kept = records.filter { $0.source == "user" && !replaced.contains($0.dataType) }
        replaceRecords(from: "user", with: kept + rows)

        // The gender preference goes to its column too, for the reason spelled
        // out on `setCommunicationStyle`: it is one of the six answers the
        // launch route branches on, and a record arrives after the route.
        // Declaration order again, so an unchanged set does not look changed.
        let interested = DatingPreferences.Gender.allCases
            .filter(preferences.genders.contains)
            .map(\.rawValue)
        Task { await SyncService.shared.pushUserObject(interestedIn: interested) }

        if preferences.isPaused {
            withdrawDiscoveryCard()
        } else {
            publishDiscoveryCard()
        }
    }

    func resumeDisconnectIfNeeded() {
        if SyncService.hasPendingDisconnect(owner: AccountScope.current) { disconnectAll() }
    }

    /// Reset once the server has durably accepted the request. File removal
    /// continues there even if this app is terminated.
    func disconnectAll() {
        guard !disconnectRequestRunning else { return }
        let owner = AccountScope.current
        guard UUID(uuidString: owner) != nil else {
            disconnectAllError = "Sign in to the account you want to disconnect."
            return
        }

        disconnectRequestRunning = true
        disconnectAllError = nil
        cancelImports()
        personalityRevision &+= 1
        googleOAuth.startRevocation()
        googleCalendarOAuth.startRevocation()
        if AppConfig.xReplayEnabled { xOAuth.startRevocation() }
        outlookCalendarOAuth.disconnect()
        spotifyOAuth.disconnect()
        xboxOAuth.disconnect()
        StreamingCredentials.deleteAll()
        DuolingoDistiller.forget()

        Task {
            defer { disconnectRequestRunning = false }
            await SyncService.shared.pauseHealthReplay(owner: owner)
            let canReset = await XReplayStore.shared.beginErasure(owner: owner)
            if canReset {
                await disconnectAll(owner: owner)
                await XReplayStore.shared.finishErasure(owner: owner)
            } else if AccountScope.current == owner {
                disconnectAllError = "An X archive cleanup is already running. Try disconnecting again."
            }
            await SyncService.shared.resumeHealthReplay(owner: owner)
        }
    }

    private func disconnectAll(owner: String) async {
        guard AccountScope.current == owner else { return }
        let result = await LibraryPhotoUploader.erase(owner: owner) {
            await SyncService.shared.deleteEverything(expectedOwner: owner)
        }
        guard AccountScope.current == owner else { return }
        if let failure = result.resetFailure {
            disconnectAllError = "Couldn’t confirm the reset. \(failure) Tap Disconnect all to retry."
            return
        }

        let archiveFailure = await RawArchive.shared.discardLocalImports(owner: owner)
        guard AccountScope.current == owner else { return }

        var cleanupFailure = result.photoFailure ?? archiveFailure
        do {
            try await SemanticIngestionService.shared.discardPendingImports(owner: owner)
            try XReplayStore.purgeLocal(owner: owner)
            try PendingHealthReplayStore.forAccount(owner).clear()
        } catch {
            cleanupFailure = "Couldn’t remove queued imports from this device."
        }
        guard AccountScope.current == owner else { return }
        #if WRITTEN_CAMPUS_PROFILE
        // The acknowledged account reset invalidates this job on the server.
        campusScope?.clearStop()
        campusProfile = CampusProfile()
        #if WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS
        campusAnchors = CampusAnchorQueue()
        #endif
        #endif
        syncFailure = nil
        xArchiveAccount = nil
        records.removeAll { $0.source != "user" }
        knownConnections = knownConnections.filter { $0 == "user" }
        #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
        profileImports = PersonalityImportWindow()
        PersonalityImportWindow.unstagedSources = []
        #endif
        setPersonality(nil)
        chronotype = nil
        hourlyActivity = []
        sports = []
        averageDailySteps = nil
        ConnectionStore.save(knownConnections)
        RecordStore.save(records)
        LifestyleStore.clear()
        recomputeDerived()
        distillationCleared &+= 1
        if let cleanupFailure {
            disconnectAllError = "Disconnected. \(cleanupFailure) Tap Disconnect all to retry."
            return
        }
        SyncService.finishPendingDisconnect(owner: owner)
        guard !SyncService.hasPendingDisconnect(owner: owner) else {
            disconnectAllError = "Disconnected. Couldn’t finalize the reset on this device. Tap Disconnect all to retry."
            return
        }
        publishDiscoveryCard()
    }

    /// Erases rows belonging to a source that has been archived.
    ///
    /// **Only Spotify, and it is an obligation rather than housekeeping.** Its
    /// Developer Terms forbid storing Spotify Content in a third-party
    /// database, and beta testers who connected it have rows in Postgres right
    /// now. Taking the source out of `Modality.sources` stops anybody *new*
    /// storing any; it does nothing about what is already there, and "we
    /// stopped offering it" is not an answer to "you are still holding it".
    ///
    /// **YouTube is deliberately not swept.** Its data may be kept for 30 days
    /// and is; the difference is that Spotify's may not be kept at all. Testers
    /// keep the *Delete what was read* and *Disconnect YouTube* controls on the
    /// dashboard, so removing theirs is their decision rather than one taken
    /// for them at launch — and `0016` sweeps it on schedule regardless.
    ///
    /// Runs on every launch and costs nothing after the first: with no rows,
    /// the DELETE matches nothing and the local filter removes nothing.
    func purgeArchivedSources() {
        #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
        try? PendingHealthReplayStore.forAccount(AccountScope.current).removeSummary("spotify")
        PersonalityImportWindow.unstagedSources.remove("spotify")
        #endif
        let hadRows = records.contains { $0.source == "spotify" }
        records.removeAll { $0.source == "spotify" }
        knownConnections.remove("spotify")
        if hadRows {
            ConnectionStore.save(knownConnections)
            RecordStore.save(records)
            recomputeDerived()
        }

        Task.detached(priority: .utility) {
            await SyncService.shared.deleteSource("spotify")
        }
    }

    /// Takes this person out of the pool without touching anything else.
    ///
    /// **Deleting the card is the whole of pausing**, and it gives exactly what
    /// the setting promises: `DiscoveryService` reads `discovery_cards`, so no
    /// card means nobody new is shown this person — while `likes`,
    /// `conversations` and `messages` are untouched, so invitations already
    /// sent stay valid and existing threads keep working. No column, no
    /// migration, and nothing downstream has to learn a new state.
    private func withdrawDiscoveryCard() {
        Task.detached(priority: .utility) {
            await DiscoveryCardService.shared.withdraw()
        }
    }

    /// Marks a record removed if it belongs to something banned. Rows are kept
    /// and annotated rather than deleted — see `DistilledRecord.markedRemoved`.
    private func applyingBans(_ record: DistilledRecord) -> DistilledRecord {
        // Already withheld, by whoever. Nothing here can change that.
        guard !record.isRemovedByUser else { return record }

        // **Before the empty-ban-list guard, and that ordering is the whole
        // point.** Withholding a medical or political title is not conditional
        // on the user having struck anything off — and almost nobody has. Put
        // below the guard, this filter would have done nothing for the great
        // majority of people while reading as though it worked.
        if record.dataType == "event",
           let kind = SensitiveEvents.kind(of: record.name) {
            return record.markedRemoved(reason: kind.rawValue)
        }

        guard !bans.isEmpty else { return record }

        // The order is preserved: artist, channel, sport, show, event. It only
        // matters where a row could match two kinds, which is rare and unchanged.
        for kind in BanList.Kind.contentKinds
        where record.matches(kind: kind, keys: bans.keys(kind)) {
            return record.markedRemoved(reason: kind.removalReason)
        }

        return record
    }

    /// Everything read off the records, in one pass, whenever they change.
    ///
    /// Re-distilling the same source with the same library produces an equal
    /// `TreeState`, so the tree won't re-animate for no reason.
    private func recomputeDerived(fallbackLifestyle: LifestyleHighlights.Summary? = nil) {
        // Before the branches, because the loop below asks `connectedSources`
        // what is connected and this is half of its answer. It sat at the foot
        // of this method while nothing here read it.
        returnedSources = Set(records.lazy
            .filter { $0.dataType != AppleMusicImport.subscriptionDataType }
            .map(\.source))

        // Replay the saved fitness records before building views that consume them.
        if let summary = LifestyleHighlights.replay(in: records) ?? fallbackLifestyle {
            applyLifestyle(summary)
        }

        var state = TreeMetrics.state(from: records)
        state.branches[.lifestyle] = TreeMetrics.lifestyleMetrics(
            sports: sports,
            chronotypeDays: chronotype?.days,
            hasSignals: chronotype != nil || averageDailySteps != nil || !hourlyActivity.isEmpty
        )
        // **A connected source grows its branch whether or not it left rows.**
        // `TreeMetrics` measures records and answers `nil` for none, which is
        // right as a measurement and wrong as an answer to "has this been
        // connected" — the two questions had been one, and a legitimately empty
        // YouTube was therefore indistinguishable from an untouched one. Every
        // consumer reads `branches`: `nextModality` kept offering the same
        // modality, no `ConnectedBar` appeared, the badge ring stayed empty and
        // the plant stayed at stage zero.
        //
        // Zero volume rather than a fabricated size, so the branch is short and
        // sparse — which is the honest picture. `TreeSkeleton` handles it: the
        // log scale takes volume 0 to a minimum-length limb at two levels
        // rather than to nothing.
        //
        // Lifestyle is set above and may be `nil` while Health is connected —
        // it goes through this too, which is the same answer its own cache
        // gives and one fewer special case.
        for modality in Modality.allCases where state.branches[modality] == nil {
            guard !connectedSources(for: modality).isEmpty else { continue }
            // **`ModalityMetrics.none` spelled out, never `.none`.** The
            // subscript's type is `ModalityMetrics?`, so a leading-dot `.none`
            // resolves to `Optional.none` — it compiles, assigns nil, and does
            // exactly nothing. Written that way first, and the branch still
            // refused to grow with the connection sitting in the store.
            state.branches[modality] = ModalityMetrics.none
        }
        if !state.canOpen(.personality) { state.branches.removeValue(forKey: .personality) }
        treeState = state
        skeleton = TreeSkeleton.make(from: treeState, seed: Self.treeSeed)
        // **Sixty, not six.** The cards ranked six and stopped, which was right
        // while the list ran down the page — it is now a bounded scroller, so
        // the ceiling is about what is worth ranking rather than what fits.
        // Sixty is deep enough that somebody can find a band they half remember
        // and shallow enough that the tail of one-play artists stays out.
        musicArtists = MusicHighlights.topArtists(in: records, limit: Self.rankedEntries)
        podcastShows = ListeningHighlights.shows(in: records)
        events = ListeningHighlights.events(in: records)
        identity = IdentitySummary.summary(in: records)
        // After `identity`, which it reads for the age offset and the district.
        let previousSong = exampleProfile.song
        exampleProfile = ExampleProfile.make(
            identity: identity, records: records,
            interests: DatingPreferencesStore.saved?.genders ?? [],
            fetchedHook: fetchedHook
        )
        if exampleProfile.song != previousSong { resolveHook() }
        lastCollectedAt = records.map(\.collectedAt).max()
    }

    /// Looks up the chorus of the current top song and re-publishes the profile
    /// with it.
    ///
    /// Fire-and-forget on purpose: the card is already on screen by the time
    /// this runs, and a caption that improves a moment later is far better than
    /// a screen that waits on a network call to draw. A failure changes nothing
    /// — the bundled hook or the "On repeat" line is already showing.
    private func resolveHook() {
        fetchedHook = nil
        guard let song = exampleProfile.song, song != fetchedHookSong else { return }
        fetchedHookSong = song

        Task { [song] in
            guard let hook = await LyricsService.shared.hook(
                artist: song.artist, title: song.title
            ) else { return }
            // The library may have moved on while the request was in flight.
            guard exampleProfile.song == song else { return }

            fetchedHook = hook
            exampleProfile = ExampleProfile.make(
                identity: identity, records: records,
                interests: DatingPreferencesStore.saved?.genders ?? [],
                fetchedHook: hook
            )
        }
    }

#if DEBUG
    /// TEMPORARY — debug only. Steps the tree through its stages without
    /// connecting anything, so the growing animation can be watched end to end.
    /// It drives the same published state a real distillation does, so the
    /// watering, the dissolve and the redraw all run exactly as they would.
    ///
    /// Walks every `Modality`, not just the connectable ones, and wraps back to
    /// bare soil after the last.
    /// How far the preview stepper walks: the illustrated stages only. Past
    /// them the plant is generated geometry, which is not what the stepper is
    /// for — and connecting a fourth or fifth source is not a thing the app can
    /// do yet either.
    ///
    /// Capped at the modalities that exist: the crown (stage 5, games and pets)
    /// is drawn but has no sources yet, and stepping to a count the preview
    /// cannot connect would just show the canopy twice.
    /// Every illustrated stage, the sapling included: the preview "connects"
    /// from `Modality.allCases`, so games is reachable here though no user can
    /// connect it yet. Drives the debug-only "Stage n/5" button.
    static let previewStages = SeedlingStage.allCases.count - 1

    /// **A pretend connection to one branch** — games or pets, which have no
    /// integration yet (owner, 2026-11-27). The same pretend distillation as
    /// the stepper below — the watering can and its banner, named by the
    /// branch the caller asked for — then the branch is added.
    ///
    /// From the canopy either one grows the sapling; the second, or either
    /// again, changes no stage, so the plant waters and settles back without
    /// advancing — exactly what connecting another calendar does to Events.
    func previewConnect(_ modality: Modality) {
        guard !isDistilling else { return }
        youtubeStatus = .running
        Task {
            try? await Task.sleep(nanoseconds: 1_800_000_000)
            var branches = treeState.branches
            if branches[modality] == nil {
                let step = branches.count
                branches[modality] = ModalityMetrics(
                    volume: 60 + 45 * step,
                    diversity: min(0.9, 0.35 + 0.13 * Double(step)),
                    dominantShare: max(0.15, 0.55 - 0.08 * Double(step))
                )
            }
            treeState = TreeState(branches: branches)
            skeleton = TreeSkeleton.make(from: treeState, seed: Self.treeSeed)
            youtubeStatus = .idle
        }
    }

    func advancePreviewStage() {
        guard !isDistilling else { return }

        // Runs through a pretend distillation rather than snapping the state,
        // so the watering can appears and pours the way it does for a real
        // connection — the can is tied to `isDistilling`, so a straight state
        // change would skip it.
        youtubeStatus = .running
        let next = treeState.branches.count >= Self.previewStages ? 0 : treeState.branches.count + 1
        Task {
            try? await Task.sleep(nanoseconds: 1_800_000_000)
            applyPreview(connected: next)
            youtubeStatus = .idle
        }
    }

    /// Seeds the state as though the first `connected` modalities had been
    /// distilled. Snaps — no faked delay, no watering — because the launch
    /// argument exists to be screenshotted, not watched; the stepper above adds
    /// the pretend distillation when the animation is the thing being looked at.
    func applyPreview(connected: Int) {
        var branches: [Modality: ModalityMetrics] = [:]
        var seeded: [DistilledRecord] = []

        // `allCases`, not `offered`: the preview may 'connect' games and pets,
        // which nobody can yet, so `-stage 5` reaches the sapling and its badges.
        for (step, modality) in Modality.allCases.filter({ $0 != .personality }).prefix(max(0, connected)).enumerated() {
            // A record per source, so the "Connected to …" bar has app marks to
            // show. Without them the preview walks the stages but never
            // exercises the thing the bar is for.
            for source in modality.sources {
                seeded += previewRecords(for: source)
            }
            branches[modality] = ModalityMetrics(
                volume: 60 + 45 * step,
                diversity: min(0.9, 0.35 + 0.13 * Double(step)),
                dominantShare: max(0.15, 0.55 - 0.08 * Double(step))
            )
        }

        records = seeded
        recomputeDerived(fallbackLifestyle: .empty)
        knownConnections.formUnion(seeded.map(\.source))
        // The fixture's own branch metrics, not the ones the records imply:
        // the point of the stepper is to reach a stage, not to measure one.
        treeState = TreeState(branches: branches)
        skeleton = TreeSkeleton.make(from: treeState, seed: Self.treeSeed)
    }

    private static let previewDayFormatter: DateFormatter = {
        let formatter = DateFormatter()
        formatter.dateFormat = "yyyy-MM-dd"
        return formatter
    }()

    /// Stand-in records for one source.
    ///
    /// Music sources get *songs*, not a single marker row: the dashboard ranks
    /// artists by song count, so a marker would leave its card empty and the
    /// layout unexaminable. Counts descend so the ranking has something to sort,
    /// and the names are a mix of scripts because the real libraries this is
    /// standing in for are — a card that only fits Latin names is broken.
    ///
    /// No `artwork=`: these are the monogram path, which is also what real
    /// records distilled before the distillers kept image URLs will show.
    private func previewRecords(for source: String) -> [DistilledRecord] {
        let now = Date()

        if source == "apple_calendar" {
            // Two booked and two typed, because telling those apart is the whole
            // point of the source: `booked=1` is set from a `url`, which
            // ticketing sites write back and a person typing an entry does not.
            let events: [(String, String, Bool, Int)] = [
                ("Laufey — The Bewitched Tour", "The Pageant", true, 7),
                ("St. Louis CITY SC vs Austin FC", "Energizer Park", true, 1),
                ("Climbing with Sam", "Upper Limits", false, 3),
                ("Book club", "", false, 4)
            ]
            return events.enumerated().map { index, event in
                let (title, place, booked, weekday) = event
                var extra = "calendar=Personal;weekday=\(weekday);weekend=\(weekday == 1 || weekday == 7 ? 1 : 0);hour=19"
                if booked { extra += ";booked=1;url=https://example.com/tickets/\(index)" }
                return DistilledRecord(
                    source: "apple_calendar", dataType: "event", itemID: "preview_event_\(index)",
                    name: title, creator: "", detail: place, extra: extra, collectedAt: now
                )
            }
        }

        if source == "youtube" {
            // Subscriptions and likes, since the media card ranks one against
            // the other. Two of the five are subscribed, and one of those is
            // deliberately mid-table so the boost is visible in the order.
            let channels = [("LE SSERAFIM", 9, false), ("BABYMONSTER", 6, true),
                            ("DaftTaengk", 5, false), ("i-dle (아이들)", 3, true),
                            ("Rock Music", 2, false)]
            // Real-looking likes at the head of the list, standing in for the
            // shape of a real one: a music video, and a handful from one comedy
            // channel.
            //
            // The proportions are the point. The MV is first, so the profile has
            // to *skip* it to honour the two-ontology rule rather than merely
            // being assumed to. And the comedy clips are several rather than
            // one, because a single like no longer earns a line — see
            // `ExampleProfile.minimumLikesForInterest`. One stray clip sitting
            // at the top of the like list used to decide a whole bio line.
            var rows: [DistilledRecord] = [
                DistilledRecord(
                    source: source, dataType: "liked_video", itemID: "yt-mv",
                    name: "Official MV — 청춘 (Youth)", creator: "LE SSERAFIM",
                    detail: "The official music video.",
                    // **YouTube's own labels, because nothing else may place a
                    // channel.** `Ontology.terms` reads `topics`, `tags` and
                    // `category_id` and drops anything carrying none of them —
                    // III.E.4.h forbids inferring a channel's category — so a
                    // fixture without them exercises only the refusal. Some rows
                    // below deliberately still lack them, which is the other
                    // half of the test.
                    extra: "channel_id=chan-LE SSERAFIM;category_id=10;topics=Music",
                    collectedAt: now
                )
            ]
            rows += ["Socially inept", "Group chats, ranked", "My roommate's start-up",
                     "The worst party I ever threw"].enumerated().map { index, title in
                DistilledRecord(
                    source: source, dataType: "liked_video", itemID: "yt-comedy-\(index)",
                    name: title, creator: "Socially Inept",
                    detail: "Stand-up comedy from a tech-adjacent basement.",
                    // Creator tags rather than a topic, so the second of the
                    // three readers gets exercised too.
                    extra: "channel_id=chan-Socially Inept;tags=comedy|standup",
                    collectedAt: now
                )
            }
            rows += channels.flatMap { name, likes, subscribed -> [DistilledRecord] in
                var channelRows: [DistilledRecord] = []
                if subscribed {
                    channelRows.append(
                        DistilledRecord(
                            source: source, dataType: "subscription", itemID: "chan-\(name)",
                            name: name, creator: name, detail: "",
                            // `channels.list` supplies these for a subscription;
                            // `subscriptions.list` alone would not, which is why
                            // the distiller makes a second call.
                            extra: "subscribed_at=;topics=Music", collectedAt: now
                        )
                    )
                }
                channelRows += (0..<likes).map { index in
                    DistilledRecord(
                        source: source, dataType: "liked_video", itemID: "\(name)-\(index)",
                        name: "Preview video \(index + 1)", creator: name, detail: "",
                        extra: "channel_id=chan-\(name)", collectedAt: now
                    )
                }
                return channelRows
            }
            return rows
        }

        if source == "health" {
            // Age, sex and a district, so the identity card has something to
            // draw. The simulator has no Health characteristics and no GPS fix
            // worth reverse-geocoding, so this is the only way to see it.
            var rows: [DistilledRecord] = [
                DistilledRecord(source: "health", dataType: "age", itemID: "age",
                                name: "29", creator: "", detail: "",
                                extra: "birth_year=1997", collectedAt: now),
                DistilledRecord(source: "health", dataType: "biological_sex", itemID: "biological_sex",
                                name: "Male", creator: "", detail: "",
                                extra: "raw=2", collectedAt: now),
                DistilledRecord(source: "location", dataType: "place", itemID: "current",
                                name: "Clayton, St. Louis", creator: "", detail: "United States",
                                extra: "district=Clayton;city=St. Louis;region=MO;country=United States",
                                collectedAt: now)
            ]
            rows += healthActivityFixture(now: now)
            return rows
        }

        if ["apple_music", "spotify"].contains(source) {
            return musicFixture(for: source, now: now)
        }

        return [
            DistilledRecord(
                source: source, dataType: "preview", itemID: "preview",
                name: "Preview", creator: "", detail: "", extra: "", collectedAt: now
            )
        ]
    }

    /// The health branch's activity data, kept apart from the identity rows so
    /// each reads as one thing.
    private func healthActivityFixture(now: Date) -> [DistilledRecord] {
        let source = "health"
        // Four weeks of a fairly early riser, with a weekend lie-in and one
            // 05:00 outlier — enough for the median and the spread to be doing
            // visible work rather than echoing a single number. The simulator's
            // Health store is empty and can't be seeded from the command line,
            // so this is the only way to see the card without a device.
            let wakes = ["06:00", "07:00", "07:00", "06:00", "07:00", "09:00", "10:00",
                         "07:00", "06:00", "07:00", "07:00", "08:00", "09:00", "10:00",
                         "05:00", "07:00", "06:00", "07:00", "07:00", "09:00", "09:00",
                         "07:00", "07:00", "06:00", "08:00", "07:00", "10:00", "09:00"]
            var rows: [DistilledRecord] = wakes.enumerated().map { index, wake in
                let day = Calendar.current.date(byAdding: .day, value: -index, to: now) ?? now
                let label = Self.previewDayFormatter.string(from: day)
                return DistilledRecord(
                    source: source, dataType: "activity_day", itemID: label, name: label,
                    creator: "", detail: "",
                    extra: "exercise_min=\(20 + index % 25);active_kcal=\(320 + index * 7);"
                        + "steps=\(6000 + index * 130);first_move=\(wake)",
                    collectedAt: now
                )
            }

            // A day shaped like a commute, a lunch walk and an evening peak.
            let curve: [Double] = [0.2, 0.1, 0.1, 0.1, 0.2, 0.6, 1.8, 4.2, 6.0, 5.1, 4.4, 5.0,
                                   6.8, 5.4, 4.6, 4.9, 5.6, 7.4, 8.2, 6.1, 4.2, 2.8, 1.4, 0.6]
            let total = curve.reduce(0, +)
            rows += curve.enumerated().map { hour, weight in
                let label = String(format: "%02d:00", hour)
                return DistilledRecord(
                    source: source, dataType: "activity_hour", itemID: label, name: label,
                    creator: "", detail: "",
                    extra: "hour=\(hour);steps=\(Int(weight * 180));"
                        + String(format: "share=%.4f", weight / total),
                    collectedAt: now
                )
            }

        let sports = [("Running", 12, 42), ("Strength training", 8, 55),
                          ("Cycling", 5, 70), ("Yoga", 3, 30)]
            rows += sports.flatMap { name, count, minutes in
                (0..<count).map { index in
                    DistilledRecord(
                        source: source, dataType: "workout", itemID: "\(name)-\(index)",
                        name: name, creator: "Apple Watch", detail: "",
                        extra: "duration_min=\(minutes);energy_kcal=\(minutes * 9)",
                        collectedAt: now
                    )
                }
            }
        return rows
    }

    /// The music branch's artists.
    private func musicFixture(for source: String, now: Date) -> [DistilledRecord] {
        // Genres too, so the genre bar has something to draw. Only Apple Music
        // carries them, and it needs a physical device, so without this the
        // block cannot be seen in the simulator at all.
        let cast = [("周杰倫 Jay Chou", 9, "Mandopop|Pop"), ("David Tao", 7, "Mandopop|R&B"),
                    ("潮池蓝", 5, "C-Pop"), ("Leehom Wang", 4, "Mandopop"),
                    ("Joker Xue", 3, "C-Pop|Ballad"), ("Where Winds Meet", 2, "Soundtrack")]
        // Rank 1 is a real title with a real hook, so the example profile's
        // caption can be seen doing what it does rather than only its fallback.
        // Rank 2 onward stay generic — they feed the artist counts, and naming
        // sixty songs would be inventing a library rather than standing in for one.
        var rows: [DistilledRecord] = [
            DistilledRecord(
                source: source,
                // **A type the distiller actually writes.** This was
                // `top_track`, which no source has ever produced, so the fixture
                // exercised none of the paths that read music — `MusicHighlights`
                // ranks `songTypes` and so does `Ontology`, and both saw an empty
                // library while the preview looked populated.
                dataType: "library_song",
                itemID: "\(source)-hooked",
                name: "青花瓷",
                creator: "周杰倫 Jay Chou",
                detail: "rank=0",
                extra: "preview=1;album=我很忙;genres=Mandopop|Pop",
                collectedAt: now
            )
        ]
        rows += cast.flatMap { artist, songs, genres in
            (0..<songs).map { index in
                DistilledRecord(
                    source: source,
                    // **A type the distiller actually writes.** This was
                // `top_track`, which no source has ever produced, so the fixture
                // exercised none of the paths that read music — `MusicHighlights`
                // ranks `songTypes` and so does `Ontology`, and both saw an empty
                // library while the preview looked populated.
                dataType: "library_song",
                    itemID: "\(source)-\(artist)-\(index)",
                    name: "Preview song \(index + 1)",
                    creator: artist,
                    detail: "rank=\(index + 1)",
                    extra: "preview=1;album=Preview;genres=\(genres)",
                    collectedAt: now
                )
            }
        }
        return rows
    }
#endif

    // MARK: - Export

    /// **The row says "Download my data", and until now it did not.**
    /// `CSVExporter` writes the eight columns of `DistilledRecord` — Written's
    /// *reading* of the sources — while the bodies those readings came from sat
    /// in `RawArchive` and left with nobody. A control whose label promises the
    /// whole thing should hand over the whole thing.
    ///
    /// The CSV is unchanged and travels inside the bundle under its old name,
    /// so a spreadsheet built on the old file still opens.
    ///
    /// **Assembled off the main actor**, because it copies every archived file
    /// and zips them: a library of a few thousand rows is a few megabytes, and
    /// doing that on the main thread is how a button becomes a frozen screen.
    func prepareExport() {
        let csv = CSVExporter.makeCSV(from: records)
        let rows = records.count
        Task { [weak self] in
            let archives = await RawArchive.shared.staged()
            let bundle = ArchiveExporter.bundle(csv: csv, archives: archives)
            await MainActor.run {
                guard let self else { return }
                guard let bundle else {
                    // **Never present an empty file.** A save sheet that writes
                    // nothing is a successful-looking answer to a question that
                    // was never asked, which is this codebase's recurring shape
                    // of defect.
                    self.exportResultMessage = "Couldn't assemble the download."
                    return
                }
                self.exportedArchiveCount = archives.count
                self.exportedRecordCount = rows
                self.exportDocument = DataArchiveDocument(data: bundle)
                self.isExporterPresented = true
            }
        }
    }

    func handleExportResult(_ result: Result<URL, Error>) {
        switch result {
        case .success:
            // Both numbers, because they are two different things and a person
            // asking for their data is owed the distinction: what Written read,
            // and what the sources said.
            exportResultMessage = exportedArchiveCount > 0
                ? "Saved. \(exportedRecordCount) distilled records and "
                  + "\(exportedArchiveCount) raw source files."
                : "Saved. \(exportedRecordCount) distilled records."
        case .failure(let error):
            exportResultMessage = "Export failed: \(error.localizedDescription)"
        }
    }
}
