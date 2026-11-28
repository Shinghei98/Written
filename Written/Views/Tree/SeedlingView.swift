import SwiftUI

/// The illustrated plant: soil, stem, leaves, drawn as vectors so it stays crisp
/// at any size — see `SeedlingArt`.
///
/// `stage` picks how far along it has grown, and changing it *grows* the plant
/// already on screen: the stem lengthens, carrying its petioles and blades up
/// with it, and the side shoot then unfolds from the stem. Nothing is dissolved
/// and redrawn, because the whole point of the screen is that this is the user's
/// own plant getting bigger.
///
/// Each part carries its own animation and delay rather than reading slices of
/// one shared progress value. SwiftUI evaluates a body once with the *final*
/// state and interpolates every modifier over the same window, so phases derived
/// from a single animated number all run at once — which showed up here as
/// leaves hanging in the air above a half-grown stem.
struct SeedlingView: View {
    static let aspectRatio = SeedlingArt.aspectRatio

    /// The stem's climb from one stage to the next. Shared, because anything
    /// pinned to the leaves — the modality badge sits beside one — has to rise
    /// on exactly this curve or it drifts off them on the way up.
    static let extensionAnimation: Animation = .easeInOut(duration: 1.1)

    /// **The climb to and from the sapling runs twice as long** (owner,
    /// 2026-11-27: every part must move pixel by pixel): it carries every point
    /// of the plant onto the drawing, the furthest travelling well over a
    /// hundred pixels, and at 1.1s that was several pixels a frame at its
    /// fastest. `GrowProfileView.saplingBlendDuration` and `PlantIllustration`'s
    /// hand-over are timed off this.
    static let saplingClimbDuration: Double = 2.2
    static let saplingClimb: Animation = .easeInOut(duration: saplingClimbDuration)

    /// When the first pair of leaves has finished opening, measured from this
    /// view appearing: the stem reaches the fork at 1.35s and the spring that
    /// opens the blades settles about 0.75s after it starts. Anything that
    /// belongs to the grown plant rather than to the seed — the badge — waits
    /// this out, so the plant is what the eye finds first.
    static let leavesOpenAt: Double = 1.95

    private static let stemDelay: Double = 0.2
    private static let leafDelay: Double = 1.2
    private static let shootDelay: Double = 0.75
    private static let shootDuration: Double = 1.3
    private static let leafletSettle: Double = 0.6

    /// When the last of a shoot's leaflets has finished opening, measured from
    /// the stage changing — the terminal one is the last the stalk reaches.
    /// Derived from the timings below rather than written out, so a change to
    /// the sequence carries to whatever waits on it.
    static func shootOpenAt(_ shoot: SeedlingArt.Shoot) -> Double {
        let last = shoot.leaflets.map(\.along).max() ?? 1
        return shootDelay + shootDuration * (0.55 * Double(last) + 0.22) + leafletSettle
    }

    /// When the canopy's top sprout has finished opening, measured from the
    /// stage changing: its stalk reaching the tip, then the pair's spring —
    /// the same arithmetic as `shootOpenAt` for a leaflet at `along` 1.
    static let sproutOpenAt: Double = shootDelay + shootDuration * (0.55 + 0.22) + leafletSettle

    /// The drawing's stem body, near its ink-tone-3 (`#aaa7a1`): what the
    /// canopy's solid stem lightens toward, inside an inked edge.
    static let saplingStemTone = Color(red: 0.70, green: 0.69, blue: 0.66)

    var stage: SeedlingStage = .sprout

    @State private var stemProgress: Double = 0
    /// 0 = the sprout's fork, 1 = the shoot's, higher up the canvas.
    @State private var extended: CGFloat = 0
    @State private var leafScale: Double = 0.05
    @State private var leafOpacity: Double = 0
    /// One entry per leaflet of every shoot, keyed by `[shoot, leaflet]`: they
    /// open in the order their stalk reaches them, and a shared value would
    /// open the whole cluster at once.
    @State private var leafletScale: [[Double]] = SeedlingArt.shoots.map { $0.leaflets.map { _ in 0.05 } }
    @State private var leafletOpacity: [[Double]] = SeedlingArt.shoots.map { $0.leaflets.map { _ in 0 } }
    @State private var shootProgress: Double = 0
    /// The canopy's top sprout, grown the way a shoot is: the stalk extends on
    /// its own progress, then the pair opens on a spring once it is reached.
    @State private var sproutStalk: Double = 0
    @State private var sproutLeafScale: Double = 0.05
    @State private var sproutLeafOpacity: Double = 0

    var body: some View {
        GeometryReader { geometry in
            let size = geometry.size
            let toward = Double(SeedlingArt.saplingMorph(extended: extended))

            ZStack {
            // **The plant fades as the drawing fades in, in step, across the
            // whole climb to the sapling** — both carried to the same shape at
            // every frame (`SaplingWarp`, `WarpedSaplingArt`), so the fade
            // blends style rather than swapping one plant for another.
            ZStack {
                // Stem first, mound second: the stem's base is below the pile's
                // crest, so the stones drawn over it are what make it emerge
                // from the top of the pile rather than from the ground.
                // **The stem's texture changes with the climb, continuously**:
                // solid ink at the canopy, lightening toward the drawing's
                // shaded stem — a mid-tone body inside an inked edge — so the
                // drawing's texture is reached rather than swapped in.
                let stem = VectorStemShape(
                    progress: stemProgress,
                    extended: extended,
                    shootProgress: shootProgress,
                    growing: stage.rawValue
                )
                ZStack {
                    // The ink edge *beneath* the body, so only the outline
                    // shows: stroking on top drew every stalk's outline across
                    // the stem where branches join. All transparent at rest,
                    // so stage 4 is exactly what it was.
                    stem.stroke(GardenPalette.ink, lineWidth: max(1.2, size.width * 0.0058)).opacity(toward)
                    stem.fill(Self.saplingStemTone).opacity(toward)
                    stem.fill(GardenPalette.ink).opacity(1 - toward)
                }

                StemHighlightShape(progress: stemProgress, extended: extended)
                    .stroke(
                        GardenPalette.parchment.opacity(0.55),
                        style: StrokeStyle(lineWidth: max(0.5, size.width * 0.0024), lineCap: .round)
                    )

                // No fade: the ground is already there when the shoot arrives.
                VectorMound()

                cotyledon(mirrored: false, in: size)
                cotyledon(mirrored: true, in: size)

                if sproutStalk > 0.001 {
                    sprout(in: size)
                }

                // The set for this point in the climb, not the raw array: the
                // canopy draws its own copy of the branches, eased in over the
                // last stage. Ids and leaflet counts match either way, so the
                // animation state indexed below stays aligned.
                ForEach(SeedlingArt.shoots(by: extended)) { shoot in
                    ForEach(Array(shoot.leaflets.enumerated()), id: \.offset) { index, leaflet in
                        // Indices stay aligned with the animation state arrays,
                        // which are sized to the full list — so a leaflet that
                        // has not opened yet is skipped here rather than removed.
                        if SeedlingArt.isDrawn(leaflet, extended: extended) {
                            self.leaflet(leaflet, of: shoot, index: index, in: size)
                        }
                    }
                }
            }
            .opacity(1 - toward)

            // Always present — drawing nothing below the climb — so SwiftUI
            // interpolates it frame by frame rather than inserting it at its
            // final value.
            // Taller than the plant's frame by the drawing's reach above it
            // (its top is 16% of the canvas above; 25% leaves room), and no
            // more: every row of the canvas is painted through two clips.
            WarpedSaplingArt(morph: SeedlingArt.saplingMorph(extended: extended), overhang: size.height * 0.25)
                .frame(width: size.width, height: size.height * 1.25)
                .position(x: size.width / 2, y: size.height * 0.375)
                .onAppear {
                    SaplingArtPaths.prepare(size: CGSize(width: size.width, height: size.height * 1.25),
                                            overhang: size.height * 0.25)
                    // Fill the warp's memo for every point the climb will draw,
                    // off the main thread: the plant's geometry is frozen above
                    // stage 4, so these are exactly the points it will ask for,
                    // and asking on the first frame of the climb dropped it.
                    let rect = CGRect(origin: .zero, size: size)
                    DispatchQueue.global(qos: .utility).async {
                        _ = VectorStemShape(progress: 1, extended: 4.5, shootProgress: 1, growing: 5).path(in: rect)
                        _ = StemHighlightShape(progress: 1, extended: 4.5).path(in: rect)
                        _ = SproutStalkShape(extended: 4.5, progress: 1).path(in: rect)
                    }
                }
            }
        }
        .aspectRatio(Self.aspectRatio, contentMode: .fit)
        .onAppear {
            play()
            // The drawing's warp offsets take a moment to compute; do it while
            // nothing is moving, ahead of the climb that needs them.
            SaplingArtPaths.prepare()
        }
        // The two-parameter overload is iOS 17; this project ships to 16.
        .onChange(of: stage) { new in
            grow(into: new)
        }
    }

    // MARK: - Leaves

    /// One of the pair at the top of the stem. Its anchor is read off the
    /// *current* fork, so animating `extended` carries the whole leaf up the
    /// canvas with the stem rather than leaving it behind.
    private func cotyledon(mirrored: Bool, in size: CGSize) -> some View {
        // The petiole ends here, so the blade starts from its tip rather than
        // from the fork itself. Both this point and the tilt are shared with
        // `VectorStemShape`, which aims the petiole at them.
        let attachment = SeedlingArt.stalkPoint(mirrored: mirrored, extended: extended)
        // Carried onto the drawing's cotyledon by base and tip on the climb.
        let carried = SeedlingArt.warpedBlade(
            base: attachment, tip: SeedlingArt.cotyledonTip(mirrored: mirrored, extended: extended),
            box: SeedlingArt.leafSize(mirrored: mirrored),
            tilt: SeedlingArt.leafTilt(mirrored: mirrored, extended: extended), extended: extended)
        let stalk = CGPoint(x: size.width * carried.anchor.x, y: size.height * carried.anchor.y)

        return blade(
            mirrored: mirrored,
            box: carried.box,
            tilt: carried.tilt,
            at: stalk,
            scale: leafScale,
            opacity: leafOpacity,
            in: size
        )
    }

    /// The canopy's sprout: a short stalk up from the fork between the
    /// cotyledons, and two tiny leaves opening at its tip. Everything is read
    /// off `extended`, so it rises with the climb into stage 4.
    @ViewBuilder
    private func sprout(in size: CGSize) -> some View {
        let tip = SeedlingArt.sproutFullTip(extended: extended)
        let box = SeedlingArt.leafSize(mirrored: false)
        let leaf = CGSize(width: box.width * SeedlingArt.sproutLeafScale,
                          height: box.height * SeedlingArt.sproutLeafScale)
        let toward = Double(SeedlingArt.saplingMorph(extended: extended))
        // Each of the pair carried to the drawing's leader pair, by base and tip.
        let left = SeedlingArt.warpedBlade(
            base: tip, tip: SeedlingArt.bladeTip(base: tip, box: leaf, tilt: -14, mirrored: false),
            box: leaf, tilt: -14, extended: extended)
        let right = SeedlingArt.warpedBlade(
            base: tip, tip: SeedlingArt.bladeTip(base: tip, box: leaf, tilt: 14, mirrored: true),
            box: leaf, tilt: 14, extended: extended)

        // A `Shape` so the stalk is recomputed every frame — riding the fork
        // as the stem climbs and lengthening on its own progress — rather
        // than drawn once at its final length.
        // Thickening toward the drawing's leader, and taking on its texture as
        // the stem does: an inked edge under a pale body, both transparent at
        // rest.
        let leaderWidth = max(0.7, size.width * (0.0042 + 0.0050 * toward))
        let stalk = SproutStalkShape(extended: extended, progress: sproutStalk)
        stalk.stroke(GardenPalette.ink, style: StrokeStyle(lineWidth: leaderWidth + max(1.2, size.width * 0.0058),
                                                           lineCap: .round))
            .opacity(toward)
        stalk.stroke(Self.saplingStemTone, style: StrokeStyle(lineWidth: leaderWidth, lineCap: .round))
            .opacity(toward)
        stalk.stroke(GardenPalette.ink, style: StrokeStyle(lineWidth: leaderWidth, lineCap: .round))
            .opacity(1 - toward)

        blade(mirrored: false, box: left.box, tilt: left.tilt,
              at: CGPoint(x: size.width * left.anchor.x, y: size.height * left.anchor.y),
              scale: sproutLeafScale, opacity: sproutLeafOpacity, in: size)
        blade(mirrored: true, box: right.box, tilt: right.tilt,
              at: CGPoint(x: size.width * right.anchor.x, y: size.height * right.anchor.y),
              scale: sproutLeafScale, opacity: sproutLeafOpacity, in: size)
    }

    /// The sprout to where `stage` has it: out when the canopy has been reached,
    /// grown the way `open` grows a shoot's leaflets; put away below it.
    private func growSprout(into stage: SeedlingStage, after delay: Double) {
        guard stage.rawValue >= SeedlingStage.canopy.rawValue else {
            withAnimation(.easeOut(duration: 0.35)) {
                sproutStalk = 0
                sproutLeafScale = 0.05
                sproutLeafOpacity = 0
            }
            return
        }
        guard sproutStalk < 1 else { return }
        withAnimation(.easeOut(duration: Self.shootDuration).delay(delay + Self.shootDelay)) {
            sproutStalk = 1
        }
        // Reached at the tip — `along` 1 in `open`'s arithmetic.
        let reached = delay + Self.shootDelay + Self.shootDuration * (0.55 + 0.22)
        withAnimation(.spring(response: Self.leafletSettle, dampingFraction: 0.66).delay(reached)) {
            sproutLeafScale = 1
        }
        withAnimation(.easeOut(duration: 0.35).delay(reached)) {
            sproutLeafOpacity = 1
        }
    }

    /// One leaflet on a side shoot. Sized as a fraction of a cotyledon so the
    /// whole plant stays one drawing at one weight.
    private func leaflet(
        _ leaflet: SeedlingArt.Leaflet,
        of shoot: SeedlingArt.Shoot,
        index: Int,
        in size: CGSize
    ) -> some View {
        let anchor = SeedlingArt.leafletBase(leaflet, of: shoot, extended: extended)
        let box = SeedlingArt.leafSize(mirrored: false)
        // Not the leaflet's declared size: a shoot goes on growing for a stage
        // after the one that put it out.
        let scale = SeedlingArt.leafletScale(leaflet, of: shoot, extended: extended)
        // Carried onto its leaf in the drawing by base and tip on the climb;
        // the one with no counterpart fades instead.
        let carried = SeedlingArt.warpedBlade(
            base: anchor, tip: SeedlingArt.leafletTip(leaflet, of: shoot, extended: extended),
            box: CGSize(width: box.width * scale, height: box.height * scale),
            tilt: SeedlingArt.leafletTilt(leaflet, of: shoot, extended: extended), extended: extended)
        let fade = SeedlingArt.fadesOnClimb(shoot: shoot.id, leaflet: index)
            ? 1 - Double(SeedlingArt.saplingMorph(extended: extended)) : 1

        return blade(
            mirrored: leaflet.mirrored,
            box: carried.box,
            tilt: carried.tilt,
            at: CGPoint(x: size.width * carried.anchor.x, y: size.height * carried.anchor.y),
            scale: leafletScale[shoot.id][index],
            opacity: leafletOpacity[shoot.id][index] * fade,
            in: size
        )
    }

    /// A blade and its veins, hung off a point and pivoting from it as it opens.
    /// The outline is drawn firmly and the veins at a fraction of the weight —
    /// that contrast is what reads as pencil rather than as a chart.
    private func blade(
        mirrored: Bool,
        box: CGSize,
        tilt: Double,
        at anchor: CGPoint,
        scale: Double,
        opacity: Double,
        in size: CGSize
    ) -> some View {
        let straighten = SeedlingArt.spineStraightness(extended: extended)
        let leafWidth = size.width * box.width
        let leafHeight = size.height * box.height
        // Scaled off the blade rather than the canvas, or a leaflet a quarter
        // the size would be drawn with a cotyledon's pen.
        let outline = max(0.7, leafWidth * 0.0235)

        return ZStack {
            // The blade itself is transparent — parchment shows through, as in
            // the template; only the edge and the veins are drawn.
            LeafBlade(mirrored: mirrored, straighten: straighten)
                .stroke(
                    GardenPalette.ink.opacity(0.94),
                    style: StrokeStyle(lineWidth: outline, lineCap: .round, lineJoin: .round)
                )
            // Weighted like the blade edge rather than like the veins: the
            // midrib is the petiole continuing, and a tonal step at the joint
            // reads as two strokes meeting even when the geometry is flush.
            LeafMidrib(mirrored: mirrored, straighten: straighten)
                .fill(GardenPalette.ink.opacity(0.94))
            LeafVeins(mirrored: mirrored, straighten: straighten)
                .fill(GardenPalette.ink.opacity(0.40))
        }
        .frame(width: leafWidth, height: leafHeight)
        // Anchored at the bottom — the blade box's bottom centre is the spine's
        // base, so turning and opening the leaf pivots on the stalk's tip and
        // never drags the midrib off it.
        .rotationEffect(.degrees(tilt), anchor: .bottom)
        .scaleEffect(scale, anchor: .bottom)
        .opacity(opacity)
        .position(x: anchor.x, y: anchor.y - leafHeight / 2)
    }

    // MARK: - Growing

    /// Everything at its finished value, with nothing animating.
    ///
    /// **A plant that was already grown when the app opened must not grow
    /// again.** The entrance is the story of it appearing, and it is worth
    /// watching exactly once — on a relaunch it is a two-second wait to arrive
    /// at the picture that was already true, and it reads as the screen loading
    /// rather than as anything alive.
    private func settle() {
        stemProgress = 1
        leafScale = 1
        leafOpacity = 1
        extended = stage.extended
        shootProgress = 1
        let hasSprout = stage.rawValue >= SeedlingStage.canopy.rawValue
        sproutStalk = hasSprout ? 1 : 0
        sproutLeafScale = hasSprout ? 1 : 0.05
        sproutLeafOpacity = hasSprout ? 1 : 0
        for shoot in SeedlingArt.shoots {
            for (index, leaflet) in shoot.leaflets.enumerated() {
                // Only what this stage has actually put out. A leaflet belonging
                // to a shoot the plant has not reached stays closed, or stepping
                // back through the stages would leave it hanging in mid-air.
                let grown = shoot.stage.rawValue <= stage.rawValue
                    && SeedlingArt.isOpen(leaflet, extended: stage.extended)
                leafletScale[shoot.id][index] = grown ? 1 : 0.05
                leafletOpacity[shoot.id][index] = grown ? 1 : 0
            }
        }
    }

    /// First appearance: out of the soil, then the pair of cotyledons opens.
    private func play() {
        // Arriving with a grown plant means this is a relaunch, not a beginning.
        // A bare sprout still emerges — there is nothing to spoil, and that one
        // *is* the story.
        guard stage == .sprout else { return settle() }

        withAnimation(.easeOut(duration: 1.15).delay(Self.stemDelay)) {
            stemProgress = 1
        }
        // Held until the stem has reached the fork; the spring gives the slight
        // overshoot of a leaf opening.
        withAnimation(.spring(response: 0.75, dampingFraction: 0.62).delay(Self.leafDelay)) {
            leafScale = 1
        }
        withAnimation(.easeOut(duration: 0.45).delay(Self.leafDelay)) {
            leafOpacity = 1
        }

        // Arriving already grown — a relaunch with apps connected — the shoots
        // are drawn in behind the cotyledons rather than replayed from nothing.
        if stage != .sprout {
            grow(into: stage, after: 1.5)
        }
    }

    /// One stage to the next, without either being redrawn: the stem lengthens
    /// and takes its leaves with it, then the shoot for this stage unfolds out
    /// of its side. Shoots grown in earlier stages simply ride up with it.
    private func grow(into stage: SeedlingStage, after delay: Double = 0) {
        // Going *back* — the preview stepper wraps to bare soil, and a real
        // reset would too. Without this the view keeps the state of the stage
        // it was in and the shoots stay on screen over a plant that has none.
        guard stage != .sprout else {
            growSprout(into: stage, after: 0)
            withAnimation(Self.extensionAnimation) {
                extended = 0
            }
            withAnimation(.easeOut(duration: 0.35)) {
                shootProgress = 0
                for shoot in SeedlingArt.shoots {
                    for index in shoot.leaflets.indices {
                        leafletScale[shoot.id][index] = 0.05
                        leafletOpacity[shoot.id][index] = 0
                    }
                }
            }
            return
        }

        // Into or out of the sapling, the long climb; every other step as before.
        let climb = stage == .sapling || extended > 4.001 ? Self.saplingClimb : Self.extensionAnimation
        withAnimation(climb.delay(delay)) {
            extended = stage.extended
        }
        growSprout(into: stage, after: delay)
        // Overlapping the tail of the stem's climb rather than waiting it out,
        // so the plant never looks like it has stopped.
        shootProgress = 0
        withAnimation(.easeOut(duration: Self.shootDuration).delay(delay + Self.shootDelay)) {
            shootProgress = 1
        }

        // Only this stage's shoot unfolds; anything older is already open and
        // must not spring a second time.
        for shoot in SeedlingArt.shoots where shoot.stage == stage {
            // Each leaflet opens as the shoot's stalk reaches it, so the
            // cluster unfolds from the stem outward.
            for (index, leaflet) in shoot.leaflets.enumerated() {
                // Not every leaflet on a shoot arrives with it: L2 is put out at
                // the bough and gains a pair at the canopy. Opening those here
                // is what left them sitting at full size, invisible only because
                // `isOpen` was hiding them, ready to appear the moment it
                // stopped — the pop this whole sequence is meant to avoid.
                guard SeedlingArt.isOpen(leaflet, extended: stage.extended) else {
                    leafletScale[shoot.id][index] = 0.05
                    leafletOpacity[shoot.id][index] = 0
                    continue
                }
                open(leaflet, of: shoot, index: index, delay: delay)
            }
        }

        // A stage skipped — arriving already grown — leaves its shoots open
        // without animating them. Except for the leaves that change at *this*
        // stage: their shoot is older, so nothing above touches them, and they
        // are exactly the ones that need the growing animation rather than a
        // straight assignment.
        for shoot in SeedlingArt.shoots where shoot.stage.rawValue < stage.rawValue {
            for (index, leaflet) in shoot.leaflets.enumerated() {
                let isOpen = SeedlingArt.isOpen(leaflet, extended: stage.extended)
                guard leaflet.opensAt == stage || leaflet.closesAt == stage else {
                    leafletScale[shoot.id][index] = isOpen ? 1 : 0.05
                    leafletOpacity[shoot.id][index] = isOpen ? 1 : 0
                    continue
                }
                if isOpen {
                    open(leaflet, of: shoot, index: index, delay: delay)
                } else {
                    close(leaflet, of: shoot, index: index, delay: delay)
                }
            }
        }
        // And anything newer than this stage is not on the plant yet: stepping
        // back has to put those away, not just stop animating them.
        for shoot in SeedlingArt.shoots where shoot.stage.rawValue > stage.rawValue {
            for index in shoot.leaflets.indices {
                leafletScale[shoot.id][index] = 0.05
                leafletOpacity[shoot.id][index] = 0
            }
        }
    }

    /// A leaflet unfolding, timed to when its shoot's stalk reaches it — so a
    /// cluster opens from the stem outward rather than all at once.
    private func open(
        _ leaflet: SeedlingArt.Leaflet,
        of shoot: SeedlingArt.Shoot,
        index: Int,
        delay: Double
    ) {
        let reached = delay + Self.shootDelay
            + Self.shootDuration * (0.55 * Double(leaflet.along) + 0.22)
        withAnimation(.spring(response: Self.leafletSettle, dampingFraction: 0.66).delay(reached)) {
            leafletScale[shoot.id][index] = 1
        }
        withAnimation(.easeOut(duration: 0.35).delay(reached)) {
            leafletOpacity[shoot.id][index] = 1
        }
    }

    /// The reverse, for a leaf the next stage does without. Eased rather than
    /// sprung: a leaf being given up should not bounce on the way out, and it
    /// leads its replacement slightly so the two are not on screen at full
    /// weight together.
    private func close(
        _ leaflet: SeedlingArt.Leaflet,
        of shoot: SeedlingArt.Shoot,
        index: Int,
        delay: Double
    ) {
        let reached = delay + Self.shootDelay
            + Self.shootDuration * (0.55 * Double(leaflet.along) + 0.22) - 0.2
        withAnimation(.easeInOut(duration: 0.45).delay(max(0, reached))) {
            leafletScale[shoot.id][index] = 0.05
            leafletOpacity[shoot.id][index] = 0
        }
    }
}

#Preview("Sprout") {
    SeedlingView()
        .frame(width: 320)
        .background(GardenPalette.parchment)
}

#Preview("Shoot") {
    SeedlingView(stage: .shoot)
        .frame(width: 320)
        .background(GardenPalette.parchment)
}

/// The canopy's top sprout's stalk: up from the fork, between the cotyledons,
/// drawn out to `progress` of its length. Animatable on both, like
/// `VectorStemShape`, so it rides the climbing fork and grows visibly.
struct SproutStalkShape: Shape {
    var extended: CGFloat
    var progress: Double

    var animatableData: AnimatablePair<CGFloat, Double> {
        get { AnimatablePair(extended, progress) }
        set { extended = newValue.first; progress = newValue.second }
    }

    func path(in rect: CGRect) -> Path {
        let w = rect.width, h = rect.height
        let fork = SeedlingArt.junction(extended: extended)
        let tip = SeedlingArt.sproutFullTip(extended: extended)
        // Sampled rather than one curve, so each point can be carried by the
        // climb's warp onto the drawing's leader.
        let base = CGPoint(x: fork.x, y: fork.y + 0.006)
        let control = CGPoint(x: (base.x + tip.x) / 2 + 0.006, y: (base.y + tip.y) / 2)
        let grown = CGFloat(min(max(progress, 0), 1))
        var path = Path()
        for step in 0...16 {
            let t = CGFloat(step) / 16 * grown
            let u = 1 - t
            let p = CGPoint(x: u * u * base.x + 2 * u * t * control.x + t * t * tip.x,
                            y: u * u * base.y + 2 * u * t * control.y + t * t * tip.y)
            let g = SeedlingArt.warped(p, extended: extended)
            let point = CGPoint(x: rect.minX + w * g.x, y: rect.minY + h * g.y)
            if step == 0 { path.move(to: point) } else { path.addLine(to: point) }
        }
        return path
    }
}
