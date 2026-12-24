#if WRITTEN_INTERNAL_RECALL
import SwiftUI
import UIKit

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
    @State private var phase = GardenFilmPhase.introduction
    @State private var filmFailed = false
    @State private var loadFailed = false
    @State private var attempt = 0
    @State private var showingStickers = false
    @AccessibilityFocusState private var titleFocused: Bool

    private var useFilm: Bool { !reduceMotion && !filmFailed && phase != .finished }

    var body: some View {
        ZStack {
            if useFilm {
                GardenFilm(phase: phase, front: reading.map(front), onReveal: reveal,
                           onFinish: finish, onFailure: { filmFailed = true })
            } else {
                still
            }
            controls
        }
        .accessibilityAddTraits(.isModal)
        .privacySensitive()
        .task(id: attempt) {
            do {
                let page = try await load()
                try Task.checkCancellation()
                reading = GardenReading.resolve(page)
            } catch {
                if !Task.isCancelled { loadFailed = true }
            }
        }
        .task(id: !useFilm && scenePhase == .active && reading != nil) {
            if !useFilm && scenePhase == .active && reading != nil { finish() }
        }
        .onChange(of: phase) { next in
            if next == .finished { titleFocused = true }
        }
    }

    private func reveal() {
        if phase == .introduction { phase = .opening }
    }

    private func finish() {
        guard phase != .finished, reading != nil else { return }
        withAnimation(reduceMotion ? nil : .easeOut(duration: 0.22)) { phase = .finished }
        if !reduceMotion && scenePhase == .active { UIImpactFeedbackGenerator(style: .soft).impactOccurred() }
    }

    private func front(_ reading: GardenReading) -> GardenFront {
        GardenFront(identity: reading.identity)
    }

    @ViewBuilder private var controls: some View {
        if useFilm && phase == .introduction {
            VStack {
                Spacer()
                HStack {
                    Spacer()
                    Button("Skip", action: reveal)
                        .font(.system(size: 15, weight: .medium))
                        .padding(.horizontal, 20).frame(minHeight: 44)
                        .background(.black.opacity(0.5), in: Capsule())
                        .accessibilityLabel("Skip to the card reveal")
                        .accessibilityIdentifier("garden.card.skip")
                }
            }
            .foregroundStyle(.white).padding(16)
        } else if phase != .finished {
            if loadFailed {
                VStack(spacing: 12) {
                    Text("Your answers couldn’t load.")
                    Button("Try again") { loadFailed = false; attempt += 1 }
                    Button("Continue to Memories", action: onContinue)
                }
                .padding(20)
                .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 16))
            } else if reading == nil {
                ProgressView("Finding your card…")
                    .padding(16).background(.regularMaterial, in: Capsule())
            }
        }
    }

    private var still: some View {
        GeometryReader { proxy in
            if phase == .finished, let reading {
                let width = min(132, max(90, proxy.size.height * 0.17))
                ScrollView {
                    VStack(spacing: -16) {
                        front(reading)
                            .frame(width: width, height: width / GardenFront.ratio)
                            .rotationEffect(.degrees(-5))
                            .shadow(color: GardenPalette.ink.opacity(0.14), radius: 5, y: 3)
                            .zIndex(1)
                            .accessibilityHidden(true)
                        ToonNotebook(reading: reading, showingStickers: $showingStickers, reduceMotion: reduceMotion)
                            .accessibilityFocused($titleFocused)
                    }
                    .frame(maxWidth: 340)
                    .padding(.horizontal, 22)
                    .padding(.vertical, 18)
                    .frame(maxWidth: .infinity, minHeight: max(0, proxy.size.height - 78))
                }
                .safeAreaInset(edge: .bottom, spacing: 0) {
                    Button("Continue to Memories", action: onContinue)
                        .buttonStyle(PressShrinkButtonStyle(fill: GardenPalette.ink, foreground: GardenPalette.card))
                        .frame(maxWidth: 340)
                        .padding(.horizontal, 22)
                        .padding(.top, 12)
                        .padding(.bottom, 12)
                        .frame(maxWidth: .infinity)
                        .background(GardenPalette.parchment)
                        .accessibilityIdentifier("garden.card.continue")
                }
            }
        }
        .background(GardenPalette.parchment.ignoresSafeArea())
    }
}

private struct NotebookTurnCorner: View {
    let animated: Bool
    @State private var lifted = false

    var body: some View {
        Canvas { context, size in
            let bottom = CGPoint(x: 0, y: size.height)
            let right = CGPoint(x: size.width, y: 0)
            var underneath = Path()
            underneath.move(to: bottom)
            underneath.addLine(to: right)
            underneath.addArc(tangent1End: CGPoint(x: size.width, y: size.height),
                              tangent2End: bottom, radius: 4)
            underneath.closeSubpath()
            context.fill(underneath, with: .color(Color(red: 0.97, green: 0.83, blue: 0.87)))

            var fold = Path()
            fold.move(to: bottom)
            fold.addLine(to: right)
            fold.addQuadCurve(to: CGPoint(x: 11, y: 11), control: CGPoint(x: 29, y: 12))
            fold.addQuadCurve(to: bottom, control: CGPoint(x: 13, y: 29))
            fold.closeSubpath()
            var shadow = context
            shadow.addFilter(.shadow(color: GardenPalette.ink.opacity(0.23), radius: 2, x: -1, y: -1))
            shadow.fill(fold, with: .color(.white))
            context.fill(fold, with: .linearGradient(
                Gradient(colors: [.white, GardenPalette.card, Color(white: 0.74)]),
                startPoint: CGPoint(x: 11, y: 11), endPoint: CGPoint(x: 24, y: 24)))

            var arrow = Path()
            arrow.move(to: CGPoint(x: 41, y: 24))
            arrow.addQuadCurve(to: CGPoint(x: 25, y: 38), control: CGPoint(x: 40, y: 38))
            arrow.addLine(to: CGPoint(x: 30, y: 33))
            arrow.move(to: CGPoint(x: 25, y: 38))
            arrow.addLine(to: CGPoint(x: 31, y: 42))
            context.stroke(arrow, with: .color(GardenPalette.ink.opacity(0.76)),
                           style: StrokeStyle(lineWidth: 1.7, lineCap: .round, lineJoin: .round))
        }
        .frame(width: 48, height: 48)
        .scaleEffect(animated && lifted ? 1 : 0.76, anchor: .bottomTrailing)
        .frame(width: 56, height: 56, alignment: .bottomTrailing)
        .allowsHitTesting(false)
        .accessibilityHidden(true)
        .task(id: animated) {
            lifted = false
            guard animated else { return }
            do {
                try await Task.sleep(for: .seconds(0.45))
                while !Task.isCancelled {
                    withAnimation(.easeOut(duration: 0.38)) { lifted = true }
                    try await Task.sleep(for: .seconds(0.65))
                    withAnimation(.easeInOut(duration: 0.5)) { lifted = false }
                    try await Task.sleep(for: .seconds(2.35))
                }
            } catch { /* SwiftUI cancels this pulse when the page leaves the screen. */ }
        }
    }
}

struct ToonNotebook: View {
    let reading: GardenReading
    @Binding var showingStickers: Bool
    let reduceMotion: Bool
    @State private var turningPage = false
    @Environment(\.scenePhase) private var scenePhase
    @ScaledMetric(relativeTo: .body) private var ruleSpacing: CGFloat = 25

    private var meaning: String {
        switch reading.identity {
        case .gunner: return "Gunner is the friend who puts in the hours and comes back tomorrow to try again."
        case .nomad: return "Nomad is the friend who takes the long way home to see what’s around the next corner."
        }
    }

    private var note: some View {
        VStack(alignment: .leading, spacing: ruleSpacing * 0.65) {
            Text(reading.identity.title)
                .font(.custom("Noteworthy-Light", size: 28, relativeTo: .title))
            Text(meaning)
            if !reading.highlights.isEmpty {
                let themes = reading.highlights.map {
                    $0.prefix(2).allSatisfy(\.isUppercase) ? $0 : $0.lowercased()
                }.formatted(.list(type: .and))
                Text("Your answers about \(themes) brought \(reading.identity.title) to mind.")
            }
            Text("With love,\nWritten")
        }
        .font(.custom("Noteworthy-Light", size: 17, relativeTo: .body))
        .foregroundStyle(GardenPalette.ink)
        .fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.leading, 38)
        .padding(.trailing, 18)
        .padding(.vertical, 26)
        .background {
            Canvas { context, size in
                var rules = Path()
                for y in stride(from: 26 + ruleSpacing, to: size.height - 12, by: ruleSpacing) {
                    rules.move(to: CGPoint(x: 15, y: y))
                    rules.addLine(to: CGPoint(x: size.width - 10, y: y))
                }
                context.stroke(rules, with: .color(.gray.opacity(0.25)), lineWidth: 0.6)
            }
            .background(Color(red: 1, green: 0.996, blue: 0.98), in: RoundedRectangle(cornerRadius: 4))
        }
    }

    private var stickers: some View {
        VStack(alignment: .leading, spacing: 18) {
            Text("Your stickers")
                .font(.custom("Noteworthy-Light", size: 28, relativeTo: .title))
            VStack(spacing: 16) {
                HStack(spacing: 18) {
                    blankSticker(Circle(), angle: 0)
                    blankSticker(RoundedRectangle(cornerRadius: 8), angle: 7)
                }
                HStack(spacing: 18) {
                    blankSticker(Capsule(), angle: -10)
                    blankSticker(Ellipse(), angle: -6)
                }
            }
            .aspectRatio(1.45, contentMode: .fit)
            .accessibilityHidden(true)
        }
        .foregroundStyle(GardenPalette.ink)
        .padding(.leading, 38)
        .padding(.trailing, 22)
        .padding(.vertical, 30)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .accessibilityLabel("Your sticker collection. Four empty sticker spaces.")
    }

    private func blankSticker(_ shape: some InsettableShape, angle: Double) -> some View {
        shape.fill(GardenPalette.parchment)
            .overlay(shape.strokeBorder(Color.white, lineWidth: 3))
            .shadow(color: GardenPalette.ink.opacity(0.12), radius: 1, y: 1)
            .rotationEffect(.degrees(angle))
    }

    private func returnToNote() {
        withAnimation(reduceMotion ? nil : .easeOut(duration: 0.24)) { showingStickers = false }
    }

    private func sheet(stickerPage: Bool) -> some View {
        ZStack(alignment: .bottomTrailing) {
            Group {
                if stickerPage { stickers } else { note }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .background(Color(red: 1, green: 0.996, blue: 0.98))
            .accessibilityElement(children: .combine)
            .accessibilityAction(named: Text(stickerPage ? "Return to your note" : "Turn to your sticker collection")) {
                if stickerPage { returnToNote() } else { showingStickers = true }
            }

            if !stickerPage {
                let corner = NotebookTurnCorner(animated: !reduceMotion && scenePhase == .active)
                if reduceMotion {
                    Button { showingStickers = true } label: {
                        corner.contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Turn to your sticker collection")
                } else {
                    corner
                }
            }
        }
    }

    var body: some View {
        // Size both sheets to the longer one so the binding stays still during a turn.
        ZStack { note; stickers }
            .fixedSize(horizontal: false, vertical: true)
            .hidden()
            .accessibilityHidden(true)
            .overlay {
                ZStack {
                    if showingStickers {
                        sheet(stickerPage: true)
                            .contentShape(Rectangle())
                            .simultaneousGesture(DragGesture(minimumDistance: 18).onEnded { drag in
                                let dx = drag.translation.width
                                if dx >= 40, dx > abs(drag.translation.height) { returnToNote() }
                            })
                            .transition(.asymmetric(insertion: .identity, removal: .move(edge: .trailing)))
                            .zIndex(1)
                    } else if reduceMotion {
                        sheet(stickerPage: false)
                    } else {
                        NotebookPageCurl(turning: $turningPage, first: sheet(stickerPage: false), second: sheet(stickerPage: true)) {
                            showingStickers = true
                        }
                        .overlay {
                            // Lift the curl's gray midtones while preserving paper white and ink black.
                            Color.white.blendMode(.overlay)
                                .opacity(turningPage ? 0.72 : 0)
                                .animation(.easeOut(duration: 0.12), value: turningPage)
                                .allowsHitTesting(false)
                                .accessibilityHidden(true)
                        }
                        .onDisappear { turningPage = false }
                        .transition(.identity)
                    }
                }
            }
        .clipShape(RoundedRectangle(cornerRadius: 4))
        .padding(6)
        .background(Color.pink.opacity(0.16), in: RoundedRectangle(cornerRadius: 10))
        .overlay(alignment: .leading) {
            Canvas { context, size in
                let rail = CGRect(x: 0, y: 0, width: 6, height: size.height)
                context.fill(Path(roundedRect: rail, cornerRadius: 3), with: .color(.white.opacity(0.75)))
                for y in stride(from: CGFloat(10), to: size.height - 5, by: 20) {
                    let hole = Path(ellipseIn: CGRect(x: 17, y: y, width: 6, height: 6))
                    context.fill(hole, with: .color(.gray.opacity(0.42)))
                    let ring = Path(ellipseIn: CGRect(x: 2, y: y, width: 18, height: 5))
                    context.stroke(ring, with: .color(.gray.opacity(0.5)), lineWidth: 2.5)
                    context.stroke(ring, with: .color(.white.opacity(0.9)), lineWidth: 1.4)
                }
            }
            .frame(width: 24)
            .allowsHitTesting(false)
            .accessibilityHidden(true)
        }
    }
}
#endif
