import SwiftUI
import UIKit

/// Where the garden leads: what the distillation actually found.
///
/// Laid out like the iOS Weather app, which is the reference for this screen —
/// a big bold title, two thin summary rows under it, then titled cards, each
/// labelled with a small icon beside its name. The palette stays Written's own
/// parchment and ink; only the structure is borrowed.
///
/// Hometown comes from the signed-in owner's private Biographics record.
/// Pilot Memories come from that owner's current claim review.
struct DashboardView: View {
    @ObservedObject var viewModel: DistillViewModel

    /// Observed, not read statically. The name lives on the auth object rather
    /// than in the distillation, and a static `SupabaseAuth.shared.firstName`
    /// renders once and never again — so correcting it would have left the row
    /// showing the old name until the screen was rebuilt.
    @ObservedObject private var auth = SupabaseAuth.shared

    /// The six profile photographs. Bound from `RootView`, which owns them —
    /// the page that collects them runs before this screen exists.
    @Binding var photos: [PickedMedia?]
    var onBack: () -> Void = {}
    /// "Confirm" — `HomeView` slides this screen away to the profile previews.
    var onConfirm: () -> Void = {}
    /// Drops the session and everything this device remembers about the account.
    var onSignOut: () -> Void = {}

    /// Which half of the app this is, which decides what the page offers as a
    /// way *out* of it.
    ///
    /// Onboarding: no signing out and no deleting the account. Someone half way
    /// through setting up has not seen what any of it is for yet, and offering
    /// to destroy it beside the button that carries on is an invitation to end
    /// the thing by accident. Both stay reachable afterwards, where the account
    /// is a thing that exists rather than one being made.
    ///
    /// Regular use: no "Garden". The tab bar is the way back to it, and a second
    /// route in the corner is chrome for something already handled — during
    /// onboarding there is no bar, so it is the only way back and it stays.
    var isOnboarding = false
    /// Whether this tab is the one being looked at.
    ///
    /// Returning scrolls to the top and refreshes the owner's Memories.
    var isVisible = true

    @State private var isShowingSettings = false
    @State private var isShowingBookmarks = false

    /// How far the content has scrolled, negative as it rises. Drives the
    /// header's collapse.
    @State private var scrollOffset: CGFloat = 0

    /// Which biographics row is being corrected, if any.
    @State private var editor: BiographicsEditor?
    @StateObject private var hometown = HometownStore()
    @Environment(\.scenePhase) private var scenePhase
    @ObservedObject private var network = Reachability.shared
    @State private var hometownRetry = 0

    private struct HometownRefresh: Equatable {
        let owner: String
        let analysis: PersonalityAnalysis?
        let retry: Int
    }

    private var memoryOwner: String? {
        guard let owner = auth.userID, owner == AccountScope.current, !viewModel.isDisconnectingAll
        else { return nil }
        return owner
    }

    private var hometownRefresh: HometownRefresh? {
        // The private hometown read needs only the signed-in account. Restoring
        // a large library can take many pages and never writes this field.
        guard let owner = memoryOwner, isVisible, scenePhase == .active, network.isOnline,
              editor != .hometown else { return nil }
        return HometownRefresh(owner: owner, analysis: viewModel.personality, retry: hometownRetry)
    }

    /// The header's width, measured, so the icon rows and the height they
    /// need are known before they are drawn.
    @State private var headerWidth: CGFloat = 390

    var body: some View {
        ZStack(alignment: .top) {
            GardenPalette.parchment.ignoresSafeArea()

            ScrollViewReader { proxy in
                ScrollView(showsIndicators: false) {
                  VStack(spacing: 0) {
                    // **Above the header padding, deliberately.** Anchoring to
                    // the first section instead would scroll that section's top
                    // to the viewport's top — which is the *collapsed* position,
                    // with the photographs tucked under the pinned header. This
                    // sits before the padding, so "top" means offset zero.
                    Color.clear.frame(height: 0).id("top")

                    VStack(spacing: 14) {
                        #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
                        if let owner = memoryOwner, let analysis = viewModel.personality {
                            ClaimReviewView(owner: owner, importID: analysis.importID,
                                            canReview: analysis.canReview(owner: owner, tree: viewModel.treeState),
                                            isVisible: isVisible)
                                .id(viewModel.questionRevision)
                                .id(owner + analysis.importID.uuidString)
                        } else if isVisible {
                            Text("Your Memories will appear here after analysis.")
                                .foregroundStyle(GardenPalette.muted)
                                .frame(maxWidth: .infinity)
                        }
                        #endif
                        #if WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS
                        // A source can be corrected before Personality. Keep these
                        // separate from the current import and its searchable claims.
                        if let owner = memoryOwner, isVisible, scenePhase != .background {
                            CampusCorrectionsCard(owner: owner)
                                .id(owner)
                        }
                        #endif
                        photosSection
                            .id("photos")
                        identitySection
                            .id("biographics")
                        // Straight after the biographics, because it is one:
                        // the sliders say how to approach this person, which
                        // belongs beside their age and where they are rather
                        // than down among what their phone observed about them.
                        communicationSection
                            .id("communication")
                        // The readings, which are not terms — a chronotype has
                        // no entry behind it to agree with.
                        lifestyleSection
                            .id("lifestyle")
                        // **Onboarding only**, like the "Garden" button in the
                        // header and for the same reason. Confirm means "I am
                        // done building this, show me who I will see" — it is a
                        // step in a line that has one way forward. In regular
                        // use there is nothing to confirm: the page is a record
                        // you visit, the profile preview it led to is reachable
                        // from the tab bar, and a button that finishes something
                        // already finished is chrome.
                        // **Nothing follows it in regular use.** Sign out,
                        // Delete account and Disconnect all are all in
                        // Settings: they are account actions rather than
                        // things about this page, and the cog is where
                        // somebody looks for them.
                        //
                        // The YouTube pair went with them, replaced by
                        // *Disconnect all*, which does what they did and more.
                        // The Developer Policies' 7-day deadlines for a
                        // deletion request and an in-client revocation are
                        // still met — they require the user to have a way, not
                        // a per-source one.
                        if isOnboarding {
                            confirmButton
                                .padding(.top, 8)
                        }
                    }
                    .padding(.horizontal, 20)
                    // Clear of the pinned header at its tallest; the content
                    // slides *under* it from there, as in the reference.
                    .padding(.top, Self.expandedHeaderHeight + extraIconRowsHeight)
                    // **And clear of the tab bar at the bottom.** The bar
                    // overlays and never insets — that rule is why the garden's
                    // plant stays where it is — so every page that scrolls has
                    // to keep `MainTabBar.overlayHeight` free at its own
                    // bottom edge. Chat, Explore and the admirers list all do;
                    // Memories was the one that did not, and its last section
                    // sat under the bar.
                    //
                    // Derived rather than a round number near it: hardcoding 86
                    // once reserved 22 points more than the bar occupies, which
                    // on the garden was empty parchment the connected rows
                    // could have had.
                    //
                    // Not added during onboarding, where there is no bar — the
                    // whole point of that half of the app is that it has one way
                    // forward and no tabs to reach.
                    .padding(.bottom, isOnboarding ? 36 : 36 + MainTabBar.overlayHeight)
                  }
                }
                // How far the content has travelled, which is what the header
                // collapses against.
                .trackingScrollOffset { scrollOffset = $0 }
                // **Back to the top every time this tab is returned to.**
                // `AppShell` keeps all four tabs mounted, so a scroll position
                // survives leaving and coming back — somebody who scrolled to
                // their podcasts, went to Chat and returned found the page
                // where they left it rather than where it starts, and the
                // header collapsed with no obvious way to see the title again.
                //
                // Not animated: it is not a movement anybody watched happen,
                // and animating it would draw the eye to a scroll the user did
                // not perform.
                //
                // **Outside `#if DEBUG`, which is where it spent its whole
                // life.** It sat between two `-scroll` and `-bio` helpers
                // inside that block, so it worked every time it was tested —
                // from Xcode, in Debug — and shipped in no archive at all. A
                // conditional that compiles out a *feature* along with the
                // scaffolding around it is invisible until somebody installs a
                // Release build, which is exactly how it was found.
                .onChange(of: isVisible) { visible in
                    guard visible else { return }
                    proxy.scrollTo("top", anchor: .top)
                }
#if DEBUG
                // `-bio education`; see `DebugLaunch`. The rows only open to a
                // tap, which `simctl` cannot send.
                .onAppear {
                    guard let target = DebugLaunch.biographicsTarget ?? DebugLaunch.editTarget,
                          DebugLaunch.firesOnce("bio") else { return }
                    Task {
                        try? await Task.sleep(nanoseconds: 2_000_000_000)
                        switch target {
                        case "name": withAnimation { editor = .name }
                        case "birthday": withAnimation { editor = .birthday }
                        case "gender": withAnimation { editor = .gender }
                        case "place": withAnimation { editor = .place }
                        case "hometown" where hometown.canEdit: withAnimation { editor = .hometown }
                        case "education": withAnimation { editor = .education }
                        case "occupation": withAnimation { editor = .occupation }
                        default: break
                        }
                    }
                }
                // `-scroll media`; see `DebugLaunch`.
                .onAppear {
                    guard let target = DebugLaunch.scrollTarget, DebugLaunch.firesOnce("scroll") else { return }
                    Task {
                        // This view is built with `HomeView`, long before the
                        // garden slides away, so it appears while the dashboard
                        // is still off screen. A single scroll is a race the
                        // screenshot loses about half the time — whether it is
                        // too early or too late depends on the run. Scrolling is
                        // idempotent, so ask a few times across the window
                        // instead of guessing one moment.
                        for delay in [0.4, 1.6, 2.6, 3.6] {
                            try? await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000))
                            proxy.scrollTo(target, anchor: .top)
                        }
                    }
                }
#endif
            }

            // Over the scrolling content, on its own parchment: without it the
            // title slides under the status bar and the only way back goes with it.
            VStack(spacing: 0) {
                topBar
                header
            }
            .background(GardenPalette.parchment)
            .background(GeometryReader { geo in
                Color.clear
                    .onAppear { headerWidth = geo.size.width }
                    .onChange(of: geo.size.width) { headerWidth = $0 }
            })
        }
        .overlay { biographicsSheet }
        .onChange(of: memoryOwner) { owner in
            if editor == .hometown { closeEditor() }
            if hometown.owner != owner { hometown.reset() }
        }
        .task(id: hometownRefresh) {
            if let refresh = hometownRefresh { await hometown.refresh(owner: refresh.owner) }
        }
        // Full screen rather than a sheet: settings is a place, not a decision,
        // and the sub-pages need a navigation stack of their own. The cross
        // inside dismisses the whole cover from any depth.
        .fullScreenCover(isPresented: $isShowingSettings) {
            SettingsView(
                viewModel: viewModel,
                onClose: { isShowingSettings = false },
                onSignOut: onSignOut
            )
        }
        // A cover rather than a tab, matching Settings. Bookmarks is somewhere
        // you go and come back from, not a fifth place to be — and the tab bar
        // has no room for it without demoting something that is.
        .fullScreenCover(isPresented: $isShowingBookmarks) {
            BookmarksView(
                viewModel: viewModel,
                onClose: { isShowingBookmarks = false }
            )
        }
#if DEBUG
        .onAppear {
            // `-settings 1`, and once only: `firesOnce` is what stops the page
            // reopening every time this view reappears behind it.
            if DebugLaunch.opensSettings, !isOnboarding, DebugLaunch.firesOnce("settings") {
                isShowingSettings = true
            }
        }
#endif
        .preferredColorScheme(.light)
        // **The location fix is asked for by `DashboardTab`, not here.** This
        // was a `.task` on this view, and `AppShell` mounts every tab at launch
        // — so the district row's permission alert appeared over the *garden*,
        // seconds into a first run, from a screen the user had never opened.
        //
        // Which is worse than merely startling. A system alert owns the screen
        // while it is up, and HealthKit draws its own sheet by launching another
        // process and hosting a view from it: asked to present underneath this
        // one, it cannot, and gives up with "Authorization session timed out" —
        // no sheet, no refusal, nothing to react to. Connecting Apple Health as
        // a first-time user failed for exactly this reason.
        //
        // See `DashboardTab.isVisible`, which is the flag that already knows
        // whether this screen is the one being looked at.
    }

    /// Signs off on what was collected. The editing above is the reason this
    /// exists: having been given the chance to strike things off, the user says
    /// when the picture is right.
    private var confirmButton: some View {
        // Styled as the garden's "Dashboard" button is: the two are the same
        // kind of thing — the way on from a screen you have finished with — and
        // they should look it.
        Button(action: onConfirm) {
            Text("Confirm")
        }
        .buttonStyle(
            PressShrinkButtonStyle(
                fill: GardenPalette.card,
                foreground: GardenPalette.ink,
                border: GardenPalette.gold.opacity(0.35),
                expands: false,
                font: .system(size: 16, weight: .semibold),
                horizontalPadding: 26,
                minHeight: 48
            )
        )
        .frame(maxWidth: .infinity)
    }

    // MARK: - Collapse

    /// What the content is inset by: the header at full height — 44 for the back
    /// bar, ~56 for the title, 76 for the summary, and the gaps. Fixed rather
    /// than measured, so the content never re-lays-out as the header shrinks;
    /// it simply slides underneath, which is what the reference does.
    private static let expandedHeaderHeight: CGFloat = 206

    /// How far the summary has to travel to be fully collapsed. Short enough
    /// that a flick finishes it, long enough not to snap.
    private static let collapseDistance: CGFloat = 90

    /// 0 at rest, 1 fully collapsed. Rubber-band overscroll reads negative and
    /// clamps to 0 rather than growing the header past its full size.
    private var collapse: CGFloat {
        min(max(scrollOffset / Self.collapseDistance, 0), 1)
    }

    // MARK: - Editing one entry
    // MARK: - Header

    /// The way back, pinned. The page arrived by sliding up, so dragging it back
    /// down is the gesture people reach for first — the button is for everyone
    /// who doesn't.
    private var topBar: some View {
        HStack {
            // Onboarding only. In regular use the tab bar is the way back to
            // the garden, and a second route in the corner is chrome for
            // something already handled.
            if isOnboarding {
                Button(action: onBack) {
                    HStack(spacing: 5) {
                        Image(systemName: "chevron.down")
                            .font(.system(size: 13, weight: .semibold))
                        Text("Garden")
                            .font(.system(size: 15, weight: .medium))
                    }
                    .foregroundStyle(GardenPalette.muted)
                    // A 44pt-tall target, not just the glyphs.
                    .padding(.horizontal, 16)
                    .frame(height: 44)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Back to the garden")
            }

            Spacer(minLength: 0)

        }
        // Reserve the same space when the onboarding Garden button is hidden.
        //
        // Nothing below moves either way: the scrolling content is padded by
        // `expandedHeaderHeight`, a constant, so the biographics sit where they
        // always did.
        .frame(height: 44)
        .padding(.horizontal, 4)
        .background(GardenPalette.parchment)
        // Onboarding only, and for the same reason the button is: pulling down
        // to go back needs somewhere to go back *to*, and in regular use the
        // garden is a tab rather than a layer underneath.
        .gesture(
            DragGesture(minimumDistance: 20)
                .onEnded { drag in
                    guard isOnboarding else { return }
                    if drag.translation.height > 40 { onBack() }
                }
        )
    }

    /// Bookmarks and Settings, overlaid on the title's trailing edge.
    ///
    /// **Its own property rather than inline in the overlay**, and that is not
    /// only tidiness: two buttons inside an `if` inside an `.overlay` on a
    /// modified `Text`, in a view this size, is where the type checker stops
    /// being able to infer the body in reasonable time. Extracting it gives the
    /// compiler a named return type to work against.
    ///
    /// Hidden during onboarding, with sign-out and delete: a settings page
    /// there is a fifth exit from a sequence whose whole point is that it has
    /// one. Bookmarks is hidden for that reason and a second — nothing is saved
    /// yet, so it could only ever be an empty room.
    ///
    /// **Does not fade with the collapse.** It used to, on the reasoning that it
    /// would otherwise sit over the summary line — but the header is pinned and
    /// the content scrolls under it, so these hold their place at every collapse
    /// value and nothing is behind them. What fading actually did was take the
    /// only route to Settings away from anybody who had scrolled, which is most
    /// people by the time they want it.
    @ViewBuilder
    private var headerControls: some View {
        if !isOnboarding {
            HStack(spacing: 0) {
                // **Inboard of the cog, and the order is not arbitrary.**
                // Settings is the last thing on every bar in every app; anything
                // added beside it goes inboard, or the one control people find
                // by muscle memory moves.
                Button { isShowingBookmarks = true } label: {
                    Image(systemName: "bookmark")
                        .font(.system(size: 18))
                        .foregroundStyle(GardenPalette.muted)
                        .frame(width: 40, height: 44)
                }
                .accessibilityLabel("Bookmarks")

                Button { isShowingSettings = true } label: {
                    Image(systemName: "gearshape")
                        .font(.system(size: 19))
                        .foregroundStyle(GardenPalette.muted)
                        .frame(width: 44, height: 44)
                }
                .accessibilityLabel("Settings")
            }
        }
    }

    /// Title, then the apps this profile was distilled from, then when.
    ///
    /// The title holds its size and place at any scroll position — as
    /// "Cupertino" does in the reference — and only the summary beneath it
    /// collapses: the big icon row and the date fold into one small line. The
    /// header shrinks but never leaves, so there is always something naming the
    /// screen.
    ///
    /// `headerControls` is an *overlay* on the title rather than a row beside
    /// it. "Memories" is centred and has to stay centred — putting the two in an
    /// `HStack` moves the title left by half the controls' width, which is
    /// visible against the collapsed header's own centring and would need a
    /// matching spacer on the other side to undo.
    private var header: some View {
        VStack(spacing: 14) {
            Text("Memories")
                .font(BrandFont.title(44))
                .foregroundStyle(GardenPalette.ink)
                .frame(maxWidth: .infinity)
                .overlay(alignment: .trailing) { headerControls }

            // Cross-faded rather than re-laid-out: interpolating one stack's
            // spacing and icon size fights the layout system every frame, and
            // the two states want different arrangements anyway.
            ZStack {
                expandedSummary.opacity(Double(1 - min(collapse * 1.6, 1)))
                collapsedSummary.opacity(Double(max(collapse * 1.6 - 0.6, 0)))
            }
            .frame(height: 76 + extraIconRowsHeight - (52 + extraIconRowsHeight) * collapse)
        }
        .frame(maxWidth: .infinity)
        .padding(.bottom, 14)
    }

    private var expandedSummary: some View {
        VStack(spacing: 14) {
            if !connectedSources.isEmpty {
                // **Wraps, never widens.** One `HStack` ran past both edges
                // once enough sources were connected, stretching the page;
                // the extra rows add their height to the header and to the
                // content's inset (`extraIconRowsHeight`).
                // **A centred grid** (owner, 2026-11-29): the block is exactly
                // one full row wide (7 marks on a Pro Max) and centred, so full
                // rows sit in the middle and the last row wraps beneath them
                // from the block's left edge, as a grid does. Fewer marks than a
                // row make the block narrower, so a single row is centred too.
                FlowLayout(spacing: Self.iconSpacing) {
                    ForEach(connectedSources, id: \.self) { source in
                        AppMark(source: source, diameter: Self.iconDiameter)
                            .accessibilityLabel(Modality.displayName(forSource: source))
                    }
                }
                .frame(width: iconBlockWidth)
                .frame(maxWidth: .infinity)
            }

            Text(lastReadLine)
                .font(.system(size: 15))
                .foregroundStyle(GardenPalette.muted.opacity(0.75))
        }
    }

    /// The same two facts on one line, the way the reference folds a
    /// temperature and a condition together.
    private var collapsedSummary: some View {
        HStack(spacing: 8) {
            // One line however many are connected: as many as fit beside the
            // date, then a count.
            let shown = collapsedIconCount
            ForEach(connectedSources.prefix(shown), id: \.self) { source in
                AppMark(source: source, diameter: 20)
                    .accessibilityLabel(Modality.displayName(forSource: source))
            }
            if connectedSources.count > shown {
                Text("+\(connectedSources.count - shown)")
                    .font(.system(size: 13, weight: .medium))
                    .foregroundStyle(GardenPalette.muted.opacity(0.75))
            }

            if !connectedSources.isEmpty {
                Text("|").foregroundStyle(GardenPalette.muted.opacity(0.5))
            }

            Text(lastReadLine)
                .font(.system(size: 14))
                .foregroundStyle(GardenPalette.muted.opacity(0.75))
        }
    }

    private static let iconDiameter: CGFloat = 42
    private static let iconSpacing: CGFloat = 12
    private static let iconSideInset: CGFloat = 20

    /// Marks a full row holds at this width.
    private var iconsPerRow: Int {
        let width = max(headerWidth - Self.iconSideInset * 2, Self.iconDiameter)
        return max(1, Int((width + Self.iconSpacing) / (Self.iconDiameter + Self.iconSpacing)))
    }

    /// One full row's width — or the marks' own width when they fit in one.
    private var iconBlockWidth: CGFloat {
        let n = CGFloat(min(iconsPerRow, max(connectedSources.count, 1)))
        return n * Self.iconDiameter + (n - 1) * Self.iconSpacing
    }

    /// How many rows the expanded icons wrap to at this width.
    private var iconRows: Int {
        let width = max(headerWidth - Self.iconSideInset * 2, Self.iconDiameter)
        let perRow = max(1, Int((width + Self.iconSpacing) / (Self.iconDiameter + Self.iconSpacing)))
        return max(1, (connectedSources.count + perRow - 1) / perRow)
    }

    /// The height the rows past the first add — to the header, and to the
    /// content's inset so nothing starts underneath it.
    private var extraIconRowsHeight: CGFloat {
        CGFloat(iconRows - 1) * (Self.iconDiameter + Self.iconSpacing)
    }

    /// Icons that fit on the collapsed line beside the date and a "+N".
    private var collapsedIconCount: Int {
        let available = headerWidth - 40 - 170 - 36
        let fit = max(1, Int(available / 28))
        return connectedSources.count <= fit ? connectedSources.count : max(1, fit - 1)
    }

    private var connectedSources: [String] {
        Modality.allCases.flatMap { viewModel.connectedSources(for: $0) }
    }

    private var lastReadLine: String {
        guard let last = viewModel.lastCollectedAt else { return "Nothing distilled yet" }
        return "Last read: \(last.formatted(.dateTime.day().month(.abbreviated).year()))"
    }

    // MARK: - Photos

    /// The six profile photographs, editable here the same way they were
    /// collected.
    ///
    /// The grid is `PhotoGrid`, the same view the photo page uses rather than a
    /// second one that looks like it — so picking, framing, the video branch and
    /// the 4:5 slot ratio all behave identically, and a change to any of them
    /// lands in both places at once.
    ///
    /// Three across rather than two: this is a card on a page of cards, not a
    /// page of its own, and at two the slots were taller than everything around
    /// them. The prompts are dropped for the same reason — by the time someone
    /// is on this screen the grid needs no explaining, and six lines of
    /// instruction would be the loudest thing on the page.
    private var photosSection: some View {
        card {
            cardLabel("PHOTOS", icon: "photo.on.rectangle")
            Divider().overlay(GardenPalette.ink.opacity(0.08))

            // **Recorded here, sent on the way out.** Onboarding waits for
            // Continue; this page has no such button, so the departure is the
            // button — see `AppShell`, which flushes on leaving the tab, on the
            // app going away, and before signing out. Staging rather than
            // sending means swapping a picture three times costs one upload.
            PhotoGrid(
                media: $photos,
                columns: 3,
                cornerRadius: 16,
                onEdit: { position, media in
                    viewModel.stagePhoto(media, at: position)
                }
            )
            .padding(.top, 12)
        }
    }


    // MARK: - Identity

    /// The hometown is independent of where the person wants to date.
    @ViewBuilder
    private var identitySection: some View {
        let identity = viewModel.identity
        // Always drawn, including when all three are unknown.
        //
        // It used to hide itself on an empty identity, and every row hid itself
        // individually too — which made these three facts unreachable for the
        // people most likely to need them. Health only carries a date of birth
        // and a sex if the user filled them in years ago, location is a separate
        // permission again, and the editors that let someone simply *type* the
        // answers could only be opened by tapping a row that existed only once
        // an answer was already there. Empty meant permanently empty.
        card {
            cardLabel("BIOGRAPHICS", icon: "person")
            Divider().overlay(GardenPalette.ink.opacity(0.08))

            VStack(spacing: 0) {
                // A button rather than `onTapGesture`: the page carries a
                // simultaneous tap recogniser for dismissing entry edits, and a
                // bare tap gesture has to compete with it. A button's hit
                // handling doesn't.
                Button { withAnimation(.easeOut(duration: 0.18)) { editor = .name } } label: {
                    identityRow(
                        icon: "person.text.rectangle",
                        text: auth.firstName ?? "Add your name",
                        isPlaceholder: auth.firstName == nil
                    )
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)

                identityDivider

                Button { withAnimation(.easeOut(duration: 0.18)) { editor = .birthday } } label: {
                    identityRow(
                        icon: "birthday.cake",
                        text: identity.age.map { "\($0)" } ?? "Add your age",
                        isPlaceholder: identity.age == nil
                    )
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)

                identityDivider

                Button { withAnimation(.easeOut(duration: 0.18)) { editor = .gender } } label: {
                    identityRow(
                        icon: identity.sex.map(Self.symbol(forSex:)) ?? "person.fill",
                        text: identity.sex ?? "Add your gender",
                        isPlaceholder: identity.sex == nil
                    )
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)

                identityDivider

                #if !WRITTEN_CAMPUS_STUDENT
                Button { withAnimation(.easeOut(duration: 0.18)) { editor = .place } } label: {
                    identityRow(
                        icon: "mappin.and.ellipse",
                        text: identity.place ?? "Set your location",
                        isPlaceholder: identity.place == nil
                    )
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)

                identityDivider

                #endif
                hometownRow

                identityDivider

                Button { withAnimation(.easeOut(duration: 0.18)) { editor = .education } } label: {
                    identityRow(
                        icon: "graduationcap.fill",
                        text: identity.education ?? "Add where you studied",
                        isPlaceholder: identity.education == nil
                    )
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)

                identityDivider

                Button { withAnimation(.easeOut(duration: 0.18)) { editor = .occupation } } label: {
                    identityRow(
                        icon: "briefcase.fill",
                        text: identity.occupation ?? "Add your occupation",
                        isPlaceholder: identity.occupation == nil
                    )
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)

                identityDivider

                // Last of the rows, because it is the only one somebody writes
                // rather than answers — and the only one that goes nowhere
                // except a match's dynamic profile.
                Button { withAnimation(.easeOut(duration: 0.18)) { editor = .bio } } label: {
                    identityRow(
                        icon: "quote.bubble.fill",
                        text: identity.bio ?? "Add your bio",
                        isPlaceholder: identity.bio == nil
                    )
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
            .padding(.top, 6)
        }
    }


    private var hometownRow: some View {
        let owner = memoryOwner
        let value = owner == hometown.owner ? hometown.value : nil
        let online = owner != nil && network.isOnline
        let canEdit = online && owner == hometown.owner && hometown.canEdit
        let canRetry = online && owner == hometown.owner && hometown.failed
        let title = Text("Hometown").foregroundStyle(GardenPalette.ink)
        return Button {
            if canEdit {
                withAnimation(.easeOut(duration: 0.18)) { editor = .hometown }
            } else {
                hometownRetry += 1
            }
        } label: {
            HStack(spacing: 12) {
                Image(systemName: "house.fill")
                    .font(.system(size: 15))
                    .foregroundStyle(GardenPalette.gold.opacity(value?.place == nil ? 0.5 : 1))
                    .frame(width: 24)
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 12) {
                        title
                        Spacer(minLength: 0)
                        hometownDetail(value, alignment: .trailing)
                            .multilineTextAlignment(.trailing)
                    }
                    VStack(alignment: .leading, spacing: 3) {
                        title
                        hometownDetail(value, alignment: .leading)
                            .multilineTextAlignment(.leading)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .font(.system(size: 16))
                if canEdit || canRetry {
                    Image(systemName: canRetry ? "arrow.clockwise" : "chevron.right")
                        .font(.system(size: 12, weight: .semibold))
                        .foregroundStyle(GardenPalette.muted.opacity(0.6))
                        .frame(width: 16)
                } else if online {
                    ProgressView().controlSize(.small).frame(width: 16)
                }
            }
            .padding(.vertical, 9)
            .frame(minHeight: 44)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(!canEdit && !canRetry)
        .privacySensitive()
        .accessibilityIdentifier("memories.hometown")
    }

    private func hometownDetail(_ value: MemoryHometown?, alignment: HorizontalAlignment) -> some View {
        VStack(alignment: alignment, spacing: 2) {
            if let place = value?.place {
                Text(place.label).foregroundStyle(GardenPalette.ink)
            }
            if memoryOwner == nil {
                Text("—")
            } else if !network.isOnline {
                Text("Offline")
            } else if hometown.failed {
                Text("Try again")
            } else if value?.source == .inferred {
                Text("Suggested").font(.footnote)
            } else if value != nil && value?.place == nil {
                Text("Add")
            }
        }
        .foregroundStyle(GardenPalette.muted)
    }

    /// Whichever row is being corrected. Closing always goes through here, so
    /// the number pad can't be left holding first responder and eating the next
    /// tap on the page — which looks exactly like a row that stopped working.
    @ViewBuilder
    private var biographicsSheet: some View {
        switch editor {
        case .name:
            NameSheet(
                current: auth.firstName,
                onSave: { name in
                    // The sheet closes either way, and `upsertProfile` sets
                    // `firstName` only *after* the server accepts — so the row
                    // never shows a name that did not save.
                    //
                    // It used to swallow the throw with `try?`, which made a
                    // refused write indistinguishable from a dead button: the
                    // sheet closed and the row stayed on "Add your name". The
                    // error carries the status and PostgREST's own message, so
                    // it is reported through the same channel as the rows that
                    // own a column.
                    Task {
                        do {
                            try await auth.saveName(first: name, last: nil)
                            viewModel.saveError = nil
                        } catch {
                            viewModel.saveError =
                                "Couldn't save that — \(error.localizedDescription)"
                        }
                    }
                    closeEditor()
                },
                onCancel: closeEditor
            )
        case .birthday:
            BirthdaySheet(
                onSave: { month, day, year in
                    guard viewModel.setBirthday(month: month, day: day, year: year) else { return false }
                    closeEditor()
                    return true
                },
                onCancel: closeEditor
            )
        case .gender:
            GenderSheet(
                current: viewModel.identity.sex,
                onSave: { gender in
                    viewModel.setGender(gender)
                    closeEditor()
                },
                onCancel: closeEditor
            )
        #if !WRITTEN_CAMPUS_STUDENT
        case .place:
            PlaceSheet(
                initialCoordinate: nil,
                onLocate: { await viewModel.currentCoordinate() },
                onSave: { coordinate in
                    Task { await viewModel.setPlace(at: coordinate) }
                    closeEditor()
                },
                onCancel: closeEditor
            )
        #endif
        case .hometown:
            if let owner = memoryOwner, owner == hometown.owner, hometown.value != nil {
                HometownSheet(store: hometown, owner: owner, onClose: closeEditor)
                    .id(owner)
            }
        case .education:
            FreeTextSheet(
                title: "Where did you study?",
                subtitle: "List every school that you have attended.",
                placeholder: "Schools",
                current: viewModel.identity.education,
                allowsMultipleLines: true,
                onSave: { schools in
                    viewModel.setEducation(schools)
                    closeEditor()
                },
                onCancel: closeEditor
            )
        case .occupation:
            FreeTextSheet(
                title: "What is your current occupation?",
                subtitle: "Put student if you are a student.",
                placeholder: "Occupation",
                current: viewModel.identity.occupation,
                onSave: { occupation in
                    viewModel.setOccupation(occupation)
                    closeEditor()
                },
                onCancel: closeEditor
            )
        case .bio:
            FreeTextSheet(
                title: "Attach a short bio for your matches",
                subtitle: "Limited to 30 letters.",
                placeholder: "Bio",
                current: viewModel.identity.bio,
                characterLimit: DistillViewModel.maximumBioLength,
                onSave: { bio in
                    viewModel.setBio(bio)
                    closeEditor()
                },
                onCancel: closeEditor
            )
        case nil:
            EmptyView()
        }
    }

    private func closeEditor() {
        UIApplication.shared.sendAction(
            #selector(UIResponder.resignFirstResponder), to: nil, from: nil, for: nil
        )
        withAnimation(.easeOut(duration: 0.18)) { editor = nil }
    }

    private var identityDivider: some View {
        Divider().overlay(GardenPalette.ink.opacity(0.06))
    }

    /// One biographics line. `isPlaceholder` is the empty state — an invitation
    /// to add the value rather than the value itself, drawn lighter and with a
    /// chevron so it reads as somewhere to go.
    private func identityRow(icon: String, text: String, isPlaceholder: Bool = false) -> some View {
        HStack(spacing: 12) {
            Image(systemName: icon)
                .font(.system(size: 15))
                .foregroundStyle(isPlaceholder ? GardenPalette.gold.opacity(0.5) : GardenPalette.gold)
                .frame(width: 24)

            Text(text)
                .font(.system(size: 16))
                .foregroundStyle(isPlaceholder ? GardenPalette.muted : GardenPalette.ink)

            Spacer(minLength: 0)

            if isPlaceholder {
                Image(systemName: "chevron.right")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(GardenPalette.muted.opacity(0.6))
            }
        }
        .padding(.vertical, 9)
    }

    /// The first name the system actually has an image for.
    ///
    /// Asked rather than assumed: `mars` and `venus` are the obvious choice and
    /// this runtime has neither — 9,000-odd symbols and no gender marks — so the
    /// row rendered with a blank where the icon should be. `figure.stand.dress`
    /// is iOS 18, which this project can't require. Resolving at runtime beats
    /// a version table that has to be right about every OS the app meets.
    /// The card header's small mark, matching the large one beside it.
    ///
    /// Resolved at runtime with a fallback, the same way `symbol(forSex:)` is:
    /// a name absent on the running OS draws nothing at all, silently, which is
    /// how the "no apps available" state once shipped with a hole in it.
    private static func symbol(for phase: LifestyleHighlights.Phase) -> String {
        let candidates: [String]
        switch phase {
        case .dawn: candidates = ["sunrise", "sun.horizon"]
        case .morning: candidates = ["sun.max"]
        case .lateMorning: candidates = ["cloud.sun", "sun.haze"]
        case .night: candidates = ["moon"]
        }
        return candidates.first { UIImage(systemName: $0) != nil } ?? "clock"
    }

    private static func symbol(forSex sex: String) -> String {
        // Only the two the glyphs actually depict get a gendered figure. Drawing
        // "figure.stand" beside "Non-binary" or "Prefer not to say" would be the
        // icon contradicting the word next to it, so those take the neutral one.
        let candidates: [String]
        switch sex.lowercased() {
        case "female": candidates = ["figure.stand.dress", "figure.dress.line.vertical.figure"]
        case "male": candidates = ["figure.stand"]
        default: candidates = []
        }
        return candidates.first { UIImage(systemName: $0) != nil } ?? "person.fill"
    }

    /// The card's own horizontal padding, named because one thing now has to
    /// cancel it: the flirt dial divides *the card* into thirds, so it has to
    /// know the card's outer width rather than its content width.
    static let cardInset: CGFloat = 18

    /// How tall a stack of entries may get before it scrolls inside the card.
    ///
    /// The cards used to show six of everything and stop. Showing all of it
    /// makes some cards hundreds of rows long, which turns the page into a
    /// scroll through one person's music library — so the list scrolls within
    /// its own bounds and the page keeps its shape.
    ///
    /// Roughly five rows: enough that it plainly *is* a list and plainly has
    /// more in it, which is what makes somebody try to scroll it.
    static let stackHeight: CGFloat = 232

    private func card<Content: View>(@ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 0, content: content)
            .padding(.horizontal, Self.cardInset)
            .padding(.vertical, 14)
            .background(GardenPalette.card, in: RoundedRectangle(cornerRadius: 24))
            .overlay {
                RoundedRectangle(cornerRadius: 24)
                    .strokeBorder(GardenPalette.ink.opacity(0.06), lineWidth: 1)
            }
    }

    // MARK: - Lifestyle

    /// Three blocks: when the day starts, its shape, and what they do with it.
    ///
    /// The first two are half-width and share a row, as the reference pairs
    /// FEELS LIKE with UV INDEX — two small readings side by side say more than
    /// one wide one, and the sports list is the only part that needs the width.
    @ViewBuilder
    private var lifestyleSection: some View {
        let hasChronotype = viewModel.chronotype != nil
        let hasSteps = viewModel.averageDailySteps != nil && !viewModel.hourlyActivity.isEmpty

        // **The sports block has gone and the readings have not**, which is the
        // line between this section and the domain cards above. A sport is a
        // named thing somebody can confirm or strike off, so it is a term and
        // lives under SPORT. A chronotype is a *reading* — there is no entry
        // behind "You start at 06:40" to agree with — and neither is a step
        // average, so both would simply have been deleted along with the card.
        if hasChronotype || hasSteps {
            HStack(spacing: 14) {
                if hasChronotype { circadianCard }
                if hasSteps { stepsCard }
            }
            // Both halves stretch to the taller one, so their bottoms line up
            // the way the reference's pairs do.
            .fixedSize(horizontal: false, vertical: true)
        }
    }

    /// The two onboarding sliders, paired the way circadian and steps are.
    ///
    /// Side by side because they answer one question between them — how this
    /// person wants to be talked to — and separating them would read as two
    /// unrelated facts. Both or neither: they are set together in one screen, so
    /// a row with one empty half would mean a bug rather than a gap.
    @ViewBuilder
    private var communicationSection: some View {
        if let flirt = viewModel.identity.flirtLevel,
           let response = viewModel.identity.responseTime {
            HStack(spacing: 14) {
                flirtCard(flirt)
                responseCard(response)
            }
            .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func flirtCard(_ level: FlirtLevel) -> some View {
        card {
            cardLabel("FLIRT LEVEL") { OverlappingHearts() }

            FlirtGauge(fraction: level.fraction, word: level.word)
                // **Out to the card's edges**, cancelling the padding every
                // other card keeps. The dial and its two captions are placed on
                // thirds of the card, so they have to measure the card — given
                // the content width instead they would land 6pt in from where
                // they belong, and the legs with them.
                .padding(.horizontal, -Self.cardInset)
                .frame(maxWidth: .infinity)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func responseCard(_ time: ResponseTime) -> some View {
        card {
            cardLabel("RESPONSE TIME", icon: "metronome")

            Text(time.rawValue)
                .font(BrandFont.title(30))
                .foregroundStyle(GardenPalette.ink)
                .lineLimit(1)
                // "Prestissimo" is nearly twice "Largo", and the card is half a
                // phone wide. It shrinks rather than truncating: a clipped tempo
                // marking is unreadable, a small one is merely small.
                .minimumScaleFactor(0.5)

            Spacer(minLength: 10)

            Text(time.note)
                .font(.system(size: 12))
                .foregroundStyle(GardenPalette.muted)
                .fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    @ViewBuilder
    private var circadianCard: some View {
        if let chronotype = viewModel.chronotype {
            card {
                cardLabel("CIRCADIAN", icon: Self.symbol(for: chronotype.phase))

                VStack(spacing: 10) {
                    ChronotypeMark(phase: chronotype.phase)
                        .frame(width: 66, height: 66)

                    VStack(spacing: 2) {
                        Text(chronotype.label)
                            .font(.system(size: 14, weight: .semibold))
                            .foregroundStyle(GardenPalette.ink)
                            .lineLimit(1)
                            .minimumScaleFactor(0.8)

                        // The spread matters as much as the middle: up at 07:00
                        // give or take ten minutes is a different life from
                        // averaging 07:00 across 05:00 and 09:00.
                        Text("~\(chronotype.wakeTime) ±\(spread(chronotype.spreadMinutes))")
                            .font(.system(size: 12))
                            .foregroundStyle(GardenPalette.muted)
                            .lineLimit(1)
                            .minimumScaleFactor(0.8)
                    }
                }
                .frame(maxWidth: .infinity)
                .padding(.top, 10)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    @ViewBuilder
    private var stepsCard: some View {
        if let steps = viewModel.averageDailySteps {
            card {
                cardLabel("STEPS", icon: "figure.walk")

                Text(steps.formatted(.number))
                    .font(BrandFont.title(30))
                    .foregroundStyle(GardenPalette.ink)
                    .lineLimit(1)
                    .minimumScaleFactor(0.7)

                Text("a day")
                    .font(.system(size: 12))
                    .foregroundStyle(GardenPalette.muted)

                Spacer(minLength: 10)

                StepCurve(shares: viewModel.hourlyActivity)
                    .frame(height: 52)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    private func spread(_ minutes: Int) -> String {
        if minutes < 60 { return "\(minutes) min" }
        let hours = minutes / 60
        let rest = minutes % 60
        return rest == 0 ? "\(hours)h" : "\(hours)h \(rest)m"
    }

    /// The card's own name, small and quiet above the rule — "DAILY FORECAST"
    /// in the reference.
    private func cardLabel(_ text: String, icon: String) -> some View {
        cardLabel(text) {
            Image(systemName: icon)
                .font(.system(size: 12, weight: .medium))
        }
    }

    /// The same label with a drawn glyph, for the ones SF Symbols hasn't got.
    ///
    /// The third such case in this app, after the message-in-a-bottle and the
    /// potted plant on the tab bar — and the same judgement: `heart.fill` alone
    /// is a *like*, which this row is not.
    private func cardLabel<Icon: View>(
        _ text: String,
        @ViewBuilder icon: () -> Icon
    ) -> some View {
        HStack(spacing: 6) {
            icon()
            Text(text)
                .font(.system(size: 13, weight: .semibold))
                .kerning(0.8)
        }
        .foregroundStyle(GardenPalette.muted)
        .padding(.bottom, 12)
    }

}

private extension View {
    /// Reports how far a `ScrollView` has scrolled: 0 at rest, growing as the
    /// content rises.
    ///
    /// The old `GeometryReader` + `PreferenceKey` trick is what this replaces —
    /// measured against this SDK it never delivered a value at all, not even a
    /// constant, so the header simply never collapsed. Below iOS 18 the header
    /// stays at full height, which is the honest degradation: it is the summary
    /// that shrinks, and a screen that never shrinks it is merely roomier.
    @ViewBuilder
    func trackingScrollOffset(_ onChange: @escaping (CGFloat) -> Void) -> some View {
        if #available(iOS 18.0, *) {
            onScrollGeometryChange(for: CGFloat.self) { geometry in
                geometry.contentOffset.y + geometry.contentInsets.top
            } action: { _, offset in
                onChange(offset)
            }
        } else {
            self
        }
    }
}

/// The home-screen wobble, for anything that can be struck off.
///
/// Internal rather than private: the photo slots use it too, in both the
/// onboarding grid and this page's. One wobble, one cross, one long-press
/// duration — a second implementation would drift from this one on the first
/// tweak to either.
///
/// Each row is given a slightly different period and start phase. Sharing one
/// makes a list move as a single rigid sheet, which reads as a glitch rather
/// than as "these are loose now".
struct Jiggle: ViewModifier {
    let active: Bool
    let index: Int

    @State private var angle: Double = 0

    private var period: Double { 0.13 + Double(index % 3) * 0.012 }

    func body(content: Content) -> some View {
        content
            .rotationEffect(.degrees(angle))
            .onChange(of: active) { isActive in
                if isActive {
                    angle = -1.1
                    withAnimation(.easeInOut(duration: period).repeatForever(autoreverses: true)) {
                        angle = 1.1
                    }
                } else {
                    // Not animated back: a `repeatForever` animation has to be
                    // replaced, and easing to zero here leaves it running under
                    // the new one.
                    withAnimation(.linear(duration: 0.01)) { angle = 0 }
                }
            }
    }
}

/// The remove badge — a cross in a circle at the corner, as the old springboard
/// had it.
struct RemoveBadge: View {
    /// How far the badge hangs past the corner it is pinned to.
    ///
    /// **Two places have to agree about this number**, which is why it is one
    /// number: `removable` offsets the badge by it, and `entryStack` reserves
    /// that much padding so the enclosing `ScrollView` does not clip the
    /// overhang off. They disagreed, and about half the circle was cut away on
    /// the trailing edge of every row.
    static let overhang: CGFloat = 8

    let action: () -> Void

    var body: some View {
        Button(action: action) {
            Image(systemName: "xmark")
                .font(.system(size: 10, weight: .bold))
                .foregroundStyle(GardenPalette.card)
                .frame(width: 22, height: 22)
                .background(GardenPalette.ink.opacity(0.75), in: Circle())
                .overlay { Circle().strokeBorder(GardenPalette.card, lineWidth: 1.5) }
                // The circle is small; the tap target shouldn't be.
                .contentShape(Circle().inset(by: -8))
        }
        .buttonStyle(.plain)
        .accessibilityLabel("Remove")
    }
}

extension View {
    /// Long press to make *this* entry editable. Pressing another entry hands
    /// the cross over rather than adding a second one.
    func editableOnLongPress(
        _ editing: Binding<String?>,
        key: String,
        onPress: @escaping () -> Void = {}
    ) -> some View {
        onLongPressGesture(minimumDuration: 0.45) {
            onPress()
            withAnimation(.easeOut(duration: 0.18)) {
                editing.wrappedValue = editing.wrappedValue == key ? nil : key
            }
        }
    }

    /// Wobble, and offer a cross at the top-right, while the dashboard is being
    /// edited.
    func removable(editing: Bool, index: Int, remove: @escaping () -> Void) -> some View {
        modifier(Jiggle(active: editing, index: index))
            // The whole row is the target, not just the artwork and glyphs.
            // Without this the gaps between a tile, a name and a bar are holes
            // the press falls through, and the entry only responds if you happen
            // to land on the album.
            //
            // Applied before the badge is overlaid, so the cross keeps its own
            // hit area — it hangs half outside this shape.
            .contentShape(Rectangle())
            .overlay(alignment: .topTrailing) {
                if editing {
                    RemoveBadge(action: remove)
                        // Half off the corner, so it reads as attached to the
                        // entry rather than sitting inside it. `entryStack`
                        // reserves exactly this much padding so the enclosing
                        // `ScrollView` does not clip the overhang — the two
                        // numbers are the same number and must stay so.
                        .offset(x: RemoveBadge.overhang, y: -RemoveBadge.overhang)
                        // Drawn over the rows below it, not under them. Without
                        // this the badge for one row can slide beneath the next
                        // row's artwork, which is the same half-hidden cross by
                        // a different route.
                        .zIndex(1)
                        .transition(.scale.combined(with: .opacity))
                }
            }
    }
}

/// The sun for someone whose day starts early, the moon for someone whose
/// doesn't.
///
/// Drawn rather than an SF Symbol: the rest of this app is hand-made vector ink
/// on parchment, and a filled system glyph beside it reads as a control borrowed
/// from somewhere else.
/// One mark per chronotype band, tracing the sun's position when this person
/// gets up: below the horizon, up, high and soft, or not up at all.
///
/// Four silhouettes rather than four shades of the same one — at 66pt the only
/// difference a glance registers is outline, so the sun and the hazy sun are
/// distinguished by the cloud, not by ray length.
private struct ChronotypeMark: View {
    let phase: LifestyleHighlights.Phase

    private let gold = GardenPalette.gold.opacity(0.9)

    var body: some View {
        GeometryReader { geometry in
            let side = min(geometry.size.width, geometry.size.height)
            let centre = CGPoint(x: geometry.size.width / 2, y: geometry.size.height / 2)

            ZStack {
                switch phase {
                case .dawn: dawn(side: side, centre: centre)
                case .morning: sun(side: side, centre: centre, radius: 0.26, rays: true)
                case .lateMorning: hazy(side: side, centre: centre)
                case .night: crescent(side: side, centre: centre)
                }
            }
        }
    }

    /// A half disc on the horizon with rays only above it — the sun arriving.
    private func dawn(side: CGFloat, centre: CGPoint) -> some View {
        let horizon = centre.y + side * 0.20
        return ZStack {
            // Rays fan across the top half only; a full ring would read as the
            // midday sun sitting oddly low.
            ForEach(0..<5, id: \.self) { index in
                Capsule()
                    .fill(gold.opacity(0.85))
                    .frame(width: side * 0.05, height: side * 0.13)
                    .offset(y: -side * 0.33)
                    .rotationEffect(.degrees(-90 + Double(index) * 45))
                    .position(x: centre.x, y: horizon)
            }

            Circle()
                .fill(gold)
                .frame(width: side * 0.46, height: side * 0.46)
                .position(x: centre.x, y: horizon)
                // Clipped to what sits above the horizon line.
                .clipped(to: CGRect(x: 0, y: 0, width: side * 2, height: horizon))

            Capsule()
                .fill(gold)
                .frame(width: side * 0.78, height: side * 0.055)
                .position(x: centre.x, y: horizon)
        }
    }

    private func sun(side: CGFloat, centre: CGPoint, radius: CGFloat, rays: Bool) -> some View {
        ZStack {
            Circle()
                .fill(gold)
                .frame(width: side * radius * 2, height: side * radius * 2)
                .position(centre)

            if rays {
                // Eight rays, at the compass points.
                ForEach(0..<8, id: \.self) { index in
                    Capsule()
                        .fill(gold.opacity(0.85))
                        .frame(width: side * 0.055, height: side * 0.16)
                        .offset(y: -side * 0.38)
                        .rotationEffect(.degrees(Double(index) * 45))
                        .position(centre)
                }
            }
        }
    }

    /// Sun behind a cloud — up, but a softer start than the full sun.
    ///
    /// The sun sits clear of the cloud's top edge with its own short rays. An
    /// earlier version tucked it almost entirely behind a wide cloud, and at
    /// 66pt the two merged into one lump with no readable silhouette.
    private func hazy(side: CGFloat, centre: CGPoint) -> some View {
        ZStack {
            let sunCentre = CGPoint(x: centre.x + side * 0.16, y: centre.y - side * 0.22)

            ForEach(0..<5, id: \.self) { index in
                Capsule()
                    .fill(gold.opacity(0.8))
                    .frame(width: side * 0.042, height: side * 0.10)
                    .offset(y: -side * 0.235)
                    .rotationEffect(.degrees(-90 + Double(index) * 45))
                    .position(sunCentre)
            }

            Circle()
                .fill(gold)
                .frame(width: side * 0.30, height: side * 0.30)
                .position(sunCentre)

            // Three discs and a bar, unioned by overlap into one cloud. Narrower
            // than the mark so the sun stays visible over its shoulder.
            ZStack {
                Circle().frame(width: side * 0.26, height: side * 0.26)
                    .offset(x: -side * 0.13, y: 0)
                Circle().frame(width: side * 0.32, height: side * 0.32)
                    .offset(x: side * 0.03, y: -side * 0.04)
                Circle().frame(width: side * 0.22, height: side * 0.22)
                    .offset(x: side * 0.16, y: side * 0.01)
                Capsule().frame(width: side * 0.54, height: side * 0.19)
                    .offset(y: side * 0.07)
            }
            // Opaque first, then faded as one shape. Tinting each disc at 90%
            // and letting them overlap doubles the alpha where they meet, and
            // the cloud shows its own seams.
            .foregroundStyle(GardenPalette.gold)
            .compositingGroup()
            .opacity(0.9)
            .position(x: centre.x - side * 0.06, y: centre.y + side * 0.17)
        }
    }

    /// A disc with a second disc punched out of it.
    ///
    /// `.destinationOut` rather than an even-odd fill. Even-odd removes the
    /// *overlap*, which is right for the bite but also fills the part of the
    /// biting disc that hangs outside the main one — so the moon came with a
    /// stray arc off its right side. Punching a hole removes only what the
    /// second disc covers, wherever it happens to lie.
    private func crescent(side: CGFloat, centre: CGPoint) -> some View {
        ZStack {
            Circle()
                .fill(gold)
                .frame(width: side * 0.72, height: side * 0.72)
                .position(centre)

            Circle()
                .fill(.black)
                .frame(width: side * 0.62, height: side * 0.62)
                .position(x: centre.x + side * 0.20, y: centre.y - side * 0.09)
                .blendMode(.destinationOut)
        }
        // Without this the punch would cut through the card behind it too.
        .compositingGroup()
    }
}

private extension View {
    /// Clip to an explicit rect in the parent's coordinate space.
    func clipped(to rect: CGRect) -> some View {
        clipShape(Rectangle().path(in: rect))
    }
}

/// The day's activity as one continuous line over a horizon, after the arc on
/// the reference's sunset card — midnight at the left, 23:00 at the right.
private struct StepCurve: View {
    /// 24 values, 0…1, each hour's share of steps against the busiest hour.
    let shares: [Double]

    var body: some View {
        GeometryReader { geometry in
            let size = geometry.size
            let peak = shares.enumerated().max { $0.element < $1.element }?.offset

            ZStack {
                // The zero line the curve rises from. The reference's horizon
                // sits mid-card because a sun crosses it; steps have no
                // below-ground, so a baseline at zero is the honest analogue —
                // mid-height here would just be a rule the curve ignores.
                Rectangle()
                    .fill(GardenPalette.ink.opacity(0.10))
                    .frame(height: 1)
                    .offset(y: size.height / 2 - 5)

                CurvePath(shares: shares)
                    .stroke(
                        GardenPalette.gold,
                        style: StrokeStyle(lineWidth: 2, lineCap: .round, lineJoin: .round)
                    )

                CurvePath(shares: shares)
                    .fill(
                        LinearGradient(
                            colors: [GardenPalette.gold.opacity(0.16), .clear],
                            startPoint: .top,
                            endPoint: .bottom
                        )
                    )

                if let peak, shares.indices.contains(peak) {
                    Circle()
                        .fill(GardenPalette.gold)
                        .frame(width: 7, height: 7)
                        .position(CurvePath.point(at: peak, of: shares, in: size))
                }
            }
        }
    }
}

/// The curve itself, smoothed so a day reads as one movement rather than 24
/// joined segments. Control points are placed halfway between neighbours —
/// enough to round the corners without the overshoot a spline would give on a
/// spiky hour.
private struct CurvePath: Shape {
    let shares: [Double]

    static func point(at hour: Int, of shares: [Double], in size: CGSize) -> CGPoint {
        let step = size.width / CGFloat(max(shares.count - 1, 1))
        // A little headroom top and bottom so the peak's dot isn't clipped.
        let usable = size.height - 10
        return CGPoint(
            x: CGFloat(hour) * step,
            y: size.height - 5 - CGFloat(shares[hour]) * usable
        )
    }

    func path(in rect: CGRect) -> Path {
        var path = Path()
        guard shares.count > 1 else { return path }

        let points = shares.indices.map { Self.point(at: $0, of: shares, in: rect.size) }
        path.move(to: points[0])
        for index in 1..<points.count {
            let previous = points[index - 1]
            let current = points[index]
            let midX = (previous.x + current.x) / 2
            path.addCurve(
                to: current,
                control1: CGPoint(x: midX, y: previous.y),
                control2: CGPoint(x: midX, y: current.y)
            )
        }
        return path
    }
}

#Preview {
    DashboardView(viewModel: DistillViewModel(), photos: .constant(Array(repeating: nil, count: 6)))
}


