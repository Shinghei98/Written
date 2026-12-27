#if WRITTEN_INTERNAL_RECALL && !WRITTEN_CAMPUS_PROFILE
import SwiftUI

struct StickerShareOffer: View {
    let openingStory: Bool
    var isPresented = true
    var accessibilityID = "stickers.offer"
    let action: () -> Void

    private static let heading = "Limited offer"
    private static let message = "Share on Instagram for free stickers!"
    private static let weekInMinutes = 7 * 24 * 60
    // A device-local clock for the pilot. Checkout determines the discount separately.
    @AppStorage("written.stickerShareOffer.previewStart") private var previewStart: Double = 0

    var body: some View {
        if isPresented {
            activeOffer
        } else {
            // Measure the same type and clock without exposing a button on the note page.
            label(minutes: Self.weekInMinutes).hidden().accessibilityHidden(true)
        }
    }

    private var activeOffer: some View {
        let start = previewStart > 0 ? Date(timeIntervalSince1970: previewStart) : Date.now
        return TimelineView(.periodic(from: start, by: 60)) { tick in
            let elapsed = max(0, tick.date.timeIntervalSince(start))
            let minutes = max(0, Self.weekInMinutes - Int(elapsed / 60))
            Button(action: action) {
                label(minutes: minutes)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("\(Self.heading). \(Self.message)")
            .accessibilityValue("Preview countdown, \(Duration.seconds(minutes * 60).formatted(.units(allowed: [.days, .hours, .minutes], width: .wide))) remaining")
            .accessibilityHint("Opens your sticker page in Instagram Stories.")
            .accessibilityIdentifier(accessibilityID)
        }
        .onAppear {
            if previewStart == 0 { previewStart = Date.now.timeIntervalSince1970 }
        }
    }

    private func label(minutes: Int) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 0) {
                heading
                clock(minutes).padding(.leading, 6)
                Spacer(minLength: 6)
                shareSymbol.fixedSize()
            }
            Text(Self.message)
                .font(BrandFont.body(13)).tracking(-0.15)
                .lineLimit(1)
                .minimumScaleFactor(0.75)
                .allowsTightening(true)
                .fixedSize(horizontal: false, vertical: true)
        }
        .multilineTextAlignment(.leading)
        .foregroundStyle(GardenPalette.ink)
        .padding(.horizontal, 14).padding(.vertical, 12)
        .background {
            let tab = RoundedRectangle(cornerRadius: 21, style: .continuous)
            tab.fill(GardenPalette.card)
                .overlay {
                    tab.fill(LinearGradient(colors: [GardenPalette.badgeGold.opacity(0.20),
                                                     GardenPalette.badgeGold.opacity(0.36)],
                                            startPoint: .topLeading, endPoint: .bottomTrailing))
                }
                .overlay { tab.strokeBorder(GardenPalette.badgeGold.opacity(0.36), lineWidth: 0.7) }
        }
    }

    private var heading: some View {
        Text(Self.heading)
            .font(.custom("AvenirNext-Heavy", size: 20, relativeTo: .headline))
            .tracking(-0.6)
            .fixedSize(horizontal: false, vertical: true)
    }

    @ViewBuilder private var shareSymbol: some View {
        if openingStory {
            ProgressView().controlSize(.small)
        } else {
            Image(systemName: "square.and.arrow.up").font(.title3.weight(.semibold))
        }
    }

    private func clock(_ minutes: Int) -> some View {
        HStack(spacing: 3) {
            FlipTile(number: minutes / (24 * 60), unit: "D")
            FlipTile(number: minutes / 60 % 24, unit: "H")
            FlipTile(number: minutes % 60, unit: "M")
        }
        .fixedSize()
    }
}

private struct FlipTile: View {
    let number: Int
    let unit: String
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @ScaledMetric(relativeTo: .caption) private var digitSize: CGFloat = 12.5

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: 4, style: .continuous)
        HStack(alignment: .firstTextBaseline, spacing: 1) {
            ZStack {
                Text(verbatim: String(format: "%02d", number))
                    .font(.system(size: digitSize, weight: .bold, design: .rounded)).monospacedDigit()
                    .fixedSize()
                    .id(number)
                    .transition(.asymmetric(
                        insertion: .modifier(active: FlapTurn(angle: -88), identity: FlapTurn(angle: 0)),
                        removal: .modifier(active: FlapTurn(angle: 88), identity: FlapTurn(angle: 0))
                    ))
            }
            .frame(width: ceil(digitSize * 1.42))
            Text(verbatim: unit).font(.system(size: digitSize * 0.64, weight: .bold))
        }
        .padding(.horizontal, 2.5)
        .frame(height: digitSize * 1.6)
        .background {
            VStack(spacing: 0) {
                GardenPalette.badgeGold.opacity(0.62)
                GardenPalette.badgeGold.opacity(0.83)
            }
            .clipShape(shape)
        }
        .overlay { Rectangle().fill(GardenPalette.ink.opacity(0.18)).frame(height: 0.5) }
        .overlay { shape.strokeBorder(GardenPalette.gold.opacity(0.45), lineWidth: 0.5) }
        .animation(reduceMotion ? nil : .easeInOut(duration: 0.32), value: number)
    }
}

private struct FlapTurn: AnimatableModifier {
    var angle: Double
    var animatableData: Double {
        get { angle }
        set { angle = newValue }
    }
    func body(content: Content) -> some View {
        content.rotation3DEffect(.degrees(angle), axis: (x: 1, y: 0, z: 0), perspective: 0.45)
    }
}
#endif
