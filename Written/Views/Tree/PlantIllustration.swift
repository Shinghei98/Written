import SwiftUI

/// What the garden draws for an illustrated stage.
///
/// Every stage is the vector plant `SeedlingView` grows, except the **sapling**,
/// which is the designer's own artwork drawn as-is (`SaplingArt`): asked to be
/// identical to their PDF, and no parametric redraw is identical. The two are
/// cross-faded rather than swapped.
///
/// **One `SeedlingView`, never rebuilt** — the same rule as `TreeView`: it has
/// to survive stage changes to grow into them. While the sapling shows it is
/// held at the canopy and hidden, so leaving the sapling for the crown grows the
/// plant from the canopy while the art fades out.
///
/// The fade runs on its own state, set inside its own `withAnimation`, so it
/// cannot leak an implicit animation into the plant's growth.
struct PlantIllustration: View {
    var stage: SeedlingStage
    @State private var artShown: Double = 0

    var body: some View {
        ZStack {
            // **Grows toward the artwork rather than waiting under it**
            // (owner, 2026-11-27): the climb to the sapling thickens the stem,
            // lengthens the petioles and enlarges the leaves toward the
            // drawing (`SeedlingArt.saplingMorph`), and the drawing fades in
            // over the second half of it, so growth lands on the art.
            SeedlingView(stage: stage)
                .opacity(1 - artShown)
            SaplingArt()
                .opacity(artShown)
                .allowsHitTesting(false)
        }
        .aspectRatio(SeedlingView.aspectRatio, contentMode: .fit)
        .onAppear {
            artShown = stage == .sapling ? 1 : 0
#if DEBUG
            if DebugLaunch.hidesSaplingArt { artShown = 0 }
#endif
        }
        .onChange(of: stage) { new in
#if DEBUG
            if DebugLaunch.hidesSaplingArt { return }
#endif
            if new == .sapling {
                // After the climb (`saplingClimbDuration`): by then `SeedlingView` is drawing
                // this same drawing exactly (`WarpedSaplingArt` at its end), so
                // handing over to the PDF changes nothing visible.
                // **Swapped, not faded.** Two identical images cross-faded
                // composite to less ink than one (coverage 1 − a(1 − a)), and
                // fading the plant's layer made its off-thread canvas repaint
                // — measured as the whole drawing lightening in one frame. The
                // warped drawing is the drawing exactly by now (same ink to a
                // hundredth), so an instant swap changes no pixel.
                Task { @MainActor in
                    try? await Task.sleep(nanoseconds: UInt64((SeedlingView.saplingClimbDuration + 0.1) * 1_000_000_000))
                    guard stage == .sapling else { return }
                    artShown = 1
                }
            } else {
                // Leaving it: `SeedlingView` is drawing the same drawing at that
                // moment and warps it back, so the PDF can go at once.
                artShown = 0
            }
        }
    }
}

/// The sapling: the designer's vector artwork (`PlantSapling`, their PDF
/// rebuilt without its ivory background and checked pixel-identical to it),
/// registered into the plant's 358×330 canvas.
///
/// **Registration, measured off the artwork** (1254-unit square): its stem
/// meets the mound at x 616 and its ground line is at y 1140; those land on
/// `SeedlingArt.stemBase.x` and the ground line `VectorMound` draws at 0.80.
/// The scale is set by headroom, not by the mound: its top, at y 68, lands 90
/// units above the canvas, inside the room measured above the canopy in the
/// garden. Its own mound is drawn smaller than `VectorMound` at that scale —
/// it is their drawing, kept as drawn.
struct SaplingArt: View {
    /// **The shorter-stem version since 2026-11-27**
    /// (`written-plant-stage-4b-simple-veins.svg`, rendered to PDF by WebKit
    /// without its ivory background): every leaf and branch identical to the
    /// first artwork, the stem 111 units shorter below them, so the canvas is
    /// 1142 tall instead of 1254 and the stem meets the mound 111 higher. The
    /// foot is still what is registered, so the whole plant sits that much
    /// lower in the garden — the headroom the owner asked for.
    static let artWidth: CGFloat = 1254
    static let artHeight: CGFloat = 1142
    static let scale: CGFloat = 0.33
    static let stemFoot = CGPoint(x: 616, y: 1029)
    /// Top-left of the artwork in canvas units.
    static var origin: CGPoint {
        CGPoint(
            x: SeedlingArt.stemBase.x * 358 - stemFoot.x * scale,
            y: 0.800 * 330 - stemFoot.y * scale
        )
    }

    /// A point on the artwork (its own 1254-unit space) as a fraction of the
    /// plant canvas — the coordinates `TreeGeometry.illustration` takes — so a
    /// badge can be pinned to a leaf in the drawing and move with it.
    static func canvasFraction(_ art: CGPoint) -> CGPoint {
        CGPoint(x: (origin.x + art.x * scale) / 358, y: (origin.y + art.y * scale) / 330)
    }

    /// Where each badge sits on the sapling, pinned to its growth in the
    /// artwork (art units) — all six, since the shoots the other four are
    /// placed by belong to the drawing this stage replaces. **Games** beside the
    /// young pair at the top of the leader, **pets** beside the new upper leaves
    /// of the right-hand cluster; the four others beside the growth they had
    /// at the canopy: the cotyledon (events), the upper-left cluster
    /// (Interests), the lower-left (Lifestyle) and the lower right (Media).
    ///
    /// The three on the right came in 50 art units (owner, 2026-11-28): at
    /// x 1090–1110 they reached the edge of the screen.
    static func badgeAnchor(for modality: Modality) -> CGPoint? {
        let art: CGPoint
        switch modality {
        // Moved straight left to sit just right of the top sprout (owner,
        // 2026-11-27); it was at x 945.
        case .personality: return nil // The flower occupies the tip.
        case .games: art = CGPoint(x: 800, y: 45)
        case .plans: art = CGPoint(x: 1060, y: 225)
        case .pets: art = CGPoint(x: 1040, y: 480)
        case .media: art = CGPoint(x: 1040, y: 775)
        case .music: art = CGPoint(x: 120, y: 400)
        case .lifestyle: art = CGPoint(x: 140, y: 800)
        }
        return canvasFraction(art)
    }

    var body: some View {
        GeometryReader { geometry in
            let unit = geometry.size.width / 358
            let width = Self.artWidth * Self.scale * unit
            let height = Self.artHeight * Self.scale * unit
            Image("PlantSapling")
                .resizable()
                .interpolation(.high)
                .frame(width: width, height: height)
                .position(x: Self.origin.x * unit + width / 2, y: Self.origin.y * unit + height / 2)
        }
    }
}
