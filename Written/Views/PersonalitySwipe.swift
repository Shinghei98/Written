#if WRITTEN_INTERNAL_RECALL
import Foundation

/// Distance commits a deliberate drag. A shorter flick needs a prediction
/// along the same axis. Upward and ambiguous diagonal drags cancel.
struct PersonalitySwipe {
    let width: CGFloat
    var threshold: CGFloat { width * 0.27 }

    func direction(_ drag: CGSize) -> PersonalityAnswer? {
        if drag.height > abs(drag.width) * 1.3 { return .neutral }
        guard abs(drag.width) > abs(drag.height) * 1.3 else { return nil }
        return drag.width > 0 ? .yes : .no
    }

    func answer(translation: CGSize, predicted: CGSize) -> PersonalityAnswer? {
        guard let value = direction(translation) else { return nil }
        let distance = value == .neutral ? translation.height : abs(translation.width)
        let projected = value == .neutral ? predicted.height : predicted.width * (value == .yes ? 1 : -1)
        guard projected > 0 else { return nil }
        let flick = distance >= width * 0.08 && projected >= width * 0.46 && direction(predicted) == value
        return distance >= threshold || flick ? value : nil
    }
}

#if os(iOS)
import SwiftUI

/// Only the current question and possible successors travel up to the overlay.
/// The reader and the answer queue stay mounted in the garden.
struct PersonalityReview: PreferenceKey {
    static var defaultValue: Self? { nil }
    static func reduce(value: inout Self?, nextValue: () -> Self?) {
        if let next = nextValue() { value = next }
    }

    static let duration = 0.24
    let importID: UUID
    let inBloom: Bool
    let question: PersonalityQuestion
    let nextIfNo: PersonalityQuestion?
    let nextIfYes: PersonalityQuestion?
    let nextIfNeutral: PersonalityQuestion?
    let failed: Bool
    let departing: PersonalityAnswer?
    let answer: (PersonalityAnswer) -> Void
    let close: () -> Void
}

struct PersonalitySwipeView: View {
    let review: PersonalityReview

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @GestureState(resetTransaction: Transaction(animation: .spring(response: 0.34, dampingFraction: 0.81)))
    private var drag: CGSize = .zero

    private static let yes = Color(red: 0.17, green: 0.37, blue: 0.28)
    private static let no = Color(red: 0.57, green: 0.20, blue: 0.25)

    var body: some View {
        GeometryReader { proxy in
            let swipe = PersonalitySwipe(width: max(1, proxy.size.width))
            let direction = review.departing ?? swipe.direction(drag)
            let offset = movement(size: proxy.size, direction: direction)
            let distance = direction == .neutral ? offset.height : abs(offset.width)
            let progress = min(1, distance / swipe.threshold)
            ZStack {
                GardenPalette.parchment.ignoresSafeArea()
                if let next = direction == .yes ? review.nextIfYes :
                    (direction == .neutral ? review.nextIfNeutral : review.nextIfNo) {
                    face(next, failed: false, size: proxy.size)
                        .overlay { GardenPalette.ink.opacity(0.10 * (1 - progress)).ignoresSafeArea() }
                        .scaleEffect(reduceMotion ? 1 : 0.96 + 0.04 * progress)
                        .allowsHitTesting(false)
                        .accessibilityHidden(true)
                }
                face(review.question, failed: review.failed, size: proxy.size)
                    .overlay(alignment: .top) {
                        if let direction { stamp(direction, progress: progress) }
                    }
                    .background {
                        GardenPalette.parchment.ignoresSafeArea()
                            .shadow(color: GardenPalette.ink.opacity(progress * 0.20), radius: 14)
                    }
                    .rotationEffect(.degrees(reduceMotion ? 0 : max(-13, min(13, offset.width / swipe.width * 17))))
                    .offset(reduceMotion ? .zero : offset)
                    .opacity(reduceMotion && review.departing != nil ? 0 : 1)
                    #if DEBUG && WRITTEN_PHONE_TIMING
                    .onAppear { PhoneCardClock.appeared(review.importID, review.question.id) }
                    #endif
                    #if DEBUG && WRITTEN_PHOTO_TIMING
                    .onAppear { PhotoTiming.mark("cardVisible") }
                    #endif
            }
            .animation(.easeOut(duration: PersonalityReview.duration), value: review.departing)
            .contentShape(Rectangle())
            .disabled(review.departing != nil)
        }
        .foregroundStyle(GardenPalette.ink)
        .accessibilityElement(children: .contain)
        .accessibilityAddTraits(.isModal)
        .accessibilityAction(.escape, review.close)
    }

    private func movement(size: CGSize, direction: PersonalityAnswer?) -> CGSize {
        switch review.departing {
        case .yes: return CGSize(width: size.width * 1.45, height: 0)
        case .no: return CGSize(width: -size.width * 1.45, height: 0)
        case .neutral: return CGSize(width: 0, height: size.height * 1.25)
        case nil:
            if direction == .neutral { return CGSize(width: 0, height: drag.height) }
            return CGSize(width: drag.width, height: drag.height * 0.45)
        }
    }

    private func gesture(_ swipe: PersonalitySwipe, allowDown: Bool = true) -> some Gesture {
        DragGesture(minimumDistance: 12, coordinateSpace: .global)
            .updating($drag) { value, state, _ in
                guard review.departing == nil else { return }
                let offset = value.translation
                guard let direction = swipe.direction(offset), allowDown || direction != .neutral else {
                    state = .zero
                    return
                }
                state = offset
            }
            .onEnded { value in
                guard let answer = swipe.answer(translation: value.translation,
                                                predicted: value.predictedEndTranslation),
                      allowDown || answer != .neutral else { return }
                review.answer(answer)
            }
    }

    private func face(_ question: PersonalityQuestion, failed: Bool, size: CGSize) -> some View {
        let swipe = PersonalitySwipe(width: max(1, size.width))
        return VStack(spacing: 12) {
            HStack {
                Text("About you")
                    .font(BrandFont.body(17).bold())
                    .foregroundStyle(GardenPalette.softInk)
                    .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                    .contentShape(Rectangle())
                    .simultaneousGesture(gesture(swipe))
                Button(action: review.close) {
                    Image(systemName: "xmark")
                        .font(.system(size: 16, weight: .semibold))
                        .frame(width: 44, height: 44)
                        .background(GardenPalette.card, in: Circle())
                }
                .accessibilityLabel("Return to Grow")
            }
            .padding(.horizontal, 24)
            ViewThatFits(in: .vertical) {
                prompt(question, failed: failed, height: size.height)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .contentShape(Rectangle())
                    .simultaneousGesture(gesture(swipe))
                // At accessibility sizes, scrolling back to the start of
                // the question must never submit an answer.
                ScrollView { prompt(question, failed: failed, height: size.height) }
                    .simultaneousGesture(gesture(swipe, allowDown: false))
            }
            .padding(.horizontal, 24)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            Text("Swipe or tap your answer")
                .font(BrandFont.body(15))
                .foregroundStyle(GardenPalette.muted)
                .padding(.horizontal, 24)
                .accessibilityHidden(true)
            HStack(spacing: 16) {
                answerButton(false)
                answerButton(true)
            }
            .padding(.horizontal, 24)
            // The physical direction of a swipe stays the same in every locale.
            .environment(\.layoutDirection, .leftToRight)
            Button { review.answer(.neutral) } label: {
                HStack(spacing: 7) {
                    Image(systemName: "arrow.down")
                    Text("I don’t care")
                }
                .font(BrandFont.body(17).bold())
                .padding(.horizontal, 24)
                .frame(minHeight: 48)
                .background(GardenPalette.card, in: Capsule())
                .contentShape(Capsule())
            }
            .accessibilityLabel("I don’t care")
            .accessibilityHint("Marks this question as irrelevant and moves to the next card.")
            .accessibilityIdentifier("personality.neutral")
        }
        .padding(.top, 8)
        .padding(.bottom, 12)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .buttonStyle(.plain)
    }

    private func prompt(_ question: PersonalityQuestion, failed: Bool, height: CGFloat) -> some View {
        VStack(spacing: 20) {
            RoseTip(progress: review.inBloom ? 2 : 1)
                .equatable()
                .aspectRatio(0.9, contentMode: .fit)
                .frame(height: min(175, height * 0.22))
                .accessibilityHidden(true)
            Text(verbatim: question.text)
                .font(BrandFont.title(32).bold())
                .lineSpacing(4)
                .privacySensitive()
                .accessibilityAddTraits(.isHeader)
                .accessibilitySortPriority(1)
                .accessibilityIdentifier("personality.question")
            if failed {
                Text("Your answer didn’t save. Please try again.")
                    .font(BrandFont.body(16).bold())
                    .foregroundStyle(Self.no)
            }
        }
        .multilineTextAlignment(.center)
        .fixedSize(horizontal: false, vertical: true)
    }

    private func stamp(_ value: PersonalityAnswer, progress: CGFloat) -> some View {
        let neutral = value == .neutral
        let right = value == .yes
        return Text(neutral ? "I DON’T CARE" : (right ? "TRUE" : "FALSE"))
            .font(BrandFont.title(25).bold())
            .tracking(1.5)
            .padding(.vertical, 6)
            .padding(.horizontal, 14)
            .overlay { RoundedRectangle(cornerRadius: 10).stroke(lineWidth: 3) }
            .foregroundStyle(neutral ? GardenPalette.softInk : (right ? Self.yes : Self.no))
            .background(GardenPalette.parchment, in: RoundedRectangle(cornerRadius: 10))
            .rotationEffect(.degrees(neutral ? 0 : (right ? -12 : 12)))
            .frame(maxWidth: .infinity, alignment: neutral ? .center : (right ? .leading : .trailing))
            .padding(.horizontal, 30)
            .padding(.top, 76)
            .opacity(progress)
            .allowsHitTesting(false)
            .accessibilityHidden(true)
    }

    private func answerButton(_ value: Bool) -> some View {
        Button { review.answer(value ? .yes : .no) } label: {
            HStack(spacing: 8) {
                if !value { Image(systemName: "arrow.left") }
                Text(value ? "True" : "False")
                if value { Image(systemName: "arrow.right") }
            }
            .font(BrandFont.body(19).bold())
            .lineLimit(1)
            .minimumScaleFactor(0.5)
            .padding(.horizontal, 8)
            .padding(.vertical, 12)
            .frame(maxWidth: .infinity, minHeight: 58)
            .foregroundStyle(GardenPalette.card)
            .background(value ? Self.yes : Self.no, in: Capsule())
        }
        .accessibilityLabel(value ? "True" : "False")
    }
}

#Preview {
    PersonalitySwipeView(review: PersonalityReview(
        importID: UUID(), inBloom: false,
        question: .init(id: "a", text: "I enjoy making things by hand.", position: 1),
        nextIfNo: .init(id: "b", text: "I have been to Kyoto.", position: 2),
        nextIfYes: .init(id: "b", text: "I have been to Kyoto.", position: 2),
        nextIfNeutral: .init(id: "b", text: "I have been to Kyoto.", position: 2),
        failed: false, departing: nil, answer: { _ in }, close: {}
    ))
}
#endif
#endif
