#if WRITTEN_INTERNAL_RECALL
import SwiftUI

struct GardenDraw: Hashable {
    let owner: String
    let importID: UUID
}

struct GardenCardReveal: View {
    let load: () async throws -> ClaimReviewPage
    let onContinue: () -> Void

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var scenePhase
    @State private var reading: GardenReading?
    @State private var phase = Phase.waiting
    @State private var failed = false
    @State private var attempt = 0
    @AccessibilityFocusState private var readTitle: Bool
    private enum Phase { case waiting, lifting, back, turning, open }
    private var motion: Bool { !reduceMotion && scenePhase == .active }

    var body: some View {
        GeometryReader { proxy in
            let h = proxy.size.height
            let w = max(1, min(328, proxy.size.width-56, max(135, (h-222)*GardenArcana.ratio)))
            VStack(spacing: 0) {
                Spacer(minLength: 0)
                stage(width: w)
                Spacer(minLength: 8)
                message
                    .multilineTextAlignment(.center)
                    .padding(.horizontal, 22)
                    .frame(minHeight: 92)
                Spacer(minLength: 6)
                Button(action: onContinue) {
                    Text("Continue to Memories")
                        .font(.system(size: 16, weight: .medium))
                        .frame(maxWidth: 340, minHeight: 52)
                        .foregroundStyle(phase == .open ? GardenPalette.card : GardenPalette.softInk)
                        .background(phase == .open ? GardenPalette.ink : Color.clear, in: Capsule())
                        .contentShape(Capsule())
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("garden.card.continue")
                .padding(.horizontal, 26)
                .padding(.bottom, 12)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .background(GardenPalette.parchment.ignoresSafeArea())
        .accessibilityAddTraits(.isModal)
        .privacySensitive()
        .task(id: attempt) {
            do {
                let page = try await load()
                try Task.checkCancellation()
                reading = GardenReading.resolve(page)
            } catch {
                if !Task.isCancelled { failed = true }
            }
        }
        .task(id: phase) {
            if phase == .lifting {
                if !reduceMotion {
                    do { try await Task.sleep(for: .milliseconds(710)) } catch { return }
                }
                phase = .back
            } else if phase == .turning {
                do { try await Task.sleep(for: .milliseconds(reduceMotion ? 170 : 930)) } catch { return }
                withAnimation(.easeInOut(duration: 0.22)) { phase = .open }
                if motion { UIImpactFeedbackGenerator(style: .soft).impactOccurred() }
                readTitle = true
            }
        }
        // The two events may arrive in either order. Never turn an empty card.
        .task(id: phase == .back && reading != nil && scenePhase == .active) {
            guard phase == .back, reading != nil, scenePhase == .active else { return }
            withAnimation(reduceMotion ? .easeInOut(duration: 0.16)
                                        : .timingCurve(0.43, 0.03, 0.17, 1, duration: 0.92)) {
                phase = .turning
            }
        }
    }

    @ViewBuilder private var message: some View {
        if phase == .waiting {
            Button(action: reveal) {
                VStack(spacing: 10) {
                    Label("Shake to reveal", systemImage: "iphone.radiowaves.left.and.right")
                        .font(BrandFont.title(29).bold())
                        .lineLimit(1).minimumScaleFactor(0.63)
                    Text("Gently shake your phone or tap the rose to reveal your tarot card.")
                        .font(.system(size: 16)).foregroundStyle(GardenPalette.softInk)
                        .frame(maxWidth: 300)
                }
            }
            .buttonStyle(.plain)
            .foregroundStyle(GardenPalette.ink)
            .accessibilityHidden(true)
        } else if phase == .open, let reading {
            VStack(spacing: 8) {
                Text(reading.identity.portrait)
                    .font(BrandFont.title(31).bold())
                    .foregroundStyle(GardenPalette.ink)
                if reading.highlights.isEmpty {
                    Text("A keepsake from your garden. More answers can bring out a different card.")
                        .font(.system(size: 15))
                } else {
                    Text("Inspired by " + reading.highlights.map {
                        $0 == $0.uppercased() || $0.hasSuffix("-pop") ? $0 : $0.lowercased()
                    }.formatted(.list(type: .and)) + ".")
                        .font(.system(size: 16))
                }
            }
            .foregroundStyle(GardenPalette.softInk)
            .frame(maxWidth: 320)
            .accessibilityElement(children: .combine)
            .accessibilityLabel(([reading.identity.title, reading.identity.portrait] + reading.highlights).joined(separator: ". "))
            .accessibilityFocused($readTitle)
        } else if failed {
            VStack {
                Text("Your answers couldn’t load.")
                Button("Try again") { failed = false; attempt += 1 }
                    .frame(minHeight: 44)
            }
            .foregroundStyle(GardenPalette.ink)
        } else if phase == .back && reading == nil {
            ProgressView("Finding your card…")
        } else {
            Color.clear.frame(height: 1)
        }
    }

    private func stage(width: CGFloat) -> some View {
        let waiting = phase == .waiting
        let faceUp = phase == .turning || phase == .open
        return ZStack {
            if waiting {
                Button(action: reveal) {
                    RoseMedallion(animate: motion)
                        .frame(width: width, height: width*1.28)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .background { GardenShakeListener(onShake: reveal) }
                .accessibilityLabel("Shake your phone or double tap to reveal your tarot card")
                .accessibilityIdentifier("garden.card.reveal")
                .transition(reduceMotion ? .opacity : .scale(scale: 0.66).combined(with: .opacity))
            } else {
                ZStack {
                    GardenArcana(identity: nil)
                        .modifier(TurnFace(front: false, angle: faceUp ? 180 : 0, fade: reduceMotion))
                    if let reading {
                        GardenArcana(identity: reading.identity)
                            .modifier(TurnFace(front: true, angle: faceUp ? 180 : 0, fade: reduceMotion))
                    }
                }
                .shadow(color: GardenPalette.ink.opacity(0.20), radius: 16, y: 12)
                .shadow(color: GardenPalette.gold.opacity(0.10), radius: 3, y: 1)
                .transition(reduceMotion ? .opacity : .asymmetric(
                    insertion: .scale(scale: 0.24).combined(with: .offset(y: 56)).combined(with: .opacity),
                    removal: .opacity))
            }
        }
        .frame(width: width, height: width/GardenArcana.ratio)
    }

    private func reveal() {
        guard phase == .waiting, scenePhase == .active else { return }
        if motion { UIImpactFeedbackGenerator(style: .light).impactOccurred() }
        withAnimation(reduceMotion ? .easeInOut(duration: 0.17) : .spring(response: 0.58, dampingFraction: 0.79)) {
            phase = .lifting
        }
    }
}

private struct TurnFace: AnimatableModifier {
    let front: Bool
    var angle: Double
    let fade: Bool
    var animatableData: Double {
        get { angle }
        set { angle = newValue }
    }

    func body(content: Content) -> some View {
        let visibility = fade ? angle/180 : (angle >= 90 ? 1.0 : 0.0)
        content
            .opacity(front ? visibility : 1-visibility)
            .rotation3DEffect(.degrees(fade ? 0 : angle-(front ? 180 : 0)), axis: (0,1,0), perspective: 0.57)
    }
}

private struct RoseMedallion: View {
    let animate: Bool
    @State private var breathing = false

    var body: some View {
        ZStack {
            Canvas { graphics, size in
                let r = size.width*0.46
                graphics.translateBy(x: size.width/2, y: size.height*0.47)
                for offset: CGFloat in [0, 8] {
                    let circle = Path(ellipseIn: CGRect(x: -r-offset, y: -r-offset,
                                                        width: 2*(r+offset), height: 2*(r+offset)))
                    graphics.stroke(circle, with: .color(GardenPalette.gold.opacity(0.44)),
                                    style: StrokeStyle(lineWidth: 0.7, dash: offset == 0 ? [] : [1.5, 5]))
                }
                for i in 0..<12 {
                    let a = CGFloat(i) * .pi/6
                    let point = CGPoint(x: r*cos(a), y: r*sin(a))
                    graphics.draw(Text("✦").font(.system(size: i % 3 == 0 ? 24 : 12))
                        .foregroundColor(GardenPalette.gold), at: point)
                }
            }
            .scaleEffect(animate && breathing ? 1.04 : 0.97)
            .opacity(animate && !breathing ? 0.55 : 1)
            .animation(animate ? .easeInOut(duration: 1.8).repeatForever(autoreverses: true) : nil, value: breathing)
            .onAppear { breathing = animate }
            .onChange(of: animate) { breathing = $0 }
            ZStack {
                RoseTip(progress: 2)
                // In the garden these short stems belong to the sapling beneath
                // RoseTip. Here they connect the same leaf joints to the stalk.
                Canvas { graphics, size in
                    let s = size.width/360
                    graphics.scaleBy(x: s, y: s)
                    var path = Path()
                    path.move(to: CGPoint(x: 161, y: 376))
                    path.addQuadCurve(to: CGPoint(x: 180, y: 387), control: CGPoint(x: 168, y: 381))
                    path.move(to: CGPoint(x: 197, y: 372))
                    path.addQuadCurve(to: CGPoint(x: 180, y: 383), control: CGPoint(x: 189, y: 377))
                    graphics.stroke(path, with: .color(Color(red: 0.31, green: 0.38, blue: 0.19)), lineWidth: 1.9)
                }
            }
                .aspectRatio(0.9, contentMode: .fit)
                .scaleEffect(0.80)
                .offset(y: -6)
                .mask(LinearGradient(colors: [.black, .black, .clear],
                                     startPoint: .init(x: 0.5, y: 0.64), endPoint: .bottom))
        }
    }
}
#endif
