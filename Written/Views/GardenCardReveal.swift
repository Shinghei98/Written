#if WRITTEN_INTERNAL_RECALL
import SwiftUI
import UIKit

struct GardenDraw: Hashable {
    let owner: String
    let importID: UUID
}

struct GardenCardReveal: View {
    var artwork: UIImage? = nil
    let load: () async throws -> ClaimReviewPage
    let onContinue: () -> Void

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var scenePhase
    @State private var reading: GardenReading?
    @State private var phase = GardenFilmPhase.introduction
    @State private var filmFailed = false
    @State private var loadFailed = false
    @State private var attempt = 0
    @AccessibilityFocusState private var focus: Focus?
    private enum Focus { case reveal, title }

    private var useFilm: Bool { !reduceMotion && !filmFailed && phase != .finished }

    var body: some View {
        ZStack {
            if useFilm {
                GardenFilm(phase: phase, front: reading.map(front), onHold: hold,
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
        .task(id: !useFilm && scenePhase == .active && (reading != nil || phase == .introduction)) {
            guard !useFilm, scenePhase == .active else { return }
            if phase == .introduction { hold() }
            else if phase == .opening && reading != nil { finish() }
        }
        .onChange(of: phase) { next in
            if next == .held { focus = .reveal }
            else if next == .finished { focus = .title }
        }
    }

    private func hold() {
        if phase == .introduction { phase = .held }
    }

    private func openCard() {
        guard phase == .held, scenePhase == .active else { return }
        phase = .opening
        if !useFilm && reading != nil { finish() }
    }

    private func finish() {
        guard phase == .opening, reading != nil else { return }
        withAnimation(reduceMotion ? nil : .easeOut(duration: 0.22)) { phase = .finished }
        if !reduceMotion && scenePhase == .active { UIImpactFeedbackGenerator(style: .soft).impactOccurred() }
    }

    private func front(_ reading: GardenReading) -> GardenFront {
        GardenFront(identity: reading.identity, artwork: artwork)
    }

    @ViewBuilder private var controls: some View {
        if phase == .introduction {
            VStack {
                Spacer()
                HStack {
                    Spacer()
                    Button("Skip", action: hold)
                        .font(.system(size: 15, weight: .medium))
                        .padding(.horizontal, 20).frame(minHeight: 44)
                        .background(.black.opacity(0.5), in: Capsule())
                        .accessibilityLabel("Skip to the closed card")
                        .accessibilityIdentifier("garden.card.skip")
                }
            }
            .foregroundStyle(.white).padding(16)
        } else if phase == .held || phase == .opening {
            if loadFailed {
                VStack(spacing: 12) {
                    Text("Your answers couldn’t load.")
                    Button("Try again") { loadFailed = false; attempt += 1 }
                    Button("Continue to Memories", action: onContinue)
                }
                .padding(20)
                .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 16))
            } else if phase == .held {
                Button(action: openCard) {
                    VStack {
                        Spacer()
                        Text("Tap to reveal")
                            .font(.system(size: 16, weight: .medium))
                            .padding(.horizontal, 22).frame(minHeight: 48)
                            .foregroundStyle(.white)
                            .background(.black.opacity(0.6), in: Capsule())
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .padding(.bottom, 16)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Reveal your card")
                .accessibilityIdentifier("garden.card.reveal")
                .accessibilityFocused($focus, equals: .reveal)
            } else if reading == nil {
                ProgressView("Finding your card…")
                    .padding(16).background(.regularMaterial, in: Capsule())
            }
        }
    }

    private var still: some View {
        GeometryReader { proxy in
            let height = proxy.size.height
            let width = max(1, min(328, proxy.size.width - 56, max(135, (height - 222) * GardenArcana.ratio)))
            VStack(spacing: 0) {
                Spacer(minLength: 0)
                Group {
                    if phase == .finished, let reading { front(reading) }
                    else { GardenArcana(identity: nil) }
                }
                .frame(width: width, height: width / GardenArcana.ratio)
                .shadow(color: GardenPalette.ink.opacity(0.20), radius: 16, y: 12)
                Spacer(minLength: 8)
                if phase == .finished, let reading {
                    VStack(spacing: 8) {
                        Text(reading.identity.portrait).font(BrandFont.title(31).bold()).foregroundStyle(GardenPalette.ink)
                        if reading.highlights.isEmpty {
                            Text("A keepsake from your garden. More answers can bring out a different card.")
                                .font(.system(size: 15))
                        } else {
                            Text("Inspired by " + reading.highlights.map {
                                $0 == $0.uppercased() || $0.hasSuffix("-pop") ? $0 : $0.lowercased()
                            }.formatted(.list(type: .and)) + ".").font(.system(size: 16))
                        }
                    }
                    .frame(maxWidth: 320, minHeight: 92)
                    .foregroundStyle(GardenPalette.softInk)
                    .multilineTextAlignment(.center)
                    .accessibilityElement(children: .combine)
                    .accessibilityLabel(([reading.identity.title, reading.identity.portrait] + reading.highlights).joined(separator: ". "))
                    .accessibilityFocused($focus, equals: .title)
                    Spacer(minLength: 6)
                    Button(action: onContinue) {
                        Text("Continue to Memories")
                            .font(.system(size: 16, weight: .medium))
                            .frame(maxWidth: 340, minHeight: 52)
                            .foregroundStyle(GardenPalette.card)
                            .background(GardenPalette.ink, in: Capsule())
                    }
                    .buttonStyle(.plain)
                    .accessibilityIdentifier("garden.card.continue")
                    .padding(.horizontal, 26).padding(.bottom, 12)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .background(GardenPalette.parchment.ignoresSafeArea())
    }
}
#endif
