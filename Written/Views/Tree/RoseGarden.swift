import SwiftUI

/// The camera follows the same art coordinates as the lead stem. Keep the
/// original tree mounted so the canopy-to-sapling hand-off is uninterrupted.
struct RoseGarden: View {
    enum Stage: Int { case sapling, bud, bloom }
    static let approach: Double = 1.8
    static let opening: Double = 3.8
    private static let closeZoom: CGFloat = 3.35

    let skeleton: TreeSkeleton
    let growth: Double
    let stage: Stage
    let topGap: CGFloat
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.displayScale) private var displayScale

    var body: some View {
        GeometryReader { proxy in
            let rect = CGRect(origin: .zero, size: proxy.size)
            let unit = TreeGeometry.scale(in: rect) * SaplingArt.scale / 358
            // Bound the offscreen painting work on high-density screens. The
            // garden transform still uses the full zoom on every device.
            let resolution = min(Self.closeZoom, 740 / max(1, 360 * unit * displayScale))
            let focused = stage != .sapling
            let open = stage == .bloom
            // Span y = -255 ... 145 to include the two leaf attachments below the rose.
            let anchor = TreeGeometry.illustration(SaplingArt.canvasFraction(CGPoint(x: 638, y: -55)), in: rect)
            let center = TreeGeometry.illustration(
                SaplingArt.canvasFraction(CGPoint(x: 638, y: open ? -70 : -2)), in: rect)
            let zoom: CGFloat = focused ? (open ? 2.7 : Self.closeZoom) : 1
            let travel = CGPoint(x: focused ? zoom * (rect.midX - center.x) : 0,
                                 y: focused ? zoom * (rect.midY - center.y) - topGap / 2 : 0)
            let camera: Animation? = reduceMotion ? nil : .easeInOut(duration: open ? Self.opening : Self.approach)
            ZStack {
                TreeView(skeleton: skeleton, growth: growth)
                // The fixed leaves and stem are one transparent wash traced
                // from the original paths. Only its opacity changes.
                if skeleton.illustrated == .sapling, let tint = Rose.Wash.sapling {
                    Image(decorative: tint, scale: 2)
                        .resizable()
                        .interpolation(.high)
                        .frame(width: unit * 800, height: unit * 840)
                        .position(TreeGeometry.illustration(
                            SaplingArt.canvasFraction(CGPoint(x: 620, y: 500)), in: rect))
                        .opacity(open ? 1 : 0)
                        .animation(camera, value: stage)
                        .allowsHitTesting(false)
                        .accessibilityHidden(true)
                        .onAppear {
                            DispatchQueue.global(qos: .utility).async {
                                _ = Rose.Wash.glazes
                            }
                        }
                }
                // The tip and sapling share one transform throughout the pan.
                // Paint in the same transaction so leaves stay pinned during the zoom.
                RoseTip(progress: CGFloat(stage.rawValue), onSapling: true)
                    .frame(width: unit * 360 * resolution, height: unit * 400 * resolution)
                    .anchorPreference(key: RoseTipBounds.self, value: .bounds) { stage == .bud ? $0 : nil }
                    .scaleEffect(1 / resolution)
                    .position(anchor)
                    .animation(reduceMotion ? nil : .linear(duration: open ? Self.opening : Self.approach),
                               value: stage)
                    .allowsHitTesting(false)
                    .accessibilityElement(children: .ignore)
                    .accessibilityLabel(open ? "Rose in bloom" : "Rosebud")
                    .accessibilityIdentifier(open ? "garden.rose" : "garden.bud")
                    .accessibilityHidden(!focused)
            }
            .frame(width: rect.width, height: rect.height)
            .scaleEffect(zoom)
            .position(x: rect.midX + travel.x, y: rect.midY + travel.y)
            .animation(camera, value: stage)
            .overlay(alignment: .bottom) {
                LinearGradient(colors: [GardenPalette.parchment.opacity(0), GardenPalette.parchment],
                               startPoint: .top, endPoint: .bottom)
                    .frame(width: rect.width * 3, height: rect.height * 0.18)
                    .opacity(focused ? 1 : 0)
                    .allowsHitTesting(false)
            }
        }
        // Preserve the original illustration's deliberate overflow. During a
        // close-up, keep enlarged leaves out of the connection rows below.
        .clipShape(GardenWindow())
    }

    private struct GardenWindow: Shape {
        func path(in rect: CGRect) -> Path {
            Path(CGRect(x: -rect.width, y: -rect.height, width: rect.width * 3, height: rect.height * 2))
        }
    }
}

/// Resolves the original artboard through the garden's zoom and pan.
struct RoseTipBounds: PreferenceKey {
    static var defaultValue: Anchor<CGRect>? { nil }

    static func reduce(value: inout Anchor<CGRect>?, nextValue: () -> Anchor<CGRect>?) {
        value = nextValue() ?? value
    }
}

struct RoseTip: View, Animatable, Equatable {
    var progress: CGFloat
    var onSapling = false
    var animatableData: CGFloat {
        get { progress }
        set { progress = newValue }
    }

    var body: some View {
        let value = progress
        Canvas { graphics, size in
            guard value > 0 else { return }
            graphics.withCGContext { context in
                let unit = size.width / 360
                context.scaleBy(x: unit, y: unit)
                context.translateBy(x: 180 - Rose.junction.x, y: 255)
                Rose.draw(on: context, bud: min(1, value), bloom: max(0, value - 1), onSapling: onSapling)
            }
        }
    }
}
