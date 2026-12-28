import SwiftUI

/// The distillation screen: a tree the user grows by connecting apps.
///
/// Each connected modality becomes a branch, and the branch's shape carries how
/// varied that part of their footprint is — see `TreeMetrics` and
/// `TreeSkeleton`. Connecting waters the tree and it redraws itself outward.
struct GrowProfileView: View {
    /// Owned by `HomeView`, not by this screen: the dashboard reads the same
    /// records, and the two have to be looking at one distillation.
    @ObservedObject var viewModel: DistillViewModel
    @ObservedObject private var network = Reachability.shared

    init(
        viewModel: DistillViewModel,
        isOnboarding: Bool = false,
        isVisible: Bool = true,
        onReviewFinished: @escaping () -> Void = {},
        onOpenToon: @escaping (GardenDraw) -> Void = { _ in },
        onRevealDrag: @escaping (CGFloat) -> Void = { _ in },
        onRevealEnd: @escaping (Bool) -> Void = { _ in }
    ) {
        self.viewModel = viewModel
        self.isOnboarding = isOnboarding
        self.isVisible = isVisible
        self.onReviewFinished = onReviewFinished
        self.onOpenToon = onOpenToon
        self.onRevealDrag = onRevealDrag
        self.onRevealEnd = onRevealEnd
        _displayedSkeleton = State(initialValue: viewModel.skeleton)
        #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
        let owner = AccountScope.current
        let session = PersonalityReviewSession(owner: owner, previousBloom: PersonalityAnalysis.bloomedImportID,
                                               previousOpening: PersonalityAnalysis.openedImportID)
        _reviewSession = State(initialValue: session)
        #endif
        if let saved = viewModel.personality {
            #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
            let opened = saved.hasOpenedFlower(owner: owner, review: session)
            #else
            let opened = saved.completed
            #endif
            if opened || viewModel.treeState.canOpen(.personality) {
                _rose = State(initialValue: opened ? .bloom : .bud)
            }
        }
    }

    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var rose: RoseGarden.Stage = .sapling
    @State private var rainBegan = Date()
    @State private var personalitySheetOwner: String?
    @State private var justImported: UUID?
    #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
    @State private var reviewSession: PersonalityReviewSession
    @State private var nextReview: ReviewDestination?
    @State private var tappedRevealID: UUID?

    private struct ReviewDestination: Equatable {
        let owner: String
        let importID: UUID
        let firstBloom: Bool
    }

    private var revealImportID: UUID? {
        guard rose == .bloom, nextReview == nil, rosePresentation.readyToOpen,
              let analysis = rosePresentation.analysis, UUID(uuidString: AccountScope.current) != nil
        else { return nil }
        return analysis.importID
    }

    private var reviewDestination: ReviewDestination? {
        guard let nextReview, rose == .bloom, rosePresentation.active,
              nextReview.owner == AccountScope.current,
              nextReview.importID == viewModel.personality?.importID,
              reviewSession.isClosed(owner: nextReview.owner, importID: nextReview.importID)
        else { return nil }
        return nextReview
    }
    #endif
    private var onReviewFinished: () -> Void
    private var onOpenToon: (GardenDraw) -> Void

    /// Whether this is the first time through, before "Explore" has been
    /// tapped. The arrow and the pull-up exist only here: during onboarding
    /// there is no tab bar, so the garden has to carry the way onward itself.
    /// In regular use the bar does that job and an arrow would be a second
    /// route to the same place.
    var isOnboarding = false

    /// Whether the garden is the tab on screen, as `ChatView` and `DashboardTab`
    /// are each told. Only the badges read it, and only to stop their clock
    /// while nobody is looking at them — every tab stays mounted, so a bob left
    /// running behind Explore would redraw for the life of the app.
    var isVisible = true

    var onRevealDrag: (CGFloat) -> Void = { _ in }

    /// The finger left the screen: `true` to go through to the dashboard,
    /// `false` to settle back onto the garden.
    var onRevealEnd: (Bool) -> Void = { _ in }

    /// Back to sign-in. Only the debug button in the header calls it today.

    @State private var dismissedOrderArchives: Set<String> = []
    @State private var growth: Double = 0
    @State private var isWatering = false
    @State private var hasDrawnOnce = false
    /// Which modality the source picker is open for, `nil` when it is closed.
    ///
    /// One piece of state rather than a boolean beside a modality: setting both
    /// together raced the sheet's own content capture, so `-pick media` opened
    /// on music. `.sheet(item:)` reads the modality *from* the thing that
    /// presents it, and cannot disagree with itself.
    @State private var pickedModality: Modality?

    /// What the picker was asked for, held between the tap and the sheet
    /// finishing its dismissal. See the `.sheet`'s `onDismiss`.
    @State private var chosenSource: String?
    #if WRITTEN_CAMPUS_STUDENT
    @State private var campusPickerOwner: String?
    #endif

    /// The tree currently on screen, which lags the view model's by one
    /// watering: the new shape must not appear until the can has poured, or the
    /// tree visibly grows before anything waters it.
    /// The plant currently drawn, seeded from the view model in `init`.
    ///
    /// **Not `.empty`, and that is the whole of the re-assembling bug.** Starting
    /// bare meant `SeedlingView` first appeared at `.sprout` and played its
    /// entrance — a seed pushing out of the soil — before `growTree` set the real
    /// skeleton a moment later and it grew the rest of the way. So every launch
    /// replayed a plant the reader had already grown, and no amount of settling
    /// inside `SeedlingView` could help: by the time the true stage arrived the
    /// sprout was already climbing.
    ///
    /// `DistillViewModel.init` loads `RecordStore` and `LifestyleStore`
    /// synchronously, so the skeleton is right here before the first frame — the
    /// same reason `ConversationView` seeds its messages in `init` rather than in
    /// `.task`, which runs one frame too late.
    @State private var displayedSkeleton: TreeSkeleton
    @State private var treeOpacity: Double = 1

    /// How far up its climb the stem is, mirroring `SeedlingView`'s own value so
    /// the badge pinned to the leaves rises with them rather than jumping when
    /// the stage changes.
    @State private var leafLift: CGFloat = 0

    /// Set once, when the first pair of leaves has opened. The badge stays put
    /// after that — it moves with the leaves, but it doesn't re-enter.
    @State private var hasBadgeArrived = false

    /// The same per shoot, keyed by its id: each waits for its own last leaflet
    /// to finish opening.
    @State private var hasShootBadgeArrived: [Int: Bool] = [:]
    /// Games' and pets' badges at the canopy, which hang off its top sprout and
    /// so wait for it to open, as every shoot's badge waits for its shoot.
    @State private var hasSproutBadgesArrived = false
    /// The badges' blend toward the sapling artwork's pins: from `from` to
    /// `to`, starting at `start`, over the plant's climb. See `saplingBadge`.
    @State private var saplingBlendFrom: Double = 0
    @State private var saplingBlendTo: Double = 0
    @State private var saplingBlendStart: Date = .distantPast

    private func saplingBlend(at date: Date) -> CGFloat {
        let t = min(max(date.timeIntervalSince(saplingBlendStart) / Self.saplingBlendDuration, 0), 1)
        let eased = t * t * (3 - 2 * t)
        return CGFloat(saplingBlendFrom + (saplingBlendTo - saplingBlendFrom) * eased)
    }

    /// The growth value the badges are placed at: `leafLift`, except on the
    /// climb to and from the sapling, where it comes off the same clock as the
    /// blend — so every part of every badge is at one point each frame.
    private func badgeLift(at date: Date) -> CGFloat {
        guard saplingBlendFrom > 0 || saplingBlendTo > 0 else { return leafLift }
        return 4 + saplingBlend(at: date)
    }

    /// The plant's climb to the sapling (`SeedlingView.saplingClimbDuration`).
    private static let saplingBlendDuration: Double = SeedlingView.saplingClimbDuration

    /// Aim the blend at the stage; animated when the plant grows in place and
    /// the clock is running, immediate otherwise.
    private func aimSaplingBlend(at stage: SeedlingStage?, animated: Bool) {
        let target: Double = stage == .sapling ? 1 : 0
        let now = Date()
        let current = Double(saplingBlend(at: now))
        saplingBlendFrom = animated && isBadgeFloating ? current : target
        saplingBlendTo = target
        saplingBlendStart = now
    }

    /// The source being distilled, captured when the work starts. Read from
    /// `nextModality` as it goes it would change to the *following* source the
    /// moment the records land, and the banner would rename itself while it was
    /// still fading out.
    @State private var distillingModality: Modality?
    /// Which branch the user actually asked for, as opposed to which one the
    /// plant would grow next.
    ///
    /// **These stopped being the same thing when the badges became tappable.**
    /// A re-distillation of an already-connected source is not the next step in
    /// the sequence, so reading `nextModality` named the wrong branch in the
    /// banner and left the ring on the tapped badge sitting at a full circle —
    /// no progress anywhere, which reads as the tap having done nothing.
    @State private var requestedModality: Modality?

    /// The last branch a distillation was actually started for, kept **after**
    /// that distillation ends.
    ///
    /// **This is the difference between a failure being reported and a failure
    /// being swallowed.** The prompt card was built for `nextModality` and asked
    /// *that* branch what went wrong, which is right only while the two agree.
    /// Connect a source out of sequence — Lifestyle first, when Media is next —
    /// and the error is recorded against Lifestyle while the card interrogates
    /// Media, gets nil, and draws "Ready to grow?" as though nothing had been
    /// tried. The watering can runs, the screen returns to exactly how it was,
    /// and nothing anywhere says why: reported as "it just keeps loading and
    /// never ended", because with no ending drawn there is no way to tell that
    /// it ended.
    ///
    /// `requestedModality` already knows the answer and is deliberately cleared
    /// when the run finishes (`onChange` below) so the next run cannot inherit
    /// it — which is the same moment the error needs it. Hence a second
    /// property that outlives the run and is replaced only by the next attempt.
    @State private var lastAttempted: Modality?
    @State private var distillProgress: Double = 0
    /// The sources running at the last `onChange`, so a new run can be told
    /// from an old one ending.
    @State private var watchedSources: Set<String> = []
    @State private var progressWalk: Task<Void, Never>?

    /// How far the arrow is lifted, in points. Driven a hop at a time by
    /// `startBobbing`.
    @State private var arrowLift: CGFloat = 0
    @State private var bobbing: Task<Void, Never>?
    /// Whether a reveal drag is in flight.
    ///
    /// A flag rather than the live offset. Storing the offset here meant a
    /// `@State` write on every touch event, so each frame rebuilt this view *and*
    /// `HomeView` — and the offset is not needed locally anyway, since
    /// `HomeView` owns the movement.
    @State private var isDragging = false

    /// How the head moves along the bar: one pace between dots, and a wait on
    /// the dot it reaches.
    private static let progressStep: Double = 1.0
    private static let progressDwell: Double = 0.45

    /// Height held for the bars at the foot of the screen, filled or not.
    /// Reserving it is what keeps the garden the same size from the first stage
    /// to the last.
    ///
    /// Derived from the number of modalities rather than written out, because
    /// it went stale the moment a fourth was added: at `44 * 2` it held room for
    /// two bars, a fourth overflowed it, and the garden gave up the difference —
    /// the plant scaling down and sliding as the user connected, which is
    /// exactly what this constant exists to prevent.
    ///
    /// Was the tallest the stack could ever get; is now deliberately more than
    /// that. The old figure — two bars, the invitation and the Dashboard button
    /// — is kept as the derivation it came from, plus one row's pitch, because
    /// the number's job changed: it stopped being "the most the stack needs" and
    /// became "the space the stack is given". Growing it walks the boundary
    /// between the garden and the rows *up* the screen, which lifts the plant
    /// and lets the rows start higher in one move.
    ///
    /// **Now sized to the rows it shows (owner, 2026-11-27): three rows and a
    /// little room above them**, plus the strip at the foot (the arrow during
    /// onboarding, the tab bar's clearance after). More than three scroll inside
    /// it. What it gives back goes to the garden.
    private static var promptsReserve: CGFloat { rowsWindow + MainTabBar.overlayHeight }

    private static let rowSpacing: CGFloat = 8

    /// The rows' visible window: **one expanded tab and two closed ones**
    /// (owner, 2026-11-27) — the prompt card, which sits first, and two
    /// connected bars — with the gaps between them, under `rowsTopPadding`.
    private static let rowsWindow: CGFloat = promptCardHeight + barHeight * 2 + rowSpacing * 2 + rowsTopPadding

    /// A connected bar as drawn: 10 points of padding above and below its
    /// 26-point app icons. Measured on screen (2026-11-27); 44 was a guess, and
    /// two bars at 44 cut the lower one's bottom edge off by four points. Fixed
    /// fonts only, so it holds at every text size.
    private static let barHeight: CGFloat = 46

    /// The prompt card at rest: two lines beside a 48-point button, 14 points
    /// of padding above and below.
    private static let promptCardHeight: CGFloat = 76

    /// The room above the top row — where its soft top edge (`barsFade`) sits,
    /// so the three rows themselves are drawn whole.
    private static let rowsTopPadding: CGFloat = 16

    /// What the badge and the sparkles are, as a fraction of the garden square.
    ///
    /// **Measured, and the reference is written down because the whole point is
    /// that it can be re-derived.** The square is `min(width, height)` of the
    /// space this page gives the garden, and it is *height*-limited on every
    /// iPhone — logged at **257.67pt on an iPhone 17 Pro**, which works out at
    /// ~127pt on an SE (3rd gen) and ~339pt on a 17 Pro Max from the badge
    /// spacing on screenshots of all three.
    ///
    /// So these are the tuned point sizes over 257.67. A 17 Pro therefore
    /// renders exactly what it rendered before — 48pt badges, 13 and 9pt
    /// sparkles — and every other phone now gets the same badge *relative to the
    /// plant* instead of the same badge in points. The art was hand-tuned on a
    /// 3x device (`shootBadge` still talks in "24px of a 144px badge", which is
    /// 48pt at 3x), which is why that is the one held fixed.
    ///
    /// If the garden's height budget ever changes, these do not need touching —
    /// they are ratios. What would need re-measuring is the 257.67, and only if
    /// somebody wants to keep the 17 Pro pinned to 48pt exactly.
    private static let badgeRatio: CGFloat = 48.0 / 257.666667
    private static let sparkleLarge: CGFloat = 13.0 / 257.666667
    private static let sparkleSmall: CGFloat = 9.0 / 257.666667

    /// The gap between the header and the plant.
    ///
    /// Fixed, where it used to be half of whatever was left over. The garden sat
    /// between two flexible spacers that split the slack evenly, so it was
    /// centred in the space rather than placed in it — and the only way to raise
    /// the plant was to take space from the bottom, which moved the rows the
    /// wrong way. Pinning the top gap and letting the single spacer below absorb
    /// the remainder makes the plant's height something set here rather than
    /// something that falls out.
    /// 38, which is half way back from the 10 the lift first landed on. The
    /// plant had risen 57 points from where it used to sit and that was too far;
    /// this returns 28 of them. The rows are untouched by it — their top edge is
    /// set by `promptsReserve` and stays where the lift put it, so what closes
    /// is the gap between the plant and the stack rather than either boundary
    /// moving back.
    ///
    /// 62 since the rows were cut to three (2026-11-27): the garden they gave
    /// back is width-limited on a Pro-size phone, so the space came out as a gap
    /// under the soil while the sapling's apex met the subtitle. Moving it here
    /// lowers the plant into that gap without shrinking it.
    ///
    /// 84 since 2026-11-27: the plant and the rows both moved down half a row
    /// (`halfRow`) at the owner's request.
    private static let gardenTopGap: CGFloat = 62 + halfRow

    /// Half a row's height — how far the plant and the rows were moved down.
    private static let halfRow: CGFloat = 22

    /// The height the bars are allowed, whatever the count.
    ///
    /// Two bars and the gap between them, which is exactly what `promptsReserve`
    /// budgeted before a fourth modality existed — so the garden keeps the size
    /// and position it has always had, and a new source can never push it.
    ///
    /// Deriving the reserve from the modality count instead, as an earlier pass
    /// did, holds the plant still *relative to itself* but moves it from where
    /// it was: every stage loses the same 52 points, including the ones drawn
    /// long before any of this. The bars are what should give, not the plant.
    private static let barRow: CGFloat = barHeight + rowSpacing

    /// How far the stack is allowed to *draw* above the reserve.
    ///
    /// The reserve is a layout figure and has to stay where it is or the garden
    /// changes size — that is the whole point of the constant above. But it was
    /// also acting as the visible height, so the stack faded out 96 points off
    /// its own bottom and left a band of empty parchment between the last bar
    /// and the soil. With three sources connected the first bar had gone
    /// entirely, well before it was anywhere near the plant.
    ///
    /// One more row's pitch. Drawn, not reserved: the outer frame is still
    /// `promptsReserve`, so this cannot move the garden or shrink the plant.
    /// That is the trade this height was chosen under — the rows were given the
    /// empty parchment above them and nothing else, rather than the plant being
    /// shrunk to fit more of them.
    private static let promptsOverdraw: CGFloat = 0   // the window is exactly three rows now

    /// The fade at the top of the stack, in points rather than as a fraction of
    /// the window — a fraction would have grown with the overdraw and turned a
    /// soft edge into a long dissolve over half the visible rows.
    private static let barsFade: CGFloat = rowsTopPadding

    /// The strip at the foot of the page holding the arrow.
    ///
    /// Taken out of the reserve rather than added below it. The reserve is what
    /// the garden is measured against, so a strip added underneath would have
    /// come straight off the plant — and the Dashboard button that used to sit
    /// inside the reserve was 48 points plus its gap, so removing it pays for
    /// this twice over and still leaves the rows better off than before.
    private static let handleHeight: CGFloat = 28

    /// Bumped when the app comes back to the front, so a permission changed
    /// while it was away is re-read. See `promptCard`.
    @State private var permissionTick = 0

    /// How far the page must be dragged before letting go goes through to the
    /// dashboard rather than settling back.
    ///
    /// A fixed distance, not a fraction of the screen: this is a commit
    /// threshold for a gesture, and a thumb's idea of "I meant that" does not
    /// scale with the phone.
    private static let commitDistance: CGFloat = 110

    /// What the stack is drawn and scrolled inside, once the arrow's strip and
    /// the tab bar's clearance are taken out.
    private static var promptsDrawn: CGFloat {
        promptsReserve - MainTabBar.overlayHeight + promptsOverdraw
    }

    // MARK: - The tutorial

    /// **The page freezes while a coach mark is up**, and the badges are the
    /// only thing on it that moves by itself.
    ///
    /// Two reasons, and the second is the one that would actually break.
    ///
    /// A thing drifting up and down while being pointed at is a thing the eye
    /// follows instead of reads.
    ///
    /// And a moving badge **leaves its own window**. The bob is
    /// `badge.offset(y:)`, a render-time transform: it moves what is drawn and
    /// does not touch the layout frame. The tutorial measures its holes with
    /// `anchorPreference(value: .bounds)`, which reports *layout* bounds — so
    /// the hole is the badge's static `diameter × diameter` frame, fixed in
    /// place, while the badge slides in and out of it and is clipped by the dim
    /// at the top and bottom of its travel. Held still, the two agree.
    ///
    /// `TimelineView(.animation(paused:))` is already the mechanism: the same
    /// switch that stops the clock when the garden is not the visible tab.
    private var isBadgeFloating: Bool { isVisible && tutorialStep == nil && rose == .sapling }

    /// Names this badge as the one step two lights, if it is the branch already
    /// connected. Every other badge stays anonymous, so the dim keeps them.
    private func tutorialBadgeTarget(_ modality: Modality) -> Tutorial.Target? {
        modality == viewModel.treeState.connectedModalities.first ? .connectedBadge : nil
    }


    /// The card on screen, or nil for a page with no instruction over it.
    ///
    /// Held rather than computed, because the sequence is a *history* — which
    /// card somebody is on depends on what they have already dismissed, not on
    /// what the tree currently looks like.
    @State private var tutorialStep: Tutorial.Step?
    @State private var showingNotificationPrimer = false

    /// A step that has been earned but is waiting for its subject to finish
    /// arriving. See `openPendingTutorialIfReady`.
    @State private var pendingTutorialStep: Tutorial.Step?

    /// How long a badge's arrival spring takes to land, a little past its own
    /// `response: 0.55` so the scale has actually settled rather than nearly.
    private static let badgeSettle: Double = 0.62

    /// Show the opening card the first time somebody lands on the garden with
    /// nothing connected.
    ///
    /// **Three conditions, and each one removes a way to annoy somebody.**
    /// `isOnboarding` keeps it out of regular use entirely. `hasSeen` keeps it
    /// from starting again for a person who left the page and came back. And an
    /// empty `connectedModalities` keeps it away from anybody who already has a
    /// source — a returning account mid-onboarding does not need to be told how
    /// to make a first connection it has already made.
    private func startTutorialIfNeeded() {
        guard isOnboarding,
              // **Not until the server has confirmed there is an account.**
              // The first frame is chosen synchronously from the Keychain, on
              // purpose — that is what removed the two-second sign-in flash —
              // but a *coach mark* is not first-frame work, and inviting
              // somebody to make their first connection is the worst thing to
              // draw while the account is still unverified. A tester whose
              // account had been deleted got exactly that: the garden, the
              // "make your first connection" mark, then the sign-in page five
              // seconds later.
              //
              // `isSignedIn` is nil-until-restored, so this waits for the
              // round trip rather than guessing. The cost is that a legitimate
              // returning user sees the mark a moment later than before, which
              // is the right side of the trade for something that only ever
              // appears once.
              SupabaseAuth.shared.isSignedIn,
              !Tutorial.Progress.hasSeen(.firstConnection),
              viewModel.treeState.connectedModalities.isEmpty,
              tutorialStep == nil
        else { return }
        withAnimation(.easeInOut(duration: 0.25)) { tutorialStep = .firstConnection }
    }

    /// The card that follows a connection, chosen by how many there are.
    ///
    /// One is the first distillation having landed and the tree having grown,
    /// which is where "tap the icon or the button to update" belongs. Two is
    /// where the sequence ends, on the reason to keep going.
    private func offerTutorialAfterConnecting(count: Int) {
        guard isOnboarding, tutorialStep == nil else { return }
        let next: Tutorial.Step? = {
            switch count {
            case 1: return .updateConnection
            case 2...: return .moreConnections
            default: return nil
            }
        }()
        guard let next, !Tutorial.Progress.hasSeen(next) else { return }
        pendingTutorialStep = next
        openPendingTutorialIfReady()
    }

    /// Open the step that is waiting, once the thing it points at is finished
    /// arriving.
    ///
    /// **Deferred rather than refused**, which is the whole reason this is a
    /// pending value and not a `guard` inside the function above. A guard would
    /// drop the step permanently — the connection count only changes once — and
    /// a coach mark that silently stops appearing is the failure this project
    /// has paid for in other shapes.
    ///
    /// What it waits for is `.connectedBadge` being at full size. The badge
    /// springs in under `.scaleEffect`, which is a render-time transform applied
    /// *after* `.tutorialTarget`, so the hole is cut at full size while the
    /// badge is still at 72% — the same class of mistake as the bob, and the one
    /// case the `.position` fix cannot reach. Both flips happen inside
    /// `withAnimation(.spring(…))` on the same event that offers this step, so
    /// the windows overlap exactly.
    private func openPendingTutorialIfReady() {
        guard isOnboarding, tutorialStep == nil, let pending = pendingTutorialStep else { return }
        guard pending.targets.contains(.connectedBadge) == false || hasConnectedBadgeArrived
        else { return }
        pendingTutorialStep = nil
        withAnimation(.easeInOut(duration: 0.25)) { tutorialStep = pending }
    }

    /// Whether the badge the step will light has finished springing in.
    ///
    /// The cotyledon badge carries `Modality.offered[0]`; every shoot carries
    /// `offered[shoot.id + 1]`, which is why the index shifts by one here. It
    /// answers false for a modality with no badge drawn yet, which is right —
    /// there would be nothing to light.
    private var hasConnectedBadgeArrived: Bool {
        guard let first = viewModel.treeState.connectedModalities.first,
              let index = Modality.offered.firstIndex(of: first)
        else { return false }
        return index == 0 ? hasBadgeArrived : hasShootBadgeArrived[index - 1] == true
    }

    /// The third card names a result rather than a control — "more connections
    /// help us learn more about you" — so it ends when another one lands.
    private func tutorialSawModalityConnected(count: Int) {
        if tutorialStep == .moreConnections, count >= 3 { finishTutorial(.moreConnections) }
    }

    /// Finish the card in front of somebody, because they did the thing.
    ///
    /// **Never called by a tap on the dim.** The overlay makes everything but
    /// the lit control inert, so the only way past a card is to use the control
    /// it points at — `connect` for the two that name the picker, a modality
    /// arriving for the one that names the result.
    private func finishTutorial(_ step: Tutorial.Step) {
        guard tutorialStep == step else { return }
        Tutorial.Progress.complete(step)
        withAnimation(.easeInOut(duration: 0.22)) { tutorialStep = nil }
    }

    /// The source picker was opened from the lit card or the lit icon.
    ///
    /// Both of the garden's first two steps end here: "click here to make your
    /// first connection" and "tap the icon or the button to update" name the
    /// same act, and `connect(_:)` is where both routes meet.
    private func tutorialSawConnectTapped() {
        guard let step = tutorialStep, step == .firstConnection || step == .updateConnection
        else { return }
        finishTutorial(step)
    }

    /// Whether the page can be pulled up at all: only during onboarding, and
    /// only once something has been connected — the dashboard is the way into
    /// what a distillation produced, so there has to be one.
    private var canReveal: Bool {
        isOnboarding && !viewModel.treeState.connectedModalities.isEmpty
    }

    /// The banner and the watering can share a lifetime: both are the cover for
    /// the wait, so they arrive and leave together.
    private var showsStoryProgress: Bool {
        rose == .bud && network.isOnline && viewModel.storyPhase != nil
    }

    private var isCovering: Bool { isWatering && !showsStoryProgress }

    var body: some View {
        // No full-screen background of its own. What is underneath this page is
        // the dashboard — `HomeView` mounts it below in the same stack — so
        // anything filling the screen here would cover the very thing the drag
        // is uncovering. The page's own `PageShape` is the only fill.
        ZStack(alignment: .bottom) {
                VStack(spacing: 0) {
                header
                Spacer(minLength: 0).frame(height: Self.gardenTopGap)
                garden
                // Half a row more during onboarding, matching the half row the
                // arrow's strip gives up below: the rows sit lower, and the
                // garden is measured against the same height in both halves of
                // the app, so the plant does not change size when onboarding
                // ends.
                Spacer(minLength: isOnboarding ? 8 + Self.halfRow : 8)
                prompts
                    // Room for the tallest the stack ever gets, held whether or
                    // not it is filled.
                    //
                    // The garden takes what is left, so without this the space
                    // below it shrinks with every bar added, the square shrinks
                    // to fit, and the plant slides and scales as the user
                    // connects. It should stand still and only grow.
                    // A fixed height, not a minimum. With `minHeight` the stack
                    // could still outgrow the reserve — and did, by 4 points at
                    // one stage, which moved the plant. Capping the bars means
                    // the content can never exceed this, so the garden's size is
                    // now the same by construction rather than by arithmetic
                    // that has to be redone every time a modality is added.
                    .frame(
                        height: Self.promptsReserve - MainTabBar.overlayHeight,
                        alignment: .bottom
                    )
                    .padding(.horizontal, 16)
                    .padding(.bottom, 12)
                    // One strip, two occupants, and never both: during
                    // onboarding the arrow advertising the pull-up, afterwards
                    // the clearance the tab bar needs. They are the same height
                    // by construction rather than by coincidence, so the totals
                    // hold either way and the plant does not move between the
                    // two halves of the app.
                    if isOnboarding {
                        // Half a row shorter than the tab bar's strip, so the
                        // rows sit half a row lower during onboarding; the arrow
                        // is bottom-aligned in it and does not move. After
                        // onboarding the tab bar fills its strip, and the rows
                        // cannot go lower than its top.
                        revealHandle
                            .frame(height: MainTabBar.overlayHeight - Self.halfRow, alignment: .bottom)
                    } else {
                        Color.clear.frame(height: MainTabBar.overlayHeight)
                    }
                }
                // Plain parchment now. The rounded edge and shadow were there
                // to make this read as a sheet lying over the dashboard, and
                // with the pull-up gone there is nothing underneath for it to
                // be a sheet over.
                .background(GardenPalette.parchment.ignoresSafeArea(edges: .bottom))
                // Simultaneous rather than exclusive: the stack above is a
                // scroll view and would otherwise swallow every upward drag
                // before this saw it. `canReveal` is false outside onboarding,
                // so in regular use this does nothing at all.
                .simultaneousGesture(revealDrag)
            }
        .overlay(alignment: .top) {
            // Amazon imports silently, including when a queued upload finishes.
            if let source = viewModel.activeOrderSource, source.includesPetProfiles {
                petOrderImportCard(for: source)
                    .padding(.horizontal, 24)
                    .padding(.top, Self.headerBudget + 8)
            }
        }
        // **The coach marks, over everything this page draws.** Hosted here
        // rather than inside `prompts` so the dim covers the plant and the
        // header too — the point of the step is that one thing is lit and the
        // rest of the screen is not.
        .tutorial(showingNotificationPrimer ? nil : tutorialStep)
        .overlay {
            // Offer the same permission before the first app switch, never
            // over a provider, a connection permission or the review deck.
            if isVisible, !viewModel.isHydrating, !viewModel.isDisconnectingAll,
               !viewModel.treeState.isSeedling || (isOnboarding && !Tutorial.Progress.hasSeen(.firstConnection)),
               viewModel.personality?.completed != true, !viewModel.isDistilling,
               pickedModality == nil, chosenSource == nil, !isAskingFitnessPurpose,
               viewModel.activityExportSource == nil, viewModel.orderImportSheet == nil {
                NotificationPrimer(forGrow: true, onVisibilityChange: { showingNotificationPrimer = $0 }) { _ in
                    guard !viewModel.isDisconnectingAll else { return false }
                    #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
                    if let report = viewModel.personality, PersonalityAnalysis.bloomedImportID == report.importID {
                        return false
                    }
                    #endif
                    return true
                }
            }
        }
        .onAppear { startTutorialIfNeeded() }
        // **The retry the guard above makes necessary.** `onAppear` fires
        // before `restoreSession` has answered on a cold launch, so gating the
        // mark on a verified session without this would mean a legitimate user
        // never saw it at all — trading a five-second wrong screen for a
        // permanently missing one. `userID` is `@Published`, so this fires the
        // moment the server confirms the account.
        .onReceive(SupabaseAuth.shared.$userID) { id in
            guard id != nil else { return }
            startTutorialIfNeeded()
        }
        // The second and third cards are summoned by what the person did, not
        // by a timer: a card that says "tap the icon to update your connection"
        // before there is an icon is pointing at nothing.
        .onChange(of: viewModel.treeState.plant.connectedModalities.count) { count in
            tutorialSawModalityConnected(count: count)
            offerTutorialAfterConnecting(count: count)
        }
        .preferredColorScheme(.light)
        // Coming back from Settings or Health with a permission just granted.
        // The status is read synchronously while building the card and nothing
        // publishes a change, so without this the warning outlives the problem.
        .onChange(of: scenePhase) { phase in
            #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
            if phase == .background { reviewSession.endPresentation() }
            #endif
            guard phase == .active else { return }
            permissionTick += 1
        }
        // Fires once on appear, then again whenever a distillation changes the
        // shape of the tree.
        .task(id: viewModel.treeState.plant) {
            await growTree()
        }
        .task(id: rosePresentation) {
            await updateRose(rosePresentation)
        }
        #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
        .onChange(of: viewModel.questionRevision) { _ in
            // A new source can supersede a deck under the same report ID.
            reviewSession.endPresentation()
            nextReview = nil
        }
        .task(id: reviewDestination) {
            guard let destination = reviewDestination else { return }
            // Only the first deck has a bloom. A later round can go directly
            // to the same review once the last card has left the screen.
            if destination.firstBloom && !reduceMotion {
                do { try await Task.sleep(for: .seconds(RoseGarden.opening)) } catch { return }
            }
            guard !Task.isCancelled, reviewDestination == destination else { return }
            nextReview = nil
            if !destination.firstBloom { onReviewFinished() }
        }
        .onChange(of: isVisible) { visible in
            if !visible { nextReview = nil }
        }
        #endif
#if DEBUG
        // `-distill 1` / `-connect <source>` on the launch line; see `DebugLaunch`.
        .onAppear {
            let delay = UInt64(DebugLaunch.distillDelay * 1_000_000_000)
            if DebugLaunch.playsDistillation, DebugLaunch.firesOnce("distill") {
                Task {
                    try? await Task.sleep(nanoseconds: delay)
                    viewModel.advancePreviewStage()
                }
            }
            // `-tutorial badge`; see `DebugLaunch.tutorialTarget`. After the
            // plant has settled, so the badge is at full size and the hole is
            // being measured against a badge rather than against a spring.
            if DebugLaunch.tutorialTarget == "badge", DebugLaunch.firesOnce("tutorial") {
                Task {
                    try? await Task.sleep(nanoseconds: delay + UInt64(Self.badgeSettle * 1_000_000_000))
                    withAnimation(.easeInOut(duration: 0.25)) {
                        tutorialStep = .updateConnection
                    }
                }
            }
            // `-connect games` / `-connect pets` / `-connect pets,games`: the
            // pretend connections `connect(_:)` makes for branches with no
            // integration, in order, each after the last has finished.
            if let list = DebugLaunch.connectSource,
               case let names = list.split(separator: ",").map(String.init),
               names.allSatisfy({ name in [Modality.games, .pets].contains { $0.label.lowercased() == name } }),
               DebugLaunch.firesOnce("connect") {
                Task {
                    try? await Task.sleep(nanoseconds: delay)
                    for name in names {
                        guard let modality = [Modality.games, .pets].first(where: { $0.label.lowercased() == name })
                        else { continue }
                        connect(modality)
                        // The watering, the climb if any, and a beat to settle.
                        try? await Task.sleep(nanoseconds: 5_500_000_000)
                    }
                }
            } else if let source = DebugLaunch.connectSource, DebugLaunch.firesOnce("connect") {
                Task {
                    try? await Task.sleep(nanoseconds: delay)
                    // So `-connect` exercises the same attribution a tap does,
                    // rather than falling back to `nextModality` and testing a
                    // path no user takes.
                    #if targetEnvironment(simulator)
                    if let provider = PersonalityProvider(rawValue: source), DebugLaunch.personalityFixture != nil {
                        let sample = #"["e01","s01",null,null,"said","I enjoy building paper models."]"#
                        try? await savePersonality(ChatGPTImport.parse(sample), provider: provider, owner: AccountScope.current)
                        return
                    }
                    #endif
                    requestedModality = Modality.owning(source: source)
                    viewModel.distill(source: source)
                }
            }
            // `-probe podcasts` lives at the root now — see `WrittenApp`. It was
            // here, and here it only fires if the garden is the screen you land
            // on, which is not true for anyone past onboarding.
            if let modality = DebugLaunch.pickTarget, DebugLaunch.firesOnce("pick") {
                Task {
                    try? await Task.sleep(nanoseconds: delay)
                    connect(modality)
                }
            }
        }
#endif
        // The can goes on the moment the user connects, not when the records
        // come back, so it covers the whole wait — OAuth sheet included.
        // **Watched as a set, because a boolean cannot say "a different one
        // started".** `isDistilling` stays true from the first source's start
        // to the last one's finish, so connecting Outlook while a calendar was
        // still running changed nothing to observe and the can never appeared —
        // reported as no animation when distilling several apps consecutively.
        //
        // `started` is what makes the difference readable: a set also changes
        // when a source *finishes* while others carry on, and restarting the
        // walk then would reset a bar that is mid-run for somebody else.
        .onChange(of: viewModel.runningSources) { running in
            let started = running.subtracting(watchedSources)
            watchedSources = running
            if !running.isEmpty {
                guard !started.isEmpty else { return }
                // What was asked for, falling back to the sequence for the
                // paths that start a distillation without going through a
                // picker — `-connect health` and the preview stepper.
                // **Then games, then pets** (owner, 2026-11-27): the sequence
                // ends with the offered branches, so past stage 4 the banner
                // named nothing and the header went blank through the watering.
                // **The source being distilled says its branch** — X is
                // Interests whichever route opened its picker. The tapped branch
                // and the sequence are only fallbacks: a picker opened without
                // recording one (the `-pick` route) named the next branch in the
                // sequence, and X watered as "Games".
                distillingModality = started.compactMap { Modality.owning(source: $0) }.first
                    ?? requestedModality ?? viewModel.treeState.nextModality
                    ?? upcomingModalities.first
                // Survives the run, unlike the two above. Set here rather than
                // at the tap so every route in — picker, badge, `-connect` —
                // records it in one place.
                lastAttempted = distillingModality
                isWatering = true
                distillProgress = 0
                progressWalk?.cancel()
                // Nothing reports real progress — the distillers are one opaque
                // await each — so the head walks dot to dot at one pace and
                // then holds, rather than easing asymptotically toward the end.
                // Creeping implies knowledge of how far along the work is;
                // stopping on a dot says only "still going", which is true. The
                // last stretch is kept for the work actually finishing.
                progressWalk = Task {
                    for stop in 1...(StepProgressBar.stops - 2) {
                        try? await Task.sleep(nanoseconds: UInt64(Self.progressDwell * 1_000_000_000))
                        if Task.isCancelled { return }
                        withAnimation(.linear(duration: Self.progressStep)) {
                            distillProgress = Double(stop) / Double(StepProgressBar.stops - 1)
                        }
                        try? await Task.sleep(nanoseconds: UInt64(Self.progressStep * 1_000_000_000))
                        if Task.isCancelled { return }
                    }
                }
            } else {
                progressWalk?.cancel()
                // The same pace to the end, so the last stretch doesn't read as
                // a different bar.
                withAnimation(.linear(duration: Self.progressStep * 0.8)) { distillProgress = 1 }
                Task {
                    try? await Task.sleep(nanoseconds: UInt64(WateringCanOverlay.exitDuration * 1_000_000_000))
                    isWatering = false
                    // Held until the cross-fade has finished, or the banner
                    // loses its title on the way out.
                    try? await Task.sleep(nanoseconds: 400_000_000)
                    distillingModality = nil
                    distillProgress = 0
                    // Cleared with the rest, or the *next* run inherits this
                    // one's branch and animates the wrong ring.
                    requestedModality = nil
                }
            }
        }
        // **`onDismiss`, not the row's own action.** The chosen source is
        // started once this sheet has actually gone, rather than while it is
        // going: a system permission request raised during a modal's dismissal
        // has nothing stable to present over, and for Apple Health that is a
        // plausible cause of the sheet never appearing at all — see
        // `SourcePickerSheet.onChoose`.
        //
        // This is the transition's own completion callback, so it needs no
        // guessed delay, and it is right for every source rather than only for
        // Health: YouTube's `ASWebAuthenticationSession` and the MusicKit and
        // EventKit alerts are all presentations racing the same dismissal.
        //
        // A sheet swiped away without a choice leaves `chosenSource` nil and
        // starts nothing, which is what should happen anyway.
        // **Distilling starts on dismissal, never inside the button.**
        // HealthKit's sheet is a remote view hosted by another process and it
        // gives up rather than reporting a refusal if anything else owns the
        // screen — so our sheet has to be gone first, and `onDismiss` is the
        // only thing that knows when that is. A guessed delay is what this
        // pattern exists instead of.
        //
        // Declining reaches here too, and that is deliberate: Health still
        // connects and still distils, and only the encrypted copy is withheld.
        .sheet(isPresented: $isAskingFitnessPurpose, onDismiss: {
            viewModel.distill(source: "health")
        }) {
            FitnessPurposePrimer(
                onAgree: {
                    Task {
                        // Recorded before the sheet goes, so the distillation
                        // that follows finds the grant already in place. A
                        // failure here leaves it ungranted rather than
                        // half-granted: the vault simply gets nothing.
                        _ = await FitnessPurposeGrantService.shared.record()
                        isAskingFitnessPurpose = false
                    }
                },
                onDecline: { isAskingFitnessPurpose = false }
            )
        }
        .sheet(item: $pickedModality, onDismiss: startChosenSource) { modality in
            if modality == .personality {
                PersonalityPickerSheet(viewModel: viewModel) { provider, reply in
                    guard let owner = personalitySheetOwner else { throw ChatGPTDistiller.Failure.accountChanged }
                    try await savePersonality(reply, provider: provider, owner: owner)
                }
            } else {
                #if WRITTEN_CAMPUS_STUDENT
                if let owner = campusPickerOwner {
                    CampusConnectionPicker(modality: modality, viewModel: viewModel, owner: owner) { source in
                        chosenSource = source
                        pickedModality = nil
                    }
                }
                #else
                // Built once so the detent and the content agree on how many rows
                // there are — asking the sheet for 280pt regardless left a
                // single-app modality in a half-empty card.
                let sheet = SourcePickerSheet(
                    modality: modality,
                    viewModel: viewModel,
                    onChoose: { source in
                        chosenSource = source
                        pickedModality = nil
                    }
                )
                sheet.presentationDetents([.height(sheet.detentHeight)])
                #endif
            }
        }
    }

    // MARK: - Sections

    private var header: some View {
        ZStack(alignment: .topLeading) {
            if showsStoryProgress, let phase = viewModel.storyPhase {
                GardenProgressHeader(phase: phase, isVisible: isVisible, pulse: animatesFlowerbud && !reduceMotion)
            } else if isCovering, let modality = distillingModality {
                GardenProgressHeader(modality: modality, isVisible: isVisible, progress: distillProgress)
            } else {
                titleBlock
            }
        }
        // All three headers reserve the same space so a status change never moves the plant.
        .frame(maxWidth: .infinity, alignment: .leading)
        .frame(height: Self.headerBudget, alignment: .topLeading)
        #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
        .overlay(alignment: .topTrailing) {
            if let analysis = viewModel.personality, !viewModel.isDisconnectingAll,
               let owner = SupabaseAuth.shared.userID ?? SupabaseAuth.storedUserID, owner == AccountScope.current {
                let notebook = GardenDraw(owner: owner, importID: analysis.importID, entry: .notebook)
                DrawnToonSticker(draw: notebook, animate: rosePresentation.active && !reduceMotion
                                 && pickedModality == nil && tutorialStep == nil && !isCovering
                                 && !reviewSession.isActive(owner: owner, importID: analysis.importID),
                                 open: onOpenToon)
                    .id(notebook)
                    .padding(.trailing, 12)
            }
        }
        #endif
        .animation(reduceMotion ? nil : .easeInOut(duration: 0.35), value: isCovering)
        .animation(reduceMotion ? nil : .easeInOut(duration: 0.35), value: showsStoryProgress)
        .padding(.horizontal, 24)
        .padding(.top, 8)
    }

    @ViewBuilder
    private func petOrderImportCard(for source: OrderHistorySource) -> some View {
        if let progress = viewModel.orderImportProgress {
            VStack(alignment: .leading, spacing: 6) {
                switch progress.phase {
                case .reading:
                    orderImportHeading("Importing \(source.name)", pending: true)
                case .preparing:
                    orderImportHeading("Preparing your \(source.name) CSV", pending: true)
                case .interrupted(let message):
                    orderImportHeading("\(source.name) import paused", pending: false)
                    Text(message).font(.footnote)
                }
                orderImportCount(source, count: progress.count, petCount: progress.petCount)
                    .font(.subheadline)
                    .monospacedDigit()
                ForEach(progress.recentPurchases.reversed()) { purchase in
                    Text(verbatim: purchase.title)
                        .font(.footnote)
                        .lineLimit(1)
                }
            }
            .modifier(OrderImportCardStyle())
        } else if let archive = viewModel.currentOrderArchive,
                  !dismissedOrderArchives.contains(archive.manifest) {
            VStack(alignment: .leading, spacing: 6) {
                HStack {
                    if archive.saved {
                        Label("\(source.name) CSV saved to Supabase", systemImage: "checkmark.circle.fill")
                            .font(.subheadline.weight(.semibold))
                        Spacer(minLength: 8)
                        Button {
                            dismissedOrderArchives.insert(archive.manifest)
                        } label: {
                            Image(systemName: "xmark")
                                .font(.footnote.weight(.semibold))
                                .padding(.vertical, 6)
                        }
                        .accessibilityLabel("Dismiss \(source.name) upload confirmation")
                    } else {
                        orderImportHeading("\(source.name) CSV upload pending", pending: false)
                    }
                }
                orderImportCount(source, count: archive.count, petCount: archive.petCount ?? 0)
                    .font(.subheadline)
                if let count = archive.portraitCount, count > 0 {
                    Text(archive.saved ? "\(count) saved pet portraits" : "\(count) pet portraits queued")
                        .font(.footnote)
                }
                if let failures = archive.portraitFailures, failures > 0 {
                    Text("Written couldn’t download \(failures) pet portraits.")
                        .font(.footnote)
                }
                if archive.coverage == .visibleRange {
                    Text("\(source.name) only showed orders from the current range.")
                        .font(.footnote)
                } else if archive.coverage == .interrupted {
                    Text("The scan stopped early. The CSV contains the records already captured.")
                        .font(.footnote)
                } else if archive.coverage == .profilesUnverified {
                    Text("\(source.name) order history was captured. Pet profile coverage is unverified.")
                        .font(.footnote)
                }
            }
            .modifier(OrderImportCardStyle())
        }
    }

    private func orderImportCount(_ source: OrderHistorySource, count: Int, petCount: Int) -> Text {
        if source.includesPetProfiles {
            return Text("\(petCount) pet profiles and \(count - petCount) purchase items")
        }
        return Text("\(count) items")
    }

    private func orderImportHeading(_ title: String, pending: Bool) -> some View {
        HStack {
            Text(title)
                .font(.subheadline.weight(.semibold))
            if pending {
                Spacer()
                ProgressView().controlSize(.small)
            }
        }
    }

    private struct OrderImportCardStyle: ViewModifier {
        func body(content: Content) -> some View {
            content
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(14)
                .foregroundStyle(GardenPalette.ink)
                .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 16))
                .overlay {
                    RoundedRectangle(cornerRadius: 16)
                        .strokeBorder(GardenPalette.ink.opacity(0.14))
                        .allowsHitTesting(false)
                }
        }
    }

    private var titleBlock: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(rose == .bud ? "Your flowerbud" : rose == .bloom ? "Blooming" : "Grow your profile")
                .font(BrandFont.title(46))
                .foregroundStyle(GardenPalette.ink)
                .lineSpacing(-2)
                // **Two lines, shrinking to fit rather than taking a third.**
                //
                // `BrandFont` is `.custom(…, relativeTo:)` and follows Dynamic
                // Type; the app's other 165 type declarations are
                // `.system(size:)` and do not. So a larger text setting enlarges
                // this heading alone — measured at 1.3× on a tester's phone,
                // 41.7pt of cap height against the ~32 a 46pt Quicksand should
                // give, while `.system(size: 15)` on the same screen measured
                // exactly its designed 10.5.
                //
                // At that size "Grow your" needs more than the ~274pt left after
                // the trailing padding on a 390pt phone, so it wrapped to three
                // lines — and the plant, which is built from what remains under
                // this header, lost about 55pt. Neither the font scaling nor the
                // narrow screen would have done it alone, which is why it
                // arrived as a device report.
                //
                // **Not a `.dynamicTypeSize` clamp**, which is the shorter fix
                // and refuses somebody's accessibility setting outright. The
                // heading still grows; it just stops spending the drawing's
                // room to do it.
                .lineLimit(2)
                // Down to a third if it has to. The floor is low on purpose:
                // it is the last thing standing between a large text setting
                // and a header that overflows its budget, and a heading a
                // little small is a far better outcome than one that clips.
                .minimumScaleFactor(0.35)
                .padding(.trailing, rose == .sapling ? 96 : 0)

            Group {
                if rose == .bud {
                    FlowerbudMessage(animate: animatesFlowerbud)
                } else if rose == .bloom {
                    Text("Click reveal to discover yourself.")
                } else {
                    Text("Every connection nourishes it into something unique about you")
                }
            }
            .font(.system(size: 16))
            .foregroundStyle(GardenPalette.muted)
            .lineSpacing(3)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: rose == .bud ? 328 : 268, alignment: .leading)
        }
        .padding(.trailing, rose == .bloom ? 124 : 0)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    /// What the title and subtitle get, whatever the text size.
    ///
    /// Measured off the design rather than chosen: the title is two lines of
    /// 46pt Quicksand at a −2 line spacing, so about 111pt; the 10pt gap; and
    /// the subtitle, `.system(size: 16)` and therefore fixed, wrapping to at
    /// most three lines inside its 268pt column, so about 57. 180 covers it with
    /// a little slack and no more — slack here is room the plant does not get.
    private static let headerBudget: CGFloat = 180

    private var animatesFlowerbud: Bool {
        let presentation = rosePresentation
        return rose == .bud && presentation.analysis != nil && !presentation.readyToOpen
            && presentation.active && !reduceMotion && !isCovering && tutorialStep == nil
            && pickedModality == nil && !isAskingFitnessPurpose
    }

    /// Keep all three dots in the line so the words never move as the dots light up.
    private struct FlowerbudMessage: View {
        let animate: Bool
        #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
        private static let message = "Your flower will open after your first round of questions"
        #else
        private static let message = "Your flower will open when Written finishes reading what you have shared"
        #endif

        var body: some View {
            TimelineView(.animation(minimumInterval: 1.0 / 20, paused: !animate)) { tick in
                let phase = tick.date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy: 1.6)
                Text(sentence(at: phase))
                    .accessibilityLabel(Text(verbatim: Self.message + "…"))
            }
        }

        private func sentence(at phase: Double) -> AttributedString {
            var line = AttributedString(Self.message)
            let fade = min(1, max(0, (1.55 - phase) / 0.3))
            for index in 0..<3 {
                let reveal = min(1, max(0, (phase - Double(index) * 0.35) / 0.2))
                var dot = AttributedString(".")
                dot.font = .system(size: 16, weight: .bold)
                dot.kern = 0.6
                dot.foregroundColor = GardenPalette.muted.opacity(animate ? 0.12 + 0.88 * reveal * fade : 1)
                line.append(dot)
            }
            return line
        }
    }

    private struct RosePresentation: Equatable {
        let analysis: PersonalityAnalysis?
        let active: Bool
        let readyToOpen: Bool
    }

    private var rosePresentation: RosePresentation {
        let report = viewModel.personality
        #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
        let ready = report?.hasOpenedFlower(owner: AccountScope.current, review: reviewSession) == true
        #else
        let ready = report?.completed == true
        #endif
        #if WRITTEN_CAMPUS_STUDENT
        // A reply can be the first connection, before the illustrated sapling.
        let eligible = viewModel.treeState.canOpen(.personality)
        #else
        let eligible = viewModel.treeState.canOpen(.personality) && displayedSkeleton.illustrated == .sapling
        #endif
        let analysis = ready || eligible ? report : nil
        return RosePresentation(analysis: analysis,
            active: scenePhase == .active && isVisible && personalitySheetOwner == nil
                && !viewModel.isDisconnectingAll, readyToOpen: ready)
    }

    @MainActor
    private func savePersonality(_ reply: ChatGPTImport.Document, provider: PersonalityProvider,
                                 owner: String) async throws {
        try await viewModel.connectPersonality(reply, provider: provider, owner: owner)
        justImported = viewModel.personality?.importID
        #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
        nextReview = nil
        #endif
        #if DEBUG && WRITTEN_PHONE_TIMING
        if let id = justImported { PhoneCardClock.connected(id) }
        #endif
    }

    @MainActor
    private func updateRose(_ presentation: RosePresentation) async {
        guard presentation.active else { return }
        guard let analysis = presentation.analysis else {
            rose = .sapling
            return
        }
        let fresh = justImported == analysis.importID
        if fresh {
            // Let the original plant finish growing onto the illustrated stem.
            if saplingBlendFrom < 1, saplingBlendTo == 1 {
                let remaining = Self.saplingBlendDuration + 0.1 - Date().timeIntervalSince(saplingBlendStart)
                if remaining > 0 {
                    do { try await Task.sleep(nanoseconds: UInt64(remaining * 1e9)) } catch { return }
                }
            }
            guard !Task.isCancelled else { return }
            if rose == .bloom { snapRose(to: .bud) } else { rose = .bud }
            if !reduceMotion {
                do { try await Task.sleep(nanoseconds: UInt64(RoseGarden.approach * 1e9)) } catch { return }
            }
            justImported = nil
        } else if rose == .sapling || !presentation.readyToOpen {
            snapRose(to: presentation.readyToOpen ? .bloom : .bud)
        }
        guard !Task.isCancelled else { return }
        if presentation.readyToOpen {
            rose = .bloom
        } else {
            #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
            // Signed-in polling begins in AppShell after the server has
            // accepted the latest batch and invalidated any older result.
            guard AccountScope.current == "local" else { return }
            #endif
            await viewModel.waitForPersonality(analysis.importID)
        }
    }

    private func snapRose(to stage: RoseGarden.Stage) {
        var transaction = Transaction()
        transaction.disablesAnimations = true
        withTransaction(transaction) { rose = stage }
    }

    private var garden: some View {
        ZStack {
            RoseGarden(skeleton: displayedSkeleton, growth: growth, stage: rose, topGap: Self.gardenTopGap)
                .opacity(treeOpacity)

            GeometryReader { geometry in
                // The same `side` every other part of the illustration is built
                // from — `TreeGeometry.scale` takes exactly this of the frame it
                // is handed, and the badges' own positions come through
                // `TreeGeometry.illustration`. Anything sized in raw points
                // inside this reader is the odd one out, which is how the badges
                // came to overlap on a small phone.
                let side = min(geometry.size.width, geometry.size.height)

                // Clear of the badge, which now sits at ~0.83 × 0.36 beside the
                // right-hand leaf.
                SparkleView(size: Self.sparkleLarge * side, delay: 0.0)
                    .position(x: geometry.size.width * 0.87, y: geometry.size.height * 0.14)
                SparkleView(size: Self.sparkleSmall * side, delay: 1.2)
                    .position(x: geometry.size.width * 0.12, y: geometry.size.height * 0.44)

                // Pinned to the right-hand leaf rather than to the screen, so
                // it keeps its place against the plant as the stem lifts them.
                // One badge per part of the plant, each keeping its own icon:
                // music belongs to the pair of leaves it grew, so it stays a
                // music note once connected rather than turning into whatever
                // is offered next.
                // **One clock for every badge, and the bob goes into `.position`
                // rather than into an `.offset`.**
                //
                // `.offset` is a render-time transform: it moves the pixels and
                // leaves the layout frame where it was. The coach mark cuts its
                // hole from `anchorPreference`, which reports that layout frame
                // — so a bobbing badge drifted out of its own spotlight by up to
                // 9.4 points against 3 points of clearance. Adding the lift to
                // `.position` makes it layout, anchors resolve *after*
                // `.position`, and the hole now tracks the badge frame by frame.
                //
                // One `TimelineView` around both groups rather than one inside
                // each badge, which is also what the no-phase-offset rule
                // actually asks for: four clocks were four things that could
                // drift.
                TimelineView(.animation(paused: !isBadgeFloating)) { context in
                // **An explicit `ZStack`, and it is not decoration.** These two
                // groups were siblings in the garden's own `ZStack`, so both
                // filled it and every badge placed itself with `.position`.
                // Inside a `TimelineView` they become a tuple in a container
                // that is not a stack, and they laid out *vertically* — the
                // cotyledon badge held its place while the shoot badges were
                // pushed 170 and 290 points down the screen and one was lost
                // off the bottom. Measured against a screenshot from before the
                // change, which is the only reason it was noticed: nothing
                // errored and the plant still looked like a plant.
                ZStack {
                let lift = ModalityBadge.bobOffset(at: context.date,
                                                   diameter: Self.badgeRatio * side)
                let badgeLift = badgeLift(at: context.date)

                if displayedSkeleton.illustrated != nil {
                    // Whatever comes first in the sequence, not music by name —
                    // `Modality.offered[0]`, so reordering `allCases` moves this
                    // badge with it and nothing here has to be edited. The
                    // cotyledons are the plant's first growth, so they carry the
                    // first modality, which is plans.
                    ModalityBadge(modality: Self.firstModality,
                                  progress: badgeProgress(Self.firstModality),
                                  diameter: Self.badgeRatio * side)
                        // **Before `.position`, and that is not a style choice.**
                        // `position` returns a view that fills its parent and
                        // merely draws the child at a point — so a tap attached
                        // after it covers the whole garden, not the badge. Four
                        // of those overlap completely and the last in the ZStack
                        // takes every tap, which is why every icon opened Events.
                        .modifier(BadgeTap(modality: Self.firstModality,
                                           isEnabled: !viewModel.isDistilling) {
                            connect(Self.firstModality)
                        })
                        // **Before `.position`, for the same reason `BadgeTap`
                        // is.** `anchorPreference` reports this view's bounds,
                        // and after `position` those bounds are the whole
                        // garden — the tutorial would light the entire plant
                        // instead of one badge.
                        .tutorialTarget(tutorialBadgeTarget(Self.firstModality))
                        .position(saplingBadge(Self.firstModality,
                                               from: cotyledonBadge(in: CGRect(origin: .zero, size: geometry.size), extended: badgeLift),
                                               in: CGRect(origin: .zero, size: geometry.size), at: context.date)
                            .lifted(by: lift))
                        // Arrives once the plant has finished opening, not with
                        // it: the seedling is the thing to look at first, and
                        // the badge is an invitation to what comes next.
                        .scaleEffect(hasBadgeArrived ? 1 : 0.72)
                        .opacity(hasBadgeArrived ? 1 : 0)
                        // An opacity of 0 still takes taps in SwiftUI, unlike in
                        // UIKit — so without this the badge is pressable during
                        // the half second before it is visible.
                        .allowsHitTesting(hasBadgeArrived)
                }

                // One per shoot, in the order the modalities unlock — each
                // beside the growth it belongs to, and only once that shoot has
                // finished unfolding.
                // **`leafLift`, not `stage.extended`** — and that is the whole
                // of the bough-to-canopy jump.
                //
                // `shoots(by:)` does not just filter: past 3 it *blends* every
                // shoot toward its canopy shape, so the same shoot id has
                // different reach and turn at 3 and at 4. Read off the discrete
                // stage, that blend landed the instant `displayedSkeleton` was
                // assigned — which happens outside any transaction, so
                // `.position` had nothing to interpolate and the badges simply
                // reappeared somewhere else. `leafLift` carries the same number
                // but is set inside `withAnimation(extensionAnimation)`, so the
                // move animates, and it is what `shootExtent` below already
                // used — the two were reading the plant at different moments.
                // Games and pets: only the sapling carries their growth, so only
                // the sapling carries their badges, each pinned to its leaves in
                // the artwork (`SaplingArt.badgeAnchor`).
                // **And the canopy (owner, 2026-11-27):** its sprout carries
                // them too — games above its tip, pets to its right.
                if displayedSkeleton.illustrated == .sapling || displayedSkeleton.illustrated == .canopy {
                    ForEach([Modality.games, .pets]) { modality in
                        if let anchor = SeedlingArt.sproutBadgeAnchor(for: modality, extended: badgeLift) {
                            ModalityBadge(modality: modality, progress: badgeProgress(modality),
                                          diameter: Self.badgeRatio * side)
                                // Before `.position` — see the note on the first badge.
                                // Live like their cards: the picker says what is
                                // coming, since no integration exists for either yet.
                                .modifier(BadgeTap(modality: modality,
                                                   isEnabled: !viewModel.isDistilling
                                                       && (modality.isAvailable || !modality.plannedApps.isEmpty)) {
                                    connect(modality)
                                })
                                .position(saplingBadge(modality,
                                                       from: TreeGeometry.illustration(anchor, in: CGRect(origin: .zero, size: geometry.size)),
                                                       in: CGRect(origin: .zero, size: geometry.size), at: context.date)
                                    .lifted(by: lift))
                                .scaleEffect(gamesPetsBadgesArrived ? 1 : 0.72)
                                .opacity(gamesPetsBadgesArrived ? 1 : 0)
                                .allowsHitTesting(gamesPetsBadgesArrived)
                        }
                    }
                }

                if displayedSkeleton.illustrated != nil {
                    ForEach(SeedlingArt.shoots(by: leafLift)) { shoot in
                        if let modality = shootModality(shoot) {
                            ModalityBadge(modality: modality, progress: badgeProgress(modality),
                                          diameter: Self.badgeRatio * side)
                                // Before `.position` — see the note on the music
                                // badge above.
                                .modifier(BadgeTap(modality: modality, isEnabled: !viewModel.isDistilling) {
                                    connect(modality)
                                })
                                // Before `.position`; see the note on the first
                                // badge above.
                                .tutorialTarget(tutorialBadgeTarget(modality))
                                .position(saplingBadge(modality,
                                                       from: shootBadge(shoot, in: CGRect(origin: .zero, size: geometry.size), extended: badgeLift),
                                                       in: CGRect(origin: .zero, size: geometry.size), at: context.date)
                                    .lifted(by: lift))
                                .scaleEffect(hasShootBadgeArrived[shoot.id] == true ? 1 : 0.72)
                                .opacity(hasShootBadgeArrived[shoot.id] == true ? 1 : 0)
                                .allowsHitTesting(hasShootBadgeArrived[shoot.id] == true)
                        }
                    }
                }
                }
                }
            }
            .opacity(rose == .sapling ? 1 : 0)
            .animation(reduceMotion ? nil : .easeOut(duration: 0.25), value: rose)
            .allowsHitTesting(rose == .sapling)
            .accessibilityHidden(rose != .sapling)

            if isWatering && rose == .sapling {
                WateringCanOverlay(isRunning: viewModel.isDistilling)
            }
        }
        // Square, so the tree keeps its proportions and the badge and sparkles
        // stay where they were placed relative to it. Left to fill a tall frame
        // it would sink to the bottom with a hole above it.
        //
        // Not made taller to give the later stages room, either: `.fit` honours
        // the ratio by *shrinking* when the vertical space is short, and the
        // whole plant came out smaller. The crown grows into the gap between
        // the illustration's canvas and the top of this square instead —
        // nothing clips it, since the drawing is bottom-aligned.
        .aspectRatio(1, contentMode: .fit)
        .frame(maxWidth: .infinity)
        .background {
            if animatesFlowerbud {
                FlowerbudRain(began: rainBegan, plane: .distant)
                    .padding(.top, -Self.gardenTopGap)
                    .transition(.identity)
            }
        }
        .overlayPreferenceValue(RoseTipBounds.self) { anchor in
            if animatesFlowerbud {
                GeometryReader { proxy in
                    FlowerbudRain(began: rainBegan, plane: .near(rose: justImported == nil ? anchor.map { proxy[$0] } : nil))
                }
                .padding(.top, -Self.gardenTopGap)
                .allowsHitTesting(false)
                .accessibilityHidden(true)
                .transition(.identity)
            }
        }
        .onChange(of: animatesFlowerbud) { active in
            if active { rainBegan = Date() }
        }
    }

    /// Keep the question reader mounted even when it has no controls. Only
    /// visible rows add spacing here, so an empty reader contributes no gap.
    private func promptHeader(_ proxy: ScrollViewProxy) -> some View {
        VStack(spacing: 0) {
            Color.clear.frame(height: Self.rowsTopPadding - Self.rowSpacing).id(Self.promptsHead)

            #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
            #if WRITTEN_CAMPUS_PROFILE && !WRITTEN_CAMPUS_STUDENT
            if !viewModel.isDisconnectingAll, let scope = viewModel.campusScope {
                CampusProfileControl(viewModel: viewModel, scope: scope)
                    .padding(.top, Self.rowSpacing)
            }
            #endif
            #if WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS
            if !viewModel.isDisconnectingAll {
                ForEach(viewModel.campusAnchors.offers) { offer in
                    if offer.owner == AccountScope.current {
                        CampusAnchorControl(viewModel: viewModel, offer: offer)
                            .padding(.top, Self.rowSpacing)
                            .onAppear { proxy.scrollTo(Self.promptsHead, anchor: .top) }
                    }
                }
            }
            #endif
            if let importID = revealImportID {
                let shake = tappedRevealID != importID && rosePresentation.active && !reduceMotion
                    && pickedModality == nil && tutorialStep == nil && !isCovering
                    && !reviewSession.isActive(owner: AccountScope.current, importID: importID)
                invitationCard(title: "Your flower is ready.",
                               subtitle: Text("Reveal your taste.").foregroundColor(GardenPalette.muted),
                               buttonTitle: "Reveal", symbol: "camera.macro", shake: shake) {
                    tappedRevealID = importID
                    onOpenToon(GardenDraw(owner: AccountScope.current, importID: importID))
                }
                .padding(.top, Self.rowSpacing)
            }
            // Mount one reader for the completed report.
            let owner = AccountScope.current
            if scenePhase == .active, isVisible, !viewModel.isHydrating, !viewModel.isDisconnectingAll,
               let analysis = viewModel.personality,
               analysis.canReview(owner: owner, tree: viewModel.treeState) {
                PersonalityQuestionCard(owner: owner, importID: analysis.importID,
                                        show: personalitySheetOwner == nil && rose != .sapling
                                            && justImported != analysis.importID,
                                        session: $reviewSession,
                                        rowSpacing: Self.rowSpacing,
                                        onFinish: { firstBloom in
                    nextReview = ReviewDestination(owner: owner, importID: analysis.importID,
                                                   firstBloom: firstBloom)
                }) {
                    proxy.scrollTo(Self.promptsHead, anchor: .top)
                }
                .id(owner + analysis.importID.uuidString + viewModel.questionRevision.uuidString)
            }
            #endif
        }
    }

    /// The bars at the foot of the screen: one for every source already
    /// connected, and the invitation to the next one underneath them.
    ///
    /// They stack rather than replace each other. Connecting pushes the finished
    /// bar up and slides the next one in from below, so the screen keeps a
    /// record of what the plant was grown from instead of forgetting each step
    /// as it completes.
    private var prompts: some View {
        ScrollViewReader { proxy in
            ScrollView(.vertical) {
                VStack(spacing: Self.rowSpacing) {
                    promptHeader(proxy)

                    #if WRITTEN_CAMPUS_STUDENT
                    // Keep one Personality row, even during a partial restore.
                    // A new consent or a pending withdrawal must be reachable
                    // above the optional connections on a small screen.
                    if let scope = pendingPersonality {
                        CampusProfileControl(viewModel: viewModel, scope: scope) {
                            connect(.personality)
                        }
                        .id(scope.request.importID)
                        .tutorialTarget(viewModel.treeState.connectedModalities.first == .personality
                                        ? .connectedBar : nil)
                    }
                    #endif

                    // **The invitation comes first, always** (owner,
                    // 2026-11-27) — the next thing to do above what is done.
                    // The branch that just failed takes the card back, ahead of
                    // whichever one the sequence would offer. Its message, its
                    // Connect button — so the retry is on the thing that broke
                    // rather than on the next thing along.
                    if let prompt = promptModality {
                        promptCard(for: prompt)
                            .transition(.move(edge: .bottom).combined(with: .opacity))
                            .id(prompt)
                            .tutorialTarget(.promptCard)
                    }

                    #if WRITTEN_CAMPUS_STUDENT
                    if viewModel.personality == nil, promptModality != .personality,
                       !viewModel.isHydrating, !viewModel.isDistilling,
                       !viewModel.isDisconnectingAll, tutorialStep == nil {
                        Button(viewModel.knownConnections.subtracting(["user"]).isEmpty
                               ? "Continue with text only" : "Continue to Personality") {
                            connect(.personality)
                        }
                        .font(.subheadline.weight(.medium))
                        .foregroundStyle(GardenPalette.ink)
                        .frame(minHeight: 44)
                        .accessibilityIdentifier("campus.continuePersonality")
                    }
                    #endif

                    // Keep the unconnected choice in the visible part of the
                    // list, directly below Personality and above completed rows.
                    optionalBranches

                    // **Newest on top** (owner, 2026-11-27): a new connection
                    // arrives under the invitation and pushes the older bars
                    // down, so the stack reads oldest (bottom) to newest (top).
                    ForEach(connectedRows) { modality in
                        ConnectedBar(
                            modality: modality,
                            sources: viewModel.connectedSources(for: modality),
                            // The same `connect` the badges and the prompt card
                            // call, so all three routes to a source open the
                            // same picker and record the same attribution.
                            isEnabled: !viewModel.isDistilling,
                            onTap: { connect(modality) }
                        )
                        .transition(.move(edge: .top).combined(with: .opacity))
                        // Only the first, because the step says "the icon" and
                        // means the one somebody just made — lighting all of
                        // them would point at a row rather than at a thing.
                        .tutorialTarget(
                            modality == viewModel.treeState.connectedModalities.first
                                ? .connectedBar : nil
                        )
                    }
                }
                .frame(maxWidth: .infinity)
                // A short stack sits at the bottom of the viewport rather than
                // the top, so the invitation and the Dashboard button stay put
                // and the rows fill upward into the space above them — which is
                // where they were before any of this scrolled.
                // A short stack sits at the top now, under the invitation.
                .frame(minHeight: Self.promptsDrawn, alignment: .top)
            }
            // Drawn over the taller window and faded at its top, then handed to
            // the layout at the reserve. Two frames, in that order: the scroll
            // view clips to the first, so it overhangs the reserve upward and
            // the garden below is still measured against a height that has not
            // changed. This is what buys the extra rows without the plant
            // moving — at four connected the invitation is gone, leaving 232
            // points of rows, which is 4.46 of the 52-point pitch.
            // No bounce while the content fits, which today it always does — the
            // stack tops out at 232 points against a 260-point viewport. Left
            // bouncing, it ran *at the same time* as the page drag on top of it
            // (they are simultaneous gestures), so the rows sprang around under
            // a page that was itself moving. Scrolling still works the moment
            // there is something to scroll.
            .modifier(NoIdleBounce())
            .frame(height: Self.promptsDrawn)
            .mask(
                LinearGradient(
                    stops: [
                        .init(color: .clear, location: 0),
                        .init(color: .black, location: Self.barsFade / Self.promptsDrawn),
                        .init(color: .black, location: 1)
                    ],
                    startPoint: .top,
                    endPoint: .bottom
                )
            )
            .frame(height: Self.promptsReserve, alignment: .bottom)
            .onAppear { proxy.scrollTo(Self.promptsHead, anchor: .top) }
            // A new connection lands at the bottom; without this it arrives
            // below the fold on a stack that has started scrolling, so the one
            // thing the user just did is the one thing they cannot see.
            .onChange(of: viewModel.treeState) { _ in
                withAnimation(.spring(response: 0.6, dampingFraction: 0.85)) {
                    proxy.scrollTo(Self.promptsHead, anchor: .top)
                }
            }
            // **A failure grows the card and changes nothing about the tree.**
            //
            // Which is why the line above never fired for one: `treeState` is
            // the same before and after a distillation that returned nothing.
            // The card got ~95pt taller inside a fixed 288pt window and the new
            // content — the message's last lines, and the button under it —
            // went below the fold, where it stayed for a week. Keyed on the
            // statuses because that is what a failure actually moves.
            #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
            .onChange(of: revealImportID) { id in
                if id != nil { scrollToHead(proxy) }
            }
            #endif
            .onChange(of: viewModel.healthStatus) { _ in scrollToHead(proxy) }
            .onChange(of: viewModel.calendarStatus) { _ in scrollToHead(proxy) }
            .onChange(of: viewModel.appleMusicStatus) { _ in scrollToHead(proxy) }
            .onChange(of: viewModel.youtubeStatus) { _ in scrollToHead(proxy) }
        }
        .animation(.spring(response: 0.6, dampingFraction: 0.85), value: viewModel.treeState)
    }

    #if WRITTEN_CAMPUS_STUDENT
    private var pendingPersonality: CampusProfile.Scope? {
        viewModel.isDisconnectingAll ? nil : viewModel.campusScope
    }
    #endif

    private var connectedRows: [Modality] {
        let rows = viewModel.treeState.connectedModalities.reversed()
        #if WRITTEN_CAMPUS_STUDENT
        if pendingPersonality != nil { return rows.filter { $0 != .personality } }
        #endif
        return Array(rows)
    }

    /// The top of the scrolling stack — where the invitation is — which is
    /// where it should sit whenever the set of connections changes or the card
    /// grows with a failure.
    private static let promptsHead = "prompts-head"

    private func scrollToHead(_ proxy: ScrollViewProxy) {
        withAnimation(.spring(response: 0.6, dampingFraction: 0.85)) {
            proxy.scrollTo(Self.promptsHead, anchor: .top)
        }
    }

    /// The arrow at the foot of the page: the only sign that there is anything
    /// under it.
    ///
    /// Not a control. It is a label for the gesture, so it takes no taps —
    /// `allowsHitTesting(false)` rather than merely having no action, or it
    /// would swallow the drag that starts on top of it, which is exactly where
    /// a user aiming at the arrow will start one.
    private var revealHandle: some View {
        Image(systemName: "chevron.up")
            .font(.system(size: 15, weight: .semibold))
            .foregroundColor(GardenPalette.gold)
            .offset(y: arrowLift)
            .opacity(canReveal ? 1 : 0)
            .animation(.easeInOut(duration: 0.35), value: canReveal)
            .allowsHitTesting(false)
            .onAppear(perform: startBobbing)
            .onDisappear { bobbing?.cancel() }
    }

    /// Two hops, a pause, two hops — rather than a continuous rise and fall.
    ///
    /// A steady bob is ambient and stops being read after a few seconds; a
    /// burst with a gap is a signal, because the gap is what makes the next
    /// burst an event. `repeatForever(autoreverses:)` cannot express it — it
    /// only knows one cycle — so the rhythm is driven from a task and each hop
    /// is its own animation.
    private func startBobbing() {
        bobbing?.cancel()
        bobbing = Task { @MainActor in
            while !Task.isCancelled {
                // Nothing to advertise, or the page is already up: idle rather
                // than exit, since either can change without this restarting.
                guard canReveal, !isDragging else {
                    try? await Task.sleep(nanoseconds: 400_000_000)
                    continue
                }
                for _ in 0..<2 {
                    withAnimation(.easeOut(duration: 0.24)) { arrowLift = -7 }
                    try? await Task.sleep(nanoseconds: 240_000_000)
                    withAnimation(.easeIn(duration: 0.26)) { arrowLift = 0 }
                    try? await Task.sleep(nanoseconds: 260_000_000)
                }
                try? await Task.sleep(nanoseconds: 1_300_000_000)
            }
        }
    }

    /// Dragging the page itself, which is the gesture the arrow is advertising.
    ///
    /// **Measured in `.global`, and it has to be.** `HomeView` moves this whole
    /// view in response to what this reports, and a `DragGesture` measures its
    /// translation against the view it is attached to — so in the default local
    /// space the page moving under the finger changed the frame the translation
    /// was measured in, which changed the translation, which moved the page
    /// again. That is a feedback loop, and on device it read as the page
    /// shaking. The global space does not move when the page does.
    private var revealDrag: some Gesture {
        DragGesture(minimumDistance: 8, coordinateSpace: .global)
            .onChanged { value in
                guard canReveal else { return }
                // Clamped at zero: the dashboard is above this page and there is
                // nothing below it, so pulling down does nothing rather than
                // implying a third screen.
                if !isDragging { isDragging = true }
                onRevealDrag(max(0, -value.translation.height))
            }
            .onEnded { value in
                guard canReveal, isDragging else { return }
                isDragging = false
                // Where the finger was going, not just where it stopped, so a
                // short flick commits the same way a long slow pull does.
                let projected = max(0, -value.predictedEndTranslation.height)
                onRevealEnd(projected >= Self.commitDistance)
            }
    }


    /// Games and Pets share one growth stage. Either can be added later.
    private var optionalBranches: some View {
        ForEach(upcomingModalities) { modality in
            promptCard(for: modality)
                .transition(.move(edge: .bottom).combined(with: .opacity))
                .id(modality)
                .tutorialTarget(promptModality == nil && modality == upcomingModalities.first ? .promptCard : nil)
        }
    }

    private var upcomingModalities: [Modality] {
        let branches = viewModel.treeState.branches
        guard Modality.offered.allSatisfy({ branches[$0] != nil }) else { return [] }
        let prompt = promptModality
        return [Modality.games, .pets].filter { branches[$0] == nil && $0 != prompt }
    }

    /// A failed connection gets the first card until it succeeds.
    private var promptModality: Modality? {
        if let attempted = lastAttempted,
           viewModel.treeState.canOpen(attempted),
           viewModel.failureMessage(for: attempted) != nil {
            return attempted
        }
        return viewModel.treeState.nextModality
    }

    private func promptCard(for next: Modality) -> some View {
        let first = viewModel.treeState.isSeedling
        // What went wrong last time, or — where it can be known without asking —
        // what will go wrong this time. The same card, message and button serve
        // both: a permission that is off is the same problem whether it is
        // discovered before the attempt or after it.
        //
        // Read for the dependency, not the value. `blockedMessage` calls
        // `EKEventStore.authorizationStatus` synchronously and nothing publishes
        // a change, so SwiftUI has no reason to rebuild this card when the user
        // comes back from Settings — the warning would outlive the problem.
        // Touching a `@State` that moves on `scenePhase` gives it one.
        _ = permissionTick
        let failure = viewModel.failureMessage(for: next) ?? viewModel.blockedMessage(for: next)

        // **A partial run is not a failure and must not be drawn as one.** It
        // shares this card's full-width slot — the only place on the garden a
        // sentence fits — but leaves the headline and the button alone: the ask
        // is still "connect this", not "that didn't work, go again".
        let shortfall = failure == nil ? viewModel.shortfallMessage(for: next) : nil

        let subtitle = Text(next == .personality ? "Finish with " : (first ? "Start with " : "Continue with "))
            .foregroundColor(GardenPalette.muted)
            + Text((next == .personality ? "personality" : next.label) + ".")
                .foregroundColor(GardenPalette.gold)
        let available = next.isAvailable || !next.plannedApps.isEmpty
        return invitationCard(
            title: failure == nil ? (first ? "Ready to grow?" : "Ready for more?") : "That didn't work",
            subtitle: subtitle,
            buttonTitle: failure == nil ? "Connect \(next.label)" : "Try again",
            symbol: next.systemImage, compact: next == .personality,
            busy: viewModel.isDistilling && (distillingModality ?? next) == next,
            available: available, disabled: viewModel.isDistilling,
            failure: failure, note: failure ?? shortfall
        ) { connect(next) }
    }

    private func invitationCard(title: String, subtitle: Text, buttonTitle: String, symbol: String,
                                compact: Bool = false, busy: Bool = false, available: Bool = true,
                                disabled: Bool = false, failure: String? = nil, note: String? = nil,
                                shake: Bool = false,
                                action: @escaping () -> Void) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: compact ? 4 : 10) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(title)
                        .lineLimit(1)
                        .font(.system(size: 16, weight: .semibold))
                        .foregroundStyle(failure == nil ? GardenPalette.ink : Self.errorRed)
                    subtitle
                        .font(.system(size: 15))
                        .lineLimit(1)
                }
                .layoutPriority(1)

                Spacer(minLength: 0)

                Button(action: action) {
                    HStack(spacing: compact ? 4 : 6) {
                        if busy {
                            ProgressView().tint(GardenPalette.card)
                        } else {
                            Image(systemName: symbol)
                                .font(.system(size: 15))
                                .accessibilityHidden(true)
                        }
                        Text(buttonTitle)
                            .allowsTightening(true)
                            .lineLimit(1)
                            .minimumScaleFactor(0.72)
                    }
                }
                .buttonStyle(PressShrinkButtonStyle(fill: GardenPalette.gold, foreground: GardenPalette.card,
                                                   expands: false, font: .system(size: 15, weight: .semibold),
                                                   horizontalPadding: 10, minHeight: 48))
                .modifier(RevealShake(active: shake))
                .accessibilityLabel(buttonTitle)
                .opacity(available ? 1 : 0.5)
                .disabled(disabled || !available)
            }

            // Why the last attempt came to nothing. Full width rather than in
            // the column beside the button: these messages name a Settings path,
            // and a path that wraps to four lines in a 180pt column is one
            // nobody follows.
            //
            // It grows the card, which nudges the garden up — accepted here
            // where it isn't for the connected bars, because a failure is an
            // exception rather than a step of the flow, and reserving the room
            // permanently would cost the plant that height at every stage.
            if let note {
                VStack(alignment: .leading, spacing: 8) {
                    Text(note)
                        .font(.system(size: 13))
                        .foregroundStyle(GardenPalette.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        // **Long-press to copy, for the builds that carry a
                        // diagnostic trail.** A tester's screenshot is the only
                        // instrument this project has, and a wrapped line of
                        // stage names and error codes is exactly the thing that
                        // gets cropped, blurred or retyped wrong. Copying hands
                        // over the whole string.
                        //
                        // Only where there is something worth copying:
                        // `BuildKind.showsDiagnostics` is Debug and TestFlight,
                        // and in a shipped build this is one plain sentence that
                        // a context menu would only clutter.
                        .contextMenu {
                            if BuildKind.showsDiagnostics {
                                Button {
                                    UIPasteboard.general.string = failure
                                } label: {
                                    Label("Copy details", systemImage: "doc.on.doc")
                                }
                            }
                        }

                    // The way out, not just a description of the problem.
                    //
                    // Every permission this app asks for can be refused in a
                    // place the app cannot reach, and saying so while making the
                    // reader find that place themselves is the difference
                    // between a dead end and a fix.
                    //
                }
            }
        }
        // Tighter than the connected bars above it: this row carries two
        // lines of text and the widest button, and the width has to come from
        // somewhere that isn't the type size.
        .padding(.horizontal, 12)
        .padding(.vertical, 14)
        .background(GardenPalette.card, in: RoundedRectangle(cornerRadius: 22))
        .overlay {
            RoundedRectangle(cornerRadius: 22)
                .strokeBorder(
                    failure == nil ? GardenPalette.ink.opacity(0.06) : Self.errorRed.opacity(0.35),
                    lineWidth: 1
                )
        }
        .animation(.easeOut(duration: 0.25), value: failure)
    }

    /// The same red the birthday sheet rejects with, so a failure looks the same
    /// wherever it appears.
    private static let errorRed = Color(red: 0.72, green: 0.20, blue: 0.16)

    /// Beside the tip of the right-hand cotyledon, offset out and a little down
    /// so the badge clears the blade instead of sitting on it. The generated
    /// tree has no cotyledons, so it keeps the old fixed spot.
    /// How much further from the stem every badge sits than the growth it marks.
    ///
    /// **One constant, applied with the sign of the side it is on**, so the left
    /// column moves left exactly as far as the right column moves right. Adding
    /// it per-site would let the two drift apart, and a plant whose badges are
    /// 4pt further out on one side than the other reads as crooked long before
    /// anybody works out why.
    ///
    /// In unit space, so it scales with the garden square like everything else
    /// the illustration is built from — 0.05 is about 13pt on a 17 Pro and 6pt
    /// on an SE, which is the right relationship: the gap should grow with the
    /// plant rather than staying a fixed number of points.
    private static let badgeSpread: CGFloat = 0.05

    /// On the sapling every badge is pinned to the artwork rather than to the
    /// shoots of the drawing it replaces; `nil` at every other stage.
    /// The canopy's games and pets wait for its sprout; the sapling's are part
    /// of the artwork, which arrives whole.
    private var gamesPetsBadgesArrived: Bool {
        displayedSkeleton.illustrated == .sapling ? hasBadgeArrived : hasSproutBadgesArrived
    }

    /// A badge's position, carried from where the grown plant puts it toward
    /// its pin on the sapling's artwork as the climb to the sapling goes on —
    /// the same `leafLift` the plant grows on, so badges travel with the
    /// growth instead of jumping to the drawing the moment the stage changes.
    /// At rest at stage 5 it is the artwork's pin exactly; below stage 4's end
    /// it is the grown plant's position untouched.
    ///
    /// **Driven by the badges' own clock, not by animating `leafLift`.** The
    /// badges are redrawn every frame inside the bob's `TimelineView`, and a
    /// long move animated by SwiftUI underneath that came apart — ring and fill
    /// drawn at different points mid-flight. Computing the blend from
    /// `context.date` puts the whole badge at one point every frame.
    private func saplingBadge(_ modality: Modality, from grown: CGPoint, in rect: CGRect, at date: Date) -> CGPoint {
        let toward = saplingBlend(at: date)
        guard toward > 0, let anchor = SaplingArt.badgeAnchor(for: modality) else { return grown }
        let art = TreeGeometry.illustration(anchor, in: rect)
        return CGPoint(x: grown.x + (art.x - grown.x) * toward, y: grown.y + (art.y - grown.y) * toward)
    }


    private func cotyledonBadge(in rect: CGRect, extended: CGFloat? = nil) -> CGPoint {
        guard displayedSkeleton.illustrated != nil else {
            return CGPoint(x: rect.width * 0.74, y: rect.height * 0.58)
        }
        let tip = SeedlingArt.cotyledonTip(mirrored: true, extended: extended ?? leafLift)
        // The cotyledon badge is always the right-hand one, so the spread is
        // always added rather than signed.
        return TreeGeometry.illustration(
            CGPoint(x: tip.x + 0.074 + Self.badgeSpread, y: tip.y + 0.082),
            in: rect
        )
    }

    /// Just outside a shoot's cluster, level with it and on the shoot's own
    /// side of the stem.
    private func shootBadge(_ given: SeedlingArt.Shoot, in rect: CGRect, extended: CGFloat? = nil) -> CGPoint {
        // The shoot as it stands at `extended`, when a clock is driving it.
        let lift = extended ?? leafLift
        let shoot = extended == nil ? given
            : (SeedlingArt.shoots(by: lift).first { $0.id == given.id } ?? given)
        let extent = SeedlingArt.shootExtent(of: shoot, extended: lift)
        // Signed by the side the shoot is on, so both columns move out by the
        // same distance rather than one drifting relative to the other.
        let side: CGFloat = shoot.reach.width < 0 ? -1 : 1
        let outward: CGFloat = side * (0.082 + Self.badgeSpread)

        // The topmost shoot carries its badge *above* rather than beside it:
        // this is the newest growth, drawn with a bud at its tip, and a badge
        // over the bud says what that bud is for.
        //
        // Full outward travel, not less. Tucking it in toward the stem — which
        // seemed right, since there is no neighbouring badge to clear — put it
        // squarely on the cotyledon blade, because the cotyledons reach further
        // out at this height than the shoot does.
        //
        // Dropped from -0.082 to -0.028. At -0.082 the badge cleared the big
        // upper-left blade by 24px of a 144px badge, which is close enough to
        // read as sitting on it. The blade runs down-and-right through here, so
        // travelling down is what opens the gap — about half a pixel of
        // clearance per pixel of travel — and this lands ~55px clear while
        // staying well above the badge below it.
        if shoot.id == Self.boughShootID {
            // The 1.15 applies to the tuned 0.082 only. Multiplying the spread
            // by it as well would push this one badge 15% further out than its
            // neighbours, which is exactly the asymmetry the single constant is
            // meant to prevent.
            return TreeGeometry.illustration(
                CGPoint(x: extent.x + side * (0.082 * 1.15 + Self.badgeSpread), y: extent.y - 0.028),
                in: rect
            )
        }

        return TreeGeometry.illustration(
            CGPoint(x: extent.x + outward, y: extent.y + 0.010 + Self.firstShootDrop(shoot)),
            in: rect
        )
    }

    /// Extra clearance for the lowest shoot's badge, and nothing else's.
    ///
    /// Every other badge is spaced from its neighbour by the pitch between two
    /// shoots, which the drawing sets. The first one's neighbour is the
    /// *cotyledon* badge, which hangs off the leaves rather than off a shoot and
    /// so is not spaced by anything — at stage 1 the two sat 6pt apart, on 48pt
    /// badges, and read as one object.
    ///
    /// Applied to shoot 0 alone for that reason. Dropping every shoot would
    /// leave the crowding it is meant to fix exactly as it was, since the shoots
    /// would move together, and would push the upper ones off their own growth.
    /// Sign is positive because the illustration's y runs down the page, and the
    /// cotyledon badge sits above this one.
    private static func firstShootDrop(_ shoot: SeedlingArt.Shoot) -> CGFloat {
        shoot.id == 0 ? 0.031 : 0
    }

    /// The modality the cotyledon badge stands for: the first one connected.
    ///
    /// Read from the sequence rather than written as `.music`, which is what it
    /// used to be — the order is now `Modality.allCases`' business alone, and a
    /// name hardcoded here would quietly disagree with it.
    private static var firstModality: Modality { Modality.offered[0] }

    /// The third and last shoot, added at `.bough`. Named rather than written
    /// as `2` at the one place it is used, because it is a fact about the
    /// drawing rather than an arbitrary index.
    private static let boughShootID = 2

    /// The source a shoot stands for: the cotyledons are music, so the shoots
    /// carry the ones after it, in the order they unlock. A shoot with nothing
    /// left to offer carries nothing.
    /// How far round its rim a badge's ring has gone.
    ///
    /// The running distillation is checked first: `treeState` gains the modality
    /// the moment its records land, but the progress value is still walking its
    /// last stretch to 1 while the banner fades out. Reading the connected state
    /// first would snap that stretch shut.
    private func badgeProgress(_ modality: Modality) -> Double {
        if distillingModality == modality { return distillProgress }
        return viewModel.treeState.branches[modality] != nil ? 1 : 0
    }

    private func shootModality(_ shoot: SeedlingArt.Shoot) -> Modality? {
        // The offered sequence, so a hidden modality's badge is not drawn on a
        // shoot nobody can light. The shoot itself stays — it always had a bud
        // at its tip and no app behind it.
        // The four the seedling's shoots stand for. Games and pets have no
        // shoot of their own here — their badges are pinned to the sapling's
        // artwork instead — so they must not fall onto the next shoot in line.
        let all = Modality.offered.filter { $0 != .games && $0 != .pets }
        let index = shoot.id + 1
        guard index < all.count else { return nil }
        let modality = all[index]
        return viewModel.treeState.canOpen(modality) ? modality : nil
    }

    // MARK: - Behaviour

    /// Always the picker, even for a modality with one app.
    ///
    /// It used to shortcut straight to the distiller when there was only one
    /// source, which made the three buttons behave differently from each other
    /// — Music asked, Media and Lifestyle jumped. Naming the app before sending
    /// someone to a system permission sheet is the more honest order, and it is
    /// also where "no apps available on this device" can be said at all.
    /// Starts whatever the picker was asked for, now that it has gone.
    ///
    /// `requestedModality` is not set here: `connect(_:)` already recorded it
    /// when the picker opened, which is deliberately earlier than this — by the
    /// time a distillation starts, the only thing left to go on is
    /// `nextModality`, and that is the wrong answer for a re-distill.
    /// Whether the fitness-purpose sheet is up. Its own flag rather than a
    /// value, because unlike `pickedModality` there is nothing to carry — the
    /// only source that asks this question is Health.
    @State private var isAskingFitnessPurpose = false

    private func startChosenSource() {
        personalitySheetOwner = nil
        #if WRITTEN_CAMPUS_STUDENT
        let owner = campusPickerOwner
        campusPickerOwner = nil
        #endif
        guard let source = chosenSource else { return }
        chosenSource = nil
        #if WRITTEN_CAMPUS_STUDENT
        // Never apply a source choice to an account that signed in during dismissal.
        guard owner == AccountScope.current, !viewModel.isDisconnectingAll else { return }
        #endif

        // **Health is asked what its data is *for* before iOS is asked whether
        // it may be read.** Two different questions: HealthKit's sheet grants
        // access, and the vault refuses a HealthKit row without a recorded
        // `fitness_connection` purpose grant on top of it.
        //
        // Only where the vault is actually enabled for Health, and only once —
        // asking somebody who already agreed is asking them to doubt it.
        guard source == "health",
              AppConfig.semanticIngestionSources.contains("health")
        else {
            viewModel.distill(source: source)
            return
        }
        Task {
            if await FitnessPurposeGrantService.shared.isGranted == true {
                viewModel.distill(source: source)
            } else {
                isAskingFitnessPurpose = true
            }
        }
    }

    private func connect(_ modality: Modality) {
        // **The one place both lit routes meet.** The prompt card's button and
        // the connected-source icon both land here, which is why the tutorial
        // listens at this point rather than on either control: a step that says
        // "the icon or the button" has to end on either.
        if modality == .personality {
            guard viewModel.treeState.canOpen(.personality), !viewModel.isDisconnectingAll else { return }
            personalitySheetOwner = AccountScope.current
            pickedModality = .personality
            return
        }
        tutorialSawConnectTapped()
#if DEBUG
        // **Games and pets connect for pretend in debug builds** (owner,
        // 2026-11-27), so the climb to the sapling — and the watering that
        // follows when the other one, or either again, is connected — can be
        // seen before their integrations exist. Release builds open the picker,
        // which says what is coming.
        if modality.sources.isEmpty, !modality.plannedApps.isEmpty {
            requestedModality = modality
            viewModel.previewConnect(modality)
            return
        }
#endif
        #if WRITTEN_CAMPUS_STUDENT
        campusPickerOwner = AccountScope.current
        #endif
        pickedModality = modality
        // Remembered here rather than worked out when the distillation starts:
        // by then the only thing left to go on is `nextModality`, which is a
        // different question and the wrong answer for a re-distill.
        requestedModality = modality
    }

    /// Draws a plant that is simply *there* — no entrance, no growth.
    ///
    /// Both callers need every one of these five, which is why it is one
    /// function rather than two similar blocks: the skeleton, full opacity, the
    /// cotyledon badge, every shoot badge this stage has, and `leafLift`. That
    /// last one is not decoration — badge *positions* are read off it, so a
    /// settled plant with `leafLift` at zero would put its icons in the wrong
    /// place even once they were visible.
    private func settle(to skeleton: TreeSkeleton) {
        displayedSkeleton = skeleton
        treeOpacity = 1
        hasBadgeArrived = true
        if let stage = skeleton.illustrated {
            hasSproutBadgesArrived = stage.rawValue >= SeedlingStage.canopy.rawValue
            for shoot in SeedlingArt.shoots(by: stage.extended) {
                hasShootBadgeArrived[shoot.id] = true
            }
        }
        // Straight to full extension: the animated form is in step with a stem
        // that, this time, is not climbing.
        leafLift = skeleton.illustrated?.extended ?? 1
        aimSaplingBlend(at: skeleton.illustrated, animated: false)
        // A coach mark may have been earned while its badge was still on its
        // way in — see `openPendingTutorialIfReady`.
        openPendingTutorialIfReady()
    }

    private func growTree() async {
        let next = viewModel.skeleton

        // **A plant arriving from the server has not grown.** While the restore
        // is still in flight the tree is whatever the local cache held — nothing
        // at all, on an account that has just signed in on this device — so
        // drawing it and calling that "the first draw" makes the *real* plant,
        // when it lands a moment later, look like growth: dissolve, regrow,
        // badges popping in on their own timers. That is the reassembly people
        // reported after switching accounts.
        //
        // Snapped, and deliberately without setting `hasDrawnOnce`, so the draw
        // that follows hydration is still treated as the first one and takes the
        // settle path below rather than the growth path.
        //
        // **Through `settle`, not by assigning the skeleton alone.** Written the
        // short way this returned before the badges were told they had arrived —
        // and they draw at `opacity(hasShootBadgeArrived ? 1 : 0)`, so they were
        // invisible. Worse, `growTree` only re-runs when `treeState` *changes*:
        // on a relaunch where the cache already matches the server it never
        // changes, so nothing ever set the flags and the icons stayed gone for
        // good. Reported within minutes of the build landing.
        if viewModel.isHydrating {
            settle(to: next)
            return
        }
        // Between illustrated stages the plant grows in place — `SeedlingView`
        // lengthens the stem and unfolds the shoot off the drawing that is
        // already on screen. Dissolving it first would throw away the one thing
        // that makes it read as *their* plant growing.
        let growsInPlace = displayedSkeleton.illustrated != nil && next.illustrated != nil

        if hasDrawnOnce {
            // The old plant stays put while the can pours over it. The records
            // land a moment before the distillation is marked finished, so wait
            // that out rather than letting the plant change under the can.
            while viewModel.isDistilling {
                try? await Task.sleep(nanoseconds: 80_000_000)
            }
            try? await Task.sleep(nanoseconds: UInt64(WateringCanOverlay.exitDuration * 1_000_000_000))
        }
        if hasDrawnOnce && !growsInPlace {
            // Dissolve the old shape under the last of the drops rather than
            // letting it vanish between frames.
            withAnimation(.easeIn(duration: 0.28)) { treeOpacity = 0 }
            try? await Task.sleep(nanoseconds: 280_000_000)
        }
        // **A relaunch onto a grown plant is not a beginning.** `SeedlingView`
        // settles rather than replaying its entrance in that case, and the
        // badges have to agree — left as they were they would still pop in on
        // their own timers, half a second after a plant that never grew, which
        // reads worse than either behaviour on its own.
        //
        // Computed before `hasDrawnOnce` is set, since that is the flag being
        // asked about.
        let isRelaunchOntoGrown = !hasDrawnOnce && (next.illustrated ?? .sprout) != .sprout

        hasDrawnOnce = true

        if isRelaunchOntoGrown {
            settle(to: next)
            return
        }

        displayedSkeleton = next
        treeOpacity = 1

        if !hasBadgeArrived {
            Task {
                try? await Task.sleep(nanoseconds: UInt64(SeedlingView.leavesOpenAt * 1_000_000_000))
                withAnimation(.spring(response: 0.55, dampingFraction: 0.66)) {
                    hasBadgeArrived = true
                }
                // **After the spring, not with it.** The flag is what the mark
                // waits on, but `scaleEffect` interpolates for the length of the
                // spring while the hole is cut from the layout frame at full
                // size — so opening on the flag alone still shows a badge
                // growing inside a spotlight it does not fill.
                try? await Task.sleep(nanoseconds: UInt64(Self.badgeSettle * 1_000_000_000))
                openPendingTutorialIfReady()
            }
        }
        if let stage = next.illustrated {
            if stage.rawValue < SeedlingStage.canopy.rawValue {
                hasSproutBadgesArrived = false
            } else if !hasSproutBadgesArrived {
                let wait = stage == .canopy ? SeedlingView.sproutOpenAt : 0
                Task {
                    try? await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000))
                    withAnimation(.spring(response: 0.55, dampingFraction: 0.66)) {
                        hasSproutBadgesArrived = true
                    }
                }
            }
            // Shoots this stage doesn't have yet forget they ever arrived, or
            // stepping back and forward again pops their badges straight in.
            let grown = Set(SeedlingArt.shoots(by: stage.extended).map(\.id))
            hasShootBadgeArrived = hasShootBadgeArrived.filter { grown.contains($0.key) }

            for shoot in SeedlingArt.shoots(by: stage.extended) where hasShootBadgeArrived[shoot.id] != true {
                // Only the shoot grown by *this* stage waits; older ones are
                // already open, so their badges come straight in.
                let wait = shoot.stage == stage ? SeedlingView.shootOpenAt(shoot) : 0
                Task {
                    try? await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000))
                    withAnimation(.spring(response: 0.55, dampingFraction: 0.66)) {
                        hasShootBadgeArrived[shoot.id] = true
                    }
                    // See the cotyledon badge above: the mark waits for the
                    // spring to land, not merely for the flag.
                    try? await Task.sleep(nanoseconds: UInt64(Self.badgeSettle * 1_000_000_000))
                    openPendingTutorialIfReady()
                }
            }
        }
        // In step with the stem: `SeedlingView` starts its climb the moment the
        // stage reaches it, and the badge is hung off the leaf it lifts.
        let lift = next.illustrated?.extended ?? 1
        // **Into or out of the sapling the badges run on the clock alone**
        // (`badgeLift`): the blend is aimed first and `leafLift` is set with no
        // animation, because an animated `leafLift` made SwiftUI animate the
        // badges too — from a frame placed for the wrong stage — while the
        // clock was moving them, and the two fought: a jump, then ring and
        // fill parting. Every other step keeps the animated lift.
        // `displayedSkeleton` is already `next` here, so leaving the sapling is
        // read off where the blend was headed.
        let touchesSapling = next.illustrated == .sapling || saplingBlendTo > 0
        aimSaplingBlend(at: next.illustrated, animated: growsInPlace)
        if growsInPlace && !touchesSapling {
            withAnimation(SeedlingView.extensionAnimation) { leafLift = lift }
        } else {
            leafLift = lift
        }
        guard !growsInPlace else {
            // `growth` drives the generated tree's outward draw, which this
            // stage doesn't use; resetting it would blank the next one's first
            // frame if the user connects again.
            growth = 1
            return
        }

        growth = 0
        withAnimation(.easeOut(duration: 1.8)) { growth = 1 }
    }
}

#if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
private struct DrawnToonSticker: View {
    let draw: GardenDraw
    let animate: Bool
    let open: (GardenDraw) -> Void
    @AppStorage private var saved: Data?

    init(draw: GardenDraw, animate: Bool, open: @escaping (GardenDraw) -> Void) {
        self.draw = draw
        self.animate = animate
        self.open = open
        _saved = AppStorage(draw.notebookKey)
    }

    var body: some View {
        ZStack {
            if let identity = DrawnNotebook.decode(saved)?.identity {
                Button { open(draw) } label: {
                    GardenSticker.toon(identity).printedArtwork
                        .frame(width: 58 * 1.6, height: 66 * 1.6)
                        .modifier(RevealShake(active: animate, tracksScroll: false))
                        .padding(.horizontal, 8)
                        .padding(.vertical, 6)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Open your \(identity.title) notebook")
                .accessibilityIdentifier("grow.toon.notebook")
            }
        }
        .task(id: draw) {
            if DrawnNotebook.decode(saved) == nil { _ = draw.restore() }
        }
    }
}
#endif

/// A single animation per burst keeps the capsule, flower and text in sync.
/// The task sleeps through the three seconds at rest, with no frame timer.
private struct RevealShake: ViewModifier {
    let active: Bool
    var tracksScroll = true
    @State private var inView = true
    @State private var burst = 0.0
    private static let duration = 0.8
    private static let rest = 3.0

    func body(content: Content) -> some View {
        if !active {
            content
        } else if #available(iOS 18, macOS 15, *), tracksScroll {
            rocking(content)
                .onScrollVisibilityChange { inView = $0 }
        } else {
            rocking(content)
        }
    }

    private func rocking(_ content: Content) -> some View {
        content.modifier(Pose(animatableData: burst))
            .task(id: inView) {
                guard inView else { return }
                do {
                    // Let the invitation scroll into place before the first shake.
                    try await Task.sleep(for: .milliseconds(300))
                    while !Task.isCancelled {
                        withAnimation(.linear(duration: Self.duration)) { burst += 1 }
                        try await Task.sleep(for: .seconds(Self.duration + Self.rest))
                    }
                } catch { return }
            }
    }

    private struct Pose: ViewModifier, Animatable {
        var animatableData: Double
        // Three left-right swings, a small rebound, then level again.
        private static let stops = [0.0, -1, 1, -1, 1, -0.9, 0.9, -0.15, 0]

        var tilt: Double {
            let step = (animatableData - floor(animatableData)) * Double(Self.stops.count - 1)
            let i = Int(step)
            let ease = (1 - cos(.pi * (step - Double(i)))) / 2
            return Self.stops[i] + (Self.stops[i + 1] - Self.stops[i]) * ease
        }

        func body(content: Content) -> some View {
            let amount = tilt
            content.rotationEffect(.degrees(5 * amount)).offset(x: 3 * amount)
        }
    }
}

/// Stops a scroll view bouncing when its content already fits.
///
/// `scrollBounceBehavior` is iOS 16.4 and this project ships to 16.0, so it is
/// wrapped rather than applied directly. On anything older the bounce stays,
/// which is the behaviour that was there before.
struct NoIdleBounce: ViewModifier {
    func body(content: Content) -> some View {
        if #available(iOS 16.4, *) {
            content.scrollBounceBehavior(.basedOnSize)
        } else {
            content
        }
    }
}

/// The mark of a connected app, in the app's own colours.
///
/// Shared source marks for the garden, connection sheets and dashboard.
struct AppMark: View {
    let source: String
    var diameter: CGFloat = 26

    var body: some View {
        // **A source without a case here draws a blank disc**, because `unknown`
        // is a faint circle and nothing else. That is what happened to Apple
        // Podcasts: the source shipped, distilled, joined the Media bar, and
        // rendered as nothing. Adding a source means adding a mark, and the
        // `default` is a placeholder for the genuinely unrecognised rather than
        // a resting place for the newest one.
        switch source {
        case "youtube": youtube
        case "apple_music": appleMusic
        case "apple_podcasts": applePodcasts
        case "spotify": spotify
        case "health": health
        case "apple_calendar": calendar
        case "google_calendar": googleCalendar
        case "outlook_calendar": outlookCalendar
        case "steam": steam
        case "twitch": twitch
        case "chatgpt": appIcon("ChatGPTLogo")
        case "claude": appIcon("ClaudeLogo")
        case "gemini": appIcon("GeminiLogo")
        case "xbox": brandSymbol("xbox.logo", tint: Color(red: 0.063, green: 0.486, blue: 0.063))
        case "playstation": brandSymbol("playstation.logo", tint: Color(red: 0.0, green: 0.263, blue: 0.612))
        case "app_store": appStore
        case "photos": photos
        case "safari": brandSymbol("safari.fill", tint: Color(red: 0.0, green: 0.48, blue: 1.0))
        // Amazon's own app icon, supplied by the owner (2026-11-28).
        case "amazon": appIcon("AmazonLogo")
        // Petco's own app icon, supplied by the owner (2026-11-28).
        case "petco": appIcon("PetcoLogo")
        // The services' own app icons, supplied by the owner (2026-11-28).
        case "disney_plus": appIcon("DisneyPlusLogo")
        case "hulu": appIcon("HuluLogo")
        case "prime_video": appIcon("PrimeVideoLogo")
        case "hbo_max": appIcon("HBOMaxLogo")
        // Placeholder on Reddit's orange until the owner supplies its icon.
        // Reddit's, Quora's and X's own icons, supplied by the owner (2026-11-29).
        // X's is a circle, so it is clipped as one rather than squared off.
        case "reddit": appIcon("RedditLogo")
        // Duolingo's own icon, supplied by the owner (2026-11-29).
        case "duolingo": appIcon("DuolingoLogo")
        case "quora": appIcon("QuoraLogo")
        case "twitter":
            Image("XLogo")
                .resizable()
                .interpolation(.high)
                .frame(width: diameter, height: diameter)
                .clipShape(Circle())
        case "netflix": netflix
        case "crunchyroll": crunchyroll
        case "chewy": chewy
        case "petsmart": petsmart
        default: unknown
        }
    }

    /// Google Calendar's mark: the waisted blue leaf and the white 31.
    ///
    /// **Three shapes, and the profile was measured off the icon rather than
    /// read off it.** Scanning the app icon row by row, as fractions of the
    /// white tile:
    ///
    ///     y 0.20   width 0.502   the cap, lightest blue
    ///     y 0.30   width 0.655   cap meets body — widest
    ///     y 0.55   width 0.606   the waist
    ///     y 0.75   width 0.655   widest again
    ///     y 0.82   —             bottom
    ///
    /// So the body is two smooth-edged trapeziums meeting at their narrow ends,
    /// with the join reading as a faint fold because the gradient crosses it;
    /// and above them a third, weaker-blue trapezium whose *wide* side is the
    /// one the body's top covers. The waist is only 7% — a gentle curve, not a
    /// pinch, and drawing it any deeper reads as an hourglass.
    ///
    /// The piece is **0.655 of the tile wide**, centred, with 0.17 of clear
    /// white either side. Two earlier drafts had it far too large: a plain white
    /// tile with blue text, then a blue rectangle at 0.78 with almost no
    /// padding.
    private var googleCalendar: some View {
        ZStack {
            RoundedRectangle(cornerRadius: diameter * 0.26)
                .fill(.white)
                .overlay {
                    RoundedRectangle(cornerRadius: diameter * 0.26)
                        .strokeBorder(GardenPalette.ink.opacity(0.10), lineWidth: 1)
                }

            ZStack {
                // The cap, behind the body so the body's wide top covers its
                // wide bottom — which is how the icon hides the join.
                GoogleCalendarCap()
                    .fill(Color(red: 0.706, green: 0.769, blue: 0.996))
                    .frame(width: diameter * 0.655, height: diameter * 0.20)
                    .offset(y: -diameter * 0.215)

                GoogleCalendarBody()
                    .fill(
                        LinearGradient(
                            colors: [
                                Color(red: 0.459, green: 0.600, blue: 0.969),
                                Color(red: 0.318, green: 0.545, blue: 0.965),
                            ],
                            startPoint: .top,
                            endPoint: .bottom
                        )
                    )
                    .frame(width: diameter * 0.655, height: diameter * 0.52)
                    .offset(y: diameter * 0.055)

                Text("31")
                    .font(.system(size: diameter * 0.30, weight: .medium))
                    .foregroundStyle(.white)
                    .offset(y: diameter * 0.055)
            }
        }
        .frame(width: diameter, height: diameter)
    }

    /// Outlook's mark, transcribed from the official SVG — see `OutlookMark`.
    ///
    /// **No longer drawn by hand, after three wrong attempts.** Each was
    /// reasoned from a render and each got the geometry wrong in a different
    /// way; the coordinates now come from the SVG's own path data.
    /// The App Store's mark: its own logo (owner, 2026-11-28), from the SVG
    /// supplied, rendered to a vector PDF (`AppStoreLogo`).
    private var appStore: some View {
        Image("AppStoreLogo")
            .resizable()
            .interpolation(.high)
            .frame(width: diameter, height: diameter)
            .clipShape(RoundedRectangle(cornerRadius: diameter * 0.24, style: .continuous))
    }

    /// Twitch's mark: its own app icon (owner, 2026-11-28).
    private var twitch: some View { appIcon("TwitchLogo") }

    /// Xbox and PlayStation: their own logos as Apple ships them in SF Symbols,
    /// white on the brand's colour in the same rounded square as the app icons.
    private func brandSymbol(_ name: String, tint: Color) -> some View {
        RoundedRectangle(cornerRadius: diameter * 0.24, style: .continuous)
            .fill(tint)
            .frame(width: diameter, height: diameter)
            .overlay(
                Image(systemName: name)
                    .resizable()
                    .scaledToFit()
                    .foregroundStyle(.white)
                    .padding(diameter * 0.2)
            )
    }

    /// Steam's mark: its own logo (owner, 2026-11-28), from the SVG they
    /// supplied, rendered to a vector PDF (`SteamLogo` asset).
    private var steam: some View {
        Image("SteamLogo")
            .resizable()
            .interpolation(.high)
            .frame(width: diameter, height: diameter)
    }

    /// Apple Photos' row mark: the eight-petal pinwheel (owner, 2026-11-28),
    /// drawn rather than embedded so it is sharp at every size, on the white
    /// tile the other app marks use.
    private var photos: some View {
        RoundedRectangle(cornerRadius: diameter * 0.26)
            .fill(.white)
            .overlay {
                RoundedRectangle(cornerRadius: diameter * 0.26)
                    .strokeBorder(GardenPalette.ink.opacity(0.10), lineWidth: 1)
            }
            .overlay { PhotosPinwheel().frame(width: diameter * 0.80, height: diameter * 0.80) }
            .frame(width: diameter, height: diameter)
    }

    /// Netflix's and Crunchyroll's row marks (owner, 2026-11-28): their
    /// logos, drawn rather than embedded, on the white tile the other app
    /// marks use.
    private var netflix: some View { whiteTile { NetflixMark().frame(width: diameter * 0.46, height: diameter * 0.74) } }
    private var crunchyroll: some View { whiteTile { CrunchyrollMark().frame(width: diameter * 0.74, height: diameter * 0.74) } }

    /// Chewy's and PetSmart's marks: their own app icons (owner,
    /// 2026-11-28), trimmed to the icon and clipped to the marks' corners.
    private var chewy: some View { appIcon("ChewyLogo") }
    private var petsmart: some View { appIcon("PetSmartLogo") }

    private func appIcon(_ name: String) -> some View {
        Image(name)
            .resizable()
            .interpolation(.high)
            .frame(width: diameter, height: diameter)
            .clipShape(RoundedRectangle(cornerRadius: diameter * 0.24, style: .continuous))
    }

    private func whiteTile<Content: View>(@ViewBuilder _ content: () -> Content) -> some View {
        RoundedRectangle(cornerRadius: diameter * 0.26)
            .fill(.white)
            .overlay {
                RoundedRectangle(cornerRadius: diameter * 0.26)
                    .strokeBorder(GardenPalette.ink.opacity(0.10), lineWidth: 1)
            }
            .overlay { content() }
            .frame(width: diameter, height: diameter)
    }

    private var outlookCalendar: some View {
        ZStack {
            RoundedRectangle(cornerRadius: diameter * 0.26)
                .fill(.white)
                .overlay {
                    RoundedRectangle(cornerRadius: diameter * 0.26)
                        .strokeBorder(GardenPalette.ink.opacity(0.10), lineWidth: 1)
                }
            OutlookMarkView()
                .frame(width: diameter * 0.74, height: diameter * 0.70)
        }
        .frame(width: diameter, height: diameter)
    }

    /// Apple Health's mark: a white tile with the pink-to-red heart.
    private var health: some View {
        ZStack {
            RoundedRectangle(cornerRadius: diameter * 0.26)
                .fill(.white)
                .overlay {
                    RoundedRectangle(cornerRadius: diameter * 0.26)
                        .strokeBorder(GardenPalette.ink.opacity(0.10), lineWidth: 1)
                }
            Image(systemName: "heart.fill")
                .font(.system(size: diameter * 0.52))
                .foregroundStyle(
                    LinearGradient(
                        colors: [Color(red: 0.98, green: 0.31, blue: 0.45), Color(red: 0.92, green: 0.10, blue: 0.24)],
                        startPoint: .topLeading,
                        endPoint: .bottomTrailing
                    )
                )
        }
        .frame(width: diameter, height: diameter)
    }

    /// Apple Calendar's mark: a white tile with a red header and today's date,
    /// which is what the real icon shows.
    private var calendar: some View {
        ZStack {
            RoundedRectangle(cornerRadius: diameter * 0.26)
                .fill(.white)
                .overlay {
                    RoundedRectangle(cornerRadius: diameter * 0.26)
                        .strokeBorder(GardenPalette.ink.opacity(0.10), lineWidth: 1)
                }
            VStack(spacing: 0) {
                Text(Self.weekday)
                    .font(.system(size: diameter * 0.20, weight: .semibold))
                    .foregroundStyle(Color(red: 0.98, green: 0.23, blue: 0.19))
                Text(Self.day)
                    .font(.system(size: diameter * 0.40, weight: .regular))
                    .foregroundStyle(GardenPalette.ink)
            }
        }
        .frame(width: diameter, height: diameter)
    }

    /// Read once per launch rather than per render: this is drawn inside a
    /// `body`, and formatting a date there would redo the work on every scroll
    /// tick for a value that changes at most once a day.
    private static let weekday = Date().formatted(.dateTime.weekday(.abbreviated)).uppercased()
    private static let day = Date().formatted(.dateTime.day())

    private var youtube: some View {
        ZStack {
            RoundedRectangle(cornerRadius: diameter * 0.28)
                .fill(Color(red: 1.0, green: 0.0, blue: 0.0))
                .frame(width: diameter, height: diameter * 0.72)
            PlayTriangle()
                .fill(.white)
                .frame(width: diameter * 0.22, height: diameter * 0.26)
        }
        .frame(width: diameter, height: diameter)
    }

    private var appleMusic: some View {
        ZStack {
            RoundedRectangle(cornerRadius: diameter * 0.26)
                .fill(
                    LinearGradient(
                        colors: [Color(red: 0.98, green: 0.31, blue: 0.45), Color(red: 0.98, green: 0.14, blue: 0.24)],
                        startPoint: .top,
                        endPoint: .bottom
                    )
                )
            Image(systemName: "music.note")
                .font(.system(size: diameter * 0.48, weight: .medium))
                .foregroundStyle(.white)
        }
        .frame(width: diameter, height: diameter)
    }

    /// Apple Podcasts' mark: the purple tile, which is the part anyone
    /// recognises at 26 points.
    ///
    /// Stylised like the others rather than reproduced — YouTube's is a red
    /// rounded rectangle and a white triangle, not the real wordmark. The glyph
    /// is `mic.fill` for the same reason `Modality.icon(forSource:)` uses it, so
    /// the badge on the plant and the mark in the bar agree; Apple's own
    /// concentric-arc figure has no SF Symbol equivalent and would read as mush
    /// at this size anyway.
    /// Apple Podcasts' mark: the broadcast figure inside three discs.
    ///
    /// **They are filled discs, not stroked rings**, and that was the error in
    /// the previous draft — two thin white circles on a flat tile, which read as
    /// one uniform purple square. A radial scan of the real icon, by fraction of
    /// the tile:
    ///
    ///     r 0.00–0.06   white                the figure
    ///     r 0.08–0.20   rgb(181,148,208)     inner disc, palest
    ///     r 0.216       rgb(233,198,255)     bright rim
    ///     r 0.24–0.33   rgb(157,111,197)     middle disc
    ///     r 0.353       rgb(203,154,245)     bright rim
    ///     r 0.37+       rgb(130,70,184)      the tile, darkest
    ///
    /// So each disc is paler than the one outside it, and the boundaries are
    /// bright rims rather than shadows. The tile itself also runs a vertical
    /// gradient — rgb(155,88,205) at the top to rgb(111,54,168) at the bottom —
    /// which is why a single flat purple looks nothing like it.
    private var applePodcasts: some View {
        ZStack {
            RoundedRectangle(cornerRadius: diameter * 0.26)
                .fill(
                    LinearGradient(
                        colors: [
                            Color(red: 0.608, green: 0.345, blue: 0.804),
                            Color(red: 0.435, green: 0.212, blue: 0.659),
                        ],
                        startPoint: .top,
                        endPoint: .bottom
                    )
                )

            // Middle disc, 0.71 across, with its brighter rim.
            Circle()
                .fill(Color(red: 0.616, green: 0.435, blue: 0.773))
                .overlay {
                    Circle().strokeBorder(
                        Color(red: 0.796, green: 0.604, blue: 0.961),
                        lineWidth: diameter * 0.022
                    )
                }
                .frame(width: diameter * 0.71, height: diameter * 0.71)

            // Inner disc, 0.43 across, paler again.
            Circle()
                .fill(Color(red: 0.710, green: 0.580, blue: 0.816))
                .overlay {
                    Circle().strokeBorder(
                        Color(red: 0.914, green: 0.776, blue: 1.000),
                        lineWidth: diameter * 0.020
                    )
                }
                .frame(width: diameter * 0.43, height: diameter * 0.43)

            // The head.
            Circle()
                .fill(.white)
                .frame(width: diameter * 0.17, height: diameter * 0.17)
                .offset(y: -diameter * 0.10)

            // The body: wide at the shoulders, tapering to a rounded point. A
            // capsule reads as a pill rather than a figure.
            PodcastBody()
                .fill(.white)
                .frame(width: diameter * 0.20, height: diameter * 0.30)
                .offset(y: diameter * 0.17)
        }
        .frame(width: diameter, height: diameter)
    }

    /// Beta only, and goes with the rest of Spotify — but a blank disc in the
    /// meantime is worse than twelve lines that get deleted together.
    private var spotify: some View {
        ZStack {
            Circle().fill(Color(red: 0.11, green: 0.73, blue: 0.33))
            Image(systemName: "waveform")
                .font(.system(size: diameter * 0.46, weight: .semibold))
                .foregroundStyle(.white)
        }
        .frame(width: diameter, height: diameter)
    }

    private var unknown: some View {
        Circle()
            .fill(GardenPalette.gold.opacity(0.12))
            .frame(width: diameter, height: diameter)
    }
}

private struct PlayTriangle: Shape {
    func path(in rect: CGRect) -> Path {
        var path = Path()
        path.move(to: CGPoint(x: rect.minX, y: rect.minY))
        path.addLine(to: CGPoint(x: rect.maxX, y: rect.midY))
        path.addLine(to: CGPoint(x: rect.minX, y: rect.maxY))
        path.closeSubpath()
        return path
    }
}

/// A branch already grown: what it was grown from, and the apps that fed it.
///
/// Slimmer than the prompt bar it replaces — it is a record, not an invitation,
/// and several of them stack up as the plant fills out.
struct ConnectedBar: View {
    let modality: Modality
    /// The apps of this modality that actually returned records. Both of music's
    /// can be connected, and then both marks show.
    let sources: [String]
    /// False while any distillation is running — the same guard the badges take.
    /// Two at once would have them writing over each other's records.
    var isEnabled: Bool = true
    /// Re-open this branch's picker, to distil it again or to add its second app.
    ///
    /// **A finished bar was the only part of this screen that did nothing.** The
    /// badge on the plant re-distils, the prompt card's button connects the next
    /// branch, and the bar naming a branch you have already connected — the most
    /// obvious thing to press when you want that branch again — was decoration.
    /// Music's two apps make it worse: somebody who connected Apple Music and
    /// later wants Spotify has the bar for exactly that in front of them.
    var onTap: () -> Void = {}

    func connectionLabel(accessory: String) -> some View {
        HStack(spacing: 10) {
            // **Every label takes the width of the widest one**, so the app
            // marks beside them form a column instead of landing wherever their
            // own text happens to end. Several of these stack up, and four marks
            // at four different x read as a mistake rather than as a list.
            //
            // A `ZStack` is the whole mechanism: it takes the size of its
            // largest child, so the column lands on "Lifestyle" — the longest of
            // the four — on its own. No measured constant, and it stays right if
            // a fifth modality arrives with a longer name.
            //
            // The alternative, a fixed `minWidth`, would be wrong at every text
            // size but the one it was measured at. This app mixes two font
            // systems and only one of them scales; hardcoding a width here is
            // exactly the class of thing the Dynamic Type axis of the layout
            // audit exists to catch.
            ZStack(alignment: .leading) {
                ForEach(Modality.allCases) { other in
                    Text("Connected to \(other.label)")
                        .hidden()
                        .accessibilityHidden(true)
                }
                Text("Connected to \(modality.label)")
            }
            .font(.system(size: 15, weight: .medium))
            .foregroundStyle(GardenPalette.ink)
            .lineLimit(1)
            // The sizing copies must not be squeezed by a narrow row, or the
            // column they define would move with whichever label is real.
            .fixedSize(horizontal: true, vertical: false)

            // **As many marks as fit, then "+N" — never wider than the row.**
            // With all eight media sources connected one `HStack` ran past the
            // screen and stretched the whole garden sideways, the same defect
            // Memories had. `ViewThatFits` tries every mark first, then one
            // fewer with a count, and keeps the first that fits.
            ViewThatFits(in: .horizontal) {
                ForEach(Array(stride(from: sources.count, through: 1, by: -1)), id: \.self) { shown in
                    marks(showing: shown)
                }
            }

            Spacer(minLength: 0)

            Image(systemName: accessory)
                .font(.system(size: 12, weight: .semibold))
                .foregroundStyle(GardenPalette.gold)
        }
        .padding(.horizontal, 18)
        .padding(.vertical, 10)
    }

    var body: some View {
        connectionLabel(accessory: "checkmark")
        .connectedBarSurface()
        // The whole bar, including the gap between the label and the marks: a
        // row that only answers on its text reads as unreliable rather than as
        // untappable.
        .contentShape(RoundedRectangle(cornerRadius: 18))
        // `onTapGesture` rather than a `Button`, for the reasons `BadgeTap`
        // gives: a button styles and animates its label, and the garden carries
        // a pull-up `DragGesture` during onboarding that a button's own
        // recogniser would compete for. A bar that swallowed the pull would
        // cost more than the shortcut is worth.
        .onTapGesture {
            guard isEnabled else { return }
            onTap()
        }
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isButton)
        .accessibilityLabel("Connected to \(modality.label)")
        .accessibilityHint("Opens the list of apps for this branch, to distil it again")
    }

    /// The first `shown` marks, with a count for the rest when any are left out.
    private func marks(showing shown: Int) -> some View {
        HStack(spacing: 6) {
            ForEach(sources.prefix(shown == sources.count ? shown : max(shown - 1, 1)), id: \.self) { source in
                AppMark(source: source)
                    .accessibilityLabel(Modality.displayName(forSource: source))
            }
            if shown < sources.count {
                Text("+\(sources.count - max(shown - 1, 1))")
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(GardenPalette.muted)
                    .fixedSize()
            }
        }
    }
}

extension View {
    func connectedBarSurface() -> some View {
        self
            .background(GardenPalette.connectedSurface, in: RoundedRectangle(cornerRadius: 18))
            .overlay {
                RoundedRectangle(cornerRadius: 18)
                    .strokeBorder(GardenPalette.connectedBorder, lineWidth: 1)
            }
    }
}

/// Makes a badge on the plant do what its row in the stack below does.
///
/// The badges were decoration — the only way to connect or re-distil a source
/// was the button in the prompt card, and the icon *for* that source, sitting
/// on the plant it grew, did nothing when pressed. Tapping the thing you mean
/// is the shorter route, and it is the one people try first.
///
/// `onTapGesture` rather than wrapping the badge in a `Button`, for two
/// reasons. A button styles and animates its label, which would fight the
/// badge's own bob and its arrival spring. And the garden carries a pull-up
/// `DragGesture` during onboarding — a tap gesture leaves drags alone, where a
/// button's own gesture recogniser competes for them, and a badge that
/// swallowed the pull would be a worse loss than a shortcut is a gain.
extension CGPoint {
    /// This point raised by the badges' shared bob.
    ///
    /// Named rather than written as `CGPoint(x:y:)` at each call site: the two
    /// badge groups have to lift by the same number, and a second copy of the
    /// arithmetic is a second thing to forget.
    func lifted(by amount: CGFloat) -> CGPoint {
        CGPoint(x: x, y: y + amount)
    }
}

struct BadgeTap: ViewModifier {
    let modality: Modality
    let isEnabled: Bool
    let action: () -> Void

    func body(content: Content) -> some View {
        content
            // The whole disc, not just the glyph and the ring: the badge is
            // mostly empty space and a tap that only lands on the note would
            // read as the icon being unreliable rather than untappable.
            .contentShape(Circle())
            .onTapGesture {
                guard isEnabled else { return }
                action()
            }
            .accessibilityAddTraits(.isButton)
            .accessibilityLabel("Connect \(modality.label)")
            .accessibilityHint("Opens the list of apps for this branch")
    }
}


/// The floating badge beside the shoot: the branch on offer next.
struct ModalityBadge: View {
    let modality: Modality

    /// How far round the rim this source has got: 0 before it is connected, the
    /// distillation's own progress while it runs, and 1 for good afterwards.
    /// Fed by the same value as the banner's bar, so the ring steps and waits in
    /// step with it rather than keeping its own time.
    var progress: Double = 0

    /// One size for every badge, whichever part of the plant it marks. They are
    /// a set — a row of sources the user is working through — and sizing each
    /// to the leaf beside it made them read as a hierarchy instead.
    ///
    /// **Passed in rather than fixed, and that is a bug fix.** It was a hard 48
    /// while every *position* around it — `cotyledonBadge`, `shootBadge`, the
    /// leaves, the branch strokes — scales with the garden square. The square is
    /// height-limited on every iPhone, so it is 127pt on an SE, 258pt on a 17
    /// Pro and 339pt on a Pro Max: a 2.7× range. A constant diameter across that
    /// made the badge 37.7% of the plant on the small phone against 14.2% on the
    /// big one, and on the SE the four badges overlapped each other and sat on
    /// the leaves. Measured, not guessed — the same pair of badges is 88pt apart
    /// on a 17 Pro and 43.5pt apart on an SE, against a 48pt badge.
    ///
    /// See `GrowProfileView.badgeDiameter(in:)` for the ratio and where it comes
    /// from.
    var diameter: CGFloat = 48

    /// Everything else the badge is made of follows the diameter, so one number
    /// scales the whole thing. These are the fractions the tuned 48pt badge had:
    /// a 3pt ring and a 6pt bob.
    private var ringWidth: CGFloat { diameter * (3.0 / 48.0) }

    /// One flat gold, not a gradient: any variation around the rim reads as a
    /// glint travelling as the badge bobs, which is the shimmer this is meant to
    /// be free of. Brighter and more saturated than `GardenPalette.gold`, which
    /// is a muted khaki — right for text on parchment, dull as a ring.
    /// Now `GardenPalette.badgeGold`, because the chat bubble uses the same
    /// gold and two copies of one colour drift apart the first time either moves.
    private static let ringGold = GardenPalette.badgeGold

    /// One full up-and-down, in seconds. Slow enough to be ambient: a bob you
    /// can time is a progress indicator, and nothing here is in progress.
    private static let bobPeriod: Double = 5.2

    /// **The badge draws itself and does not move itself.**
    ///
    /// The bob used to live here as an `.offset` inside a `TimelineView`, and
    /// that is precisely what put the coach mark's hole in the wrong place: the
    /// hole is cut from `anchorPreference`, which reports *layout* geometry,
    /// while `.offset` is a render-time transform that never moves layout. On a
    /// 74.9pt badge the bob is ±9.4pt against 3pt of clearance, so the badge
    /// spent most of its cycle outside its own spotlight — and the fix of the
    /// day, forcing the offset to zero while the clock was paused, was only
    /// correct because `isBadgeFloating` happened to be `tutorialStep == nil`.
    /// Nothing made that survive.
    ///
    /// `GrowProfileView` owns the clock now and adds `bobOffset` to
    /// `.position`'s `y`, which *is* layout — so the anchor carries it and the
    /// hole tracks the badge frame by frame, moving or frozen. Freezing became a
    /// decision about how it looks rather than a condition for being correct.
    var body: some View {
        badge
    }

    /// How far a badge is lifted at a given moment: **a sine of the wall clock,
    /// the same for every badge with no phase offset**, so they rise and fall
    /// together and read as one plant breathing.
    ///
    /// Staggering them was tried and is wrong. The argument for it was that the
    /// old per-badge `onAppear` repeats were never synchronised, so a shared
    /// clock would be a change in character; what it actually looked like was
    /// four things drifting independently, which reads as the badges being
    /// loose.
    ///
    /// A shared clock is also what keeps them together over a long session: the
    /// offset is computed from the date, not accumulated, so nothing drifts.
    /// Static because the caller applies it — see `body`.
    static func bobOffset(at date: Date, diameter: CGFloat) -> CGFloat {
        let turns = date.timeIntervalSinceReferenceDate / bobPeriod
        return -(diameter * (6.0 / 48.0)) * CGFloat(sin(turns * 2 * .pi))
    }

    private var badge: some View {
        Image(systemName: modality.systemImage)
            .font(.system(size: diameter * 0.32))
            .foregroundStyle(GardenPalette.gold)
            .frame(width: diameter, height: diameter)
            .background(GardenPalette.gold.opacity(0.07), in: Circle())
            .overlay {
                // The unfilled track: already there as the badge's edge, so the
                // ring has something to run along from the start.
                Circle().strokeBorder(GardenPalette.gold.opacity(0.35), lineWidth: 1)
            }
            .overlay { ring }
    }

    /// The gold arc along the badge's edge.
    private var ring: some View {
        Circle()
            .trim(from: 0, to: min(max(progress, 0), 1))
            .stroke(Self.ringGold, style: StrokeStyle(lineWidth: ringWidth, lineCap: .round))
            // `trim` starts at 3 o'clock; the rim fills from 12, clockwise.
            .rotationEffect(.degrees(-90))
            // Half the stroke would otherwise hang outside the badge.
            .padding(ringWidth / 2)
    }
}

/// Which app should feed this branch.
///
/// Shown for every modality, including the ones with a single app: three
/// buttons on the same screen should behave the same way, and naming the app
/// before a system permission sheet appears is the more honest order.
struct SourcePickerSheet: View {
    let modality: Modality
    @ObservedObject var viewModel: DistillViewModel
    /// Hands the chosen source back and closes; **it does not start the
    /// distillation itself.**
    ///
    /// It used to do both, in that order — distil, then dismiss — which put the
    /// system permission request in the air while this sheet was still on
    /// screen being torn down. For most sources that is merely untidy: an alert
    /// queues. For Apple Health it is a plausible cause of the failure two
    /// testers reported, because HealthKit does not draw its own sheet — it
    /// hosts a remote view from `com.apple.HealthPrivacyService`, which has to
    /// be *presented* over whatever is topmost, and what was topmost was a
    /// modal in mid-dismissal. HealthKit's answer to not being able to present
    /// is no refusal, no wait, and no sheet.
    ///
    /// `HealthKitDistiller.waitUntilActive` cannot cover this: it tests
    /// `applicationState`, which stays `.active` throughout a sheet dismissal.
    /// It can see the app being backgrounded and is blind to our own modal.
    var onChoose: (String) -> Void = { _ in }

    /// Only what this device can actually offer — see `SourceAvailability`,
    /// which hides the two Apple frameworks where they cannot work rather than
    /// hiding whatever app happens not to be installed.
    private var sources: [String] { SourceAvailability.sources(for: modality) }

    /// The line under a source's name. **None, by the owner's decision
    /// (2026-11-28: "remove all the caveat next to the pull up sheet for every
    /// connect app")** — including Health's, which was there because its
    /// system sheet keeps Allow disabled until a category is switched on and a
    /// tester read that as a frozen app. Kept as a function so a line can come
    /// back for one source without re-plumbing the row or the sheet's height.
    ///
    /// **Except Apple Health, which App Review requires** (Guideline 2.5.1,
    /// 2026-12-01): an app using HealthKit must say so in its interface, and
    /// with the line gone the row read only "Apple Health". Do not remove it.
    static func note(forSource source: String) -> String? {
        if let export = ActivityExportSource(rawValue: source), export != .netflix { return "Import a CSV" }
        return source == "health" ? "Uses HealthKit to read your workouts and activity" : nil
    }

    /// The height the sheet asks for: the header, plus a row each.
    ///
    /// Computed rather than fixed at 280, which was sized for music's two rows
    /// and left a single-app modality sitting in a half-empty sheet.
    var detentHeight: CGFloat {
        let rows = CGFloat(max(sources.count, 1)) * 56
        // Every row carrying a second line needs its own room — see
        // `note(forSource:)`. Counted rather than assumed because the detent is
        // a *fixed* height: a row that outgrows its 56 points is simply cropped,
        // and the cropped part would be the one sentence the row exists to add.
        // Derived from the sources actually shown, so a third note later cannot
        // silently overflow the way a hardcoded count would.
        let notes = CGFloat(sources.filter { Self.note(forSource: $0) != nil }.count) * 18
        // `privacyNotice`, which is drawn only when there are rows to grant.
        // Two lines' worth plus its top padding at the default text size — and
        // it is the *last* thing on the sheet, so an underestimate crops the one
        // line that names the privacy policy. See the note above about why this
        // is counted rather than assumed.
        let notice: CGFloat = sources.isEmpty ? 0 : 48
        return 116 + rows + notes + notice + (sources.isEmpty ? 12 : 0)
    }

    var body: some View {
        VStack(spacing: 0) {
            Text("Connect \(modality.label)")
                .font(.system(size: 18, weight: .semibold))
                .foregroundStyle(GardenPalette.ink)
                .padding(.top, 22)
                .padding(.bottom, 4)

            Text(subtitle)
                .font(.system(size: 14))
                .foregroundStyle(GardenPalette.muted)
                .multilineTextAlignment(.center)
                .padding(.horizontal, 32)
                .padding(.bottom, 18)

            if sources.isEmpty {
                emptyState
            } else {
                ForEach(sources, id: \.self) { source in
                    row(for: source)
                    Divider().padding(.leading, 62)
                }
                privacyNotice
            }

            Spacer(minLength: 0)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(GardenPalette.parchment)
        .preferredColorScheme(.light)
    }

    /// Says how many choices there are, because the answer changes the sentence:
    /// "either one" is nonsense above a single row.
    private var subtitle: String {
        if modality == .personality { return "Choose one app." }
        if sources.contains(where: { ActivityExportSource(rawValue: $0) != nil }) {
            return "Choose a source to connect or import."
        }
        switch sources.count {
        case 0 where !modality.plannedApps.isEmpty: return "Coming soon."
        case 0: return "Nothing here can be connected from this device."
        #if WRITTEN_CAMPUS_STUDENT
        case 1: return "Review what you’ll share before connecting."
        #else
        case 1: return "One tap, and the branch starts growing."
        #endif
        case 2: return "Either one grows the branch. Both grow it further."
        default: return "Any one grows the branch. Each more grows it further."
        }
    }

    /// One line under the rows, and the last thing on screen before a grant.
    ///
    /// **This is the sheet's notice, not a row's.** `note(forSource:)` above is
    /// deliberately reserved for a source whose *next screen* is a dead end —
    /// Podcasts' descriptive note was removed on exactly that principle — and
    /// reinstating a per-source explanation here would undo it. What this says
    /// is true of every row equally, so it belongs to the sheet.
    ///
    /// It exists because Google's OAuth verification requires in-product privacy
    /// notifications to be *prominently displayed*, and the only one this app
    /// had was on the sign-in screen, which somebody passed through weeks before
    /// they ever granted YouTube. This is the moment the notice is about.
    private var privacyNotice: some View {
        Group {
            #if WRITTEN_CAMPUS_STUDENT
            Text("Written saves your connected data privately. You’ll choose separately whether to send it to AWS for analysis. [Privacy Policy](https://written-stl.com/en-us/privacy/)")
            #elseif WRITTEN_INTERNAL_RECALL
            Text("Connected imports are stored privately for profile testing. [Privacy Policy](https://written-stl.com/en-us/privacy/)")
            #else
            Text("Read once, never in the background. [Privacy Policy](https://written-stl.com/en-us/privacy/)")
            #endif
        }
            .font(.system(size: 12))
            .foregroundStyle(GardenPalette.muted)
            .tint(GardenPalette.gold)
            .multilineTextAlignment(.center)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, 32)
            .padding(.top, 14)
    }

    /// Resolved at runtime rather than hard-coded, the same way
    /// `DashboardView.symbol(forSex:)` does it: a name that doesn't exist on
    /// the running OS draws *nothing*, silently, which is how this state first
    /// rendered with a hole where its icon should be.
    private static let emptySymbol: String = {
        ["iphone.slash", "app.dashed", "questionmark.app"]
            .first { UIImage(systemName: $0) != nil } ?? "exclamationmark.triangle"
    }()

    private var emptyState: some View {
        VStack(spacing: 6) {
            Image(systemName: Self.emptySymbol)
                .font(.system(size: 22))
                .foregroundStyle(GardenPalette.muted.opacity(0.7))

            Text(modality.plannedApps.isEmpty
                 ? "No apps available on this device"
                 : "\(modality.plannedApps.joined(separator: " and ")) are on the way.")
                .font(.system(size: 15))
                .foregroundStyle(GardenPalette.muted)
                .multilineTextAlignment(.center)
        }
        .padding(.horizontal, 32)
        .padding(.vertical, 18)
    }

    private func row(for source: String) -> some View {
        Button {
            onChoose(source)
        } label: {
            HStack(spacing: 12) {
                // `Modality.icon(forSource:)` rather than a local guess — it
                // already knows every source's mark, and the badges on the plant
                // draw from the same place, so an app looks the same everywhere.
                // **The same coloured mark the app wears once connected**
                // (owner, 2026-11-28): one picture of an app everywhere, rather
                // than a gold glyph here and its real mark after.
                AppMark(source: source, diameter: 28)

                VStack(alignment: .leading, spacing: 2) {
                    Text(Modality.displayName(forSource: source))
                        .font(.system(size: 17))
                        .foregroundStyle(GardenPalette.ink)

                    // **Two sources need a sentence before they are tapped, and
                    // for the same underlying reason**: what happens next is not
                    // what somebody would assume, and by the time it happens the
                    // app can no longer say anything.
                    //
                    // Health, because its sheet opens with every category off
                    // and keeps "Allow" *disabled* until one is turned on —
                    // verified on a clean sheet, not inferred. Tap it and
                    // nothing happens, which reads as a frozen app, and that is
                    // exactly how it was reported. Nothing can be drawn over
                    // that sheet, and no message afterwards reaches somebody who
                    // never got past it.
                    //
                    // Podcasts, because the media library only holds
                    // **downloaded** episodes. Somebody who streams everything
                    // connects it and gets nothing, and an empty result that was
                    // never explained is the failure this project keeps paying
                    // for. Said here, "nothing found" is a fact about their
                    // downloads rather than a mystery.
                    //
                    // Music and Calendar get nothing: a single yes/no alert with
                    // no switches and no precondition, so a note would be noise.
                    if let note = Self.note(forSource: source) {
                        Text(note)
                            .font(.system(size: 12))
                            .foregroundStyle(GardenPalette.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }

                Spacer()

                if modality == .personality, viewModel.personality?.provider.rawValue == source {
                    Image(systemName: "checkmark")
                        .foregroundStyle(GardenPalette.gold)
                        .accessibilityLabel("Connected")
                } else if let count = viewModel.status(for: source).count {
                    Text("\(count)")
                        .font(.system(size: 14))
                        .foregroundStyle(GardenPalette.muted)
                }

                Image(systemName: "chevron.right")
                    .font(.system(size: 13, weight: .semibold))
                    .foregroundStyle(GardenPalette.muted)
            }
            .padding(.horizontal, 22)
            .frame(height: 56)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }
}

#Preview {
    GrowProfileView(viewModel: DistillViewModel())
}

/// The body of Apple Podcasts' figure: wide at the shoulders, tapering to a
/// rounded point.
///
/// A `Capsule` reads as a pill and loses the taper that makes the glyph a
/// person rather than a microphone — which is the whole difference between this
/// mark and the `mic.fill` it replaced.
private struct PodcastBody: Shape {
    func path(in rect: CGRect) -> Path {
        let topRadius = rect.width / 2
        let bottomRadius = rect.width * 0.32
        var path = Path()
        path.addArc(
            center: CGPoint(x: rect.midX, y: rect.minY + topRadius),
            radius: topRadius,
            startAngle: .degrees(180), endAngle: .degrees(0), clockwise: false
        )
        path.addQuadCurve(
            to: CGPoint(x: rect.midX + bottomRadius, y: rect.maxY - bottomRadius),
            control: CGPoint(x: rect.maxX, y: rect.midY)
        )
        path.addArc(
            center: CGPoint(x: rect.midX, y: rect.maxY - bottomRadius),
            radius: bottomRadius,
            startAngle: .degrees(0), endAngle: .degrees(180), clockwise: false
        )
        path.addQuadCurve(
            to: CGPoint(x: rect.minX, y: rect.minY + topRadius),
            control: CGPoint(x: rect.minX, y: rect.midY)
        )
        path.closeSubpath()
        return path
    }
}

/// The body of Google Calendar's mark: two smooth-edged trapeziums meeting at
/// their narrow ends, so the sides curve gently inward at the waist.
///
/// Measured at 0.655 of the tile wide at its widest and 0.606 at the waist — a
/// 7% draw-in. Deeper than that and it reads as an hourglass rather than as the
/// slight fold the icon actually has.
private struct GoogleCalendarBody: Shape {
    func path(in rect: CGRect) -> Path {
        let w = rect.width, h = rect.height
        let r = w * 0.20                 // corner rounding
        let waist = w * 0.037            // half of the 7% draw-in
        var p = Path()
        p.move(to: CGPoint(x: r, y: 0))
        p.addLine(to: CGPoint(x: w - r, y: 0))
        p.addQuadCurve(to: CGPoint(x: w, y: r), control: CGPoint(x: w, y: 0))
        // Right side, curving in to the waist and back out.
        p.addQuadCurve(to: CGPoint(x: w, y: h - r), control: CGPoint(x: w - waist * 2, y: h / 2))
        p.addQuadCurve(to: CGPoint(x: w - r, y: h), control: CGPoint(x: w, y: h))
        p.addLine(to: CGPoint(x: r, y: h))
        p.addQuadCurve(to: CGPoint(x: 0, y: h - r), control: CGPoint(x: 0, y: h))
        p.addQuadCurve(to: CGPoint(x: 0, y: r), control: CGPoint(x: waist * 2, y: h / 2))
        p.addQuadCurve(to: CGPoint(x: r, y: 0), control: CGPoint(x: 0, y: 0))
        p.closeSubpath()
        return p
    }
}

/// The weaker-blue trapezium above it: narrow at the top, widening to the
/// bottom, where the body's own wide edge covers the join.
private struct GoogleCalendarCap: Shape {
    func path(in rect: CGRect) -> Path {
        let w = rect.width, h = rect.height
        // 0.502 against 0.655 at its widest — measured off the icon.
        let inset = w * (1 - 0.502 / 0.655) / 2
        let r = w * 0.16
        var p = Path()
        p.move(to: CGPoint(x: inset + r, y: 0))
        p.addLine(to: CGPoint(x: w - inset - r, y: 0))
        p.addQuadCurve(to: CGPoint(x: w - inset, y: r), control: CGPoint(x: w - inset, y: 0))
        p.addLine(to: CGPoint(x: w, y: h))
        p.addLine(to: CGPoint(x: 0, y: h))
        p.addLine(to: CGPoint(x: inset, y: r))
        p.addQuadCurve(to: CGPoint(x: inset + r, y: 0), control: CGPoint(x: inset, y: 0))
        p.closeSubpath()
        return p
    }
}

/// The Photos pinwheel: eight capsule petals at 45° steps, each reaching from
/// just off the centre outward, translucent and multiplied so the overlaps
/// darken as they do in the icon. Colours sampled off the icon, clockwise from
/// the top.
struct PhotosPinwheel: View {
    private static let petals: [Color] = [
        Color(red: 0.95, green: 0.70, blue: 0.36),  // orange
        Color(red: 0.77, green: 0.80, blue: 0.33),  // yellow-green
        Color(red: 0.60, green: 0.76, blue: 0.36),  // green
        Color(red: 0.29, green: 0.66, blue: 0.76),  // teal
        Color(red: 0.47, green: 0.70, blue: 0.94),  // blue
        Color(red: 0.68, green: 0.44, blue: 0.78),  // purple
        Color(red: 0.91, green: 0.58, blue: 0.69),  // pink
        Color(red: 0.93, green: 0.38, blue: 0.37),  // red
    ]

    var body: some View {
        GeometryReader { geometry in
            let side = min(geometry.size.width, geometry.size.height)
            ZStack {
                ForEach(0..<8, id: \.self) { index in
                    Capsule()
                        .fill(Self.petals[index].opacity(0.88))
                        .frame(width: side * 0.30, height: side * 0.47)
                        .offset(y: -side * 0.245)
                        .rotationEffect(.degrees(Double(index) * 45))
                        .blendMode(.multiply)
                }
            }
            .compositingGroup()
            .frame(width: geometry.size.width, height: geometry.size.height)
        }
    }
}

/// Netflix's ribbon N, measured off the logo (825 × 1470): two uprights in the
/// darker red, the diagonal in the bright red over them, and the thin shadow
/// where the diagonal leaves each upright.
struct NetflixMark: View {
    var body: some View {
        Canvas { context, size in
            let w = size.width, h = size.height
            let bar = w * 0.355
            let dark = Color(red: 0.69, green: 0.02, blue: 0.06)
            let shade = Color(red: 0.59, green: 0.01, blue: 0.05)
            let bright = Color(red: 0.90, green: 0.04, blue: 0.08)
            func poly(_ points: [CGPoint]) -> Path {
                var p = Path(); p.addLines(points); p.closeSubpath(); return p
            }
            // Uprights, the right one ending a touch lower, as drawn.
            context.fill(poly([.init(x: 0, y: 0), .init(x: bar, y: 0), .init(x: bar, y: h * 0.985),
                               .init(x: 0, y: h)]), with: .color(dark))
            context.fill(poly([.init(x: w - bar, y: 0), .init(x: w, y: 0), .init(x: w, y: h),
                               .init(x: w - bar, y: h * 0.985)]), with: .color(dark))
            // The shadows the diagonal casts on each upright.
            context.fill(poly([.init(x: 0, y: 0), .init(x: bar, y: h * 0.62), .init(x: bar, y: h * 0.70)]),
                         with: .color(shade))
            context.fill(poly([.init(x: w - bar, y: h * 0.30), .init(x: w - bar, y: h * 0.38), .init(x: w, y: h)]),
                         with: .color(shade))
            // The diagonal ribbon, top-left to bottom-right.
            context.fill(poly([.init(x: 0, y: 0), .init(x: bar, y: 0), .init(x: w, y: h),
                               .init(x: w - bar, y: h * 0.985)]), with: .color(bright))
        }
    }
}

/// Crunchyroll's mark, measured off the logo (≈ 400 × 380): an orange ring
/// opening at the upper right, a disc set inside it toward the lower right,
/// and the white eye at the disc's upper right.
struct CrunchyrollMark: View {
    var body: some View {
        Canvas { context, size in
            let s = min(size.width, size.height)
            let orange = Color(red: 0.96, green: 0.55, blue: 0.13)
            func circle(_ x: CGFloat, _ y: CGFloat, _ r: CGFloat) -> Path {
                Path(ellipseIn: CGRect(x: (x - r) * s, y: (y - r) * s, width: 2 * r * s, height: 2 * r * s))
            }
            // In units of the mark's side, origin top-left.
            context.fill(circle(0.49, 0.50, 0.49), with: .color(orange))
            // The gap reaches past the ring's edge at the upper right, which is
            // what opens the C.
            // Cut out, not painted white, so whatever is behind shows through.
            context.blendMode = .clear
            context.fill(circle(0.60, 0.52, 0.43), with: .color(.black))
            context.blendMode = .normal
            context.fill(circle(0.60, 0.59, 0.345), with: .color(orange))
            context.blendMode = .clear
            context.fill(circle(0.78, 0.41, 0.135), with: .color(.black))
        }
    }
}
