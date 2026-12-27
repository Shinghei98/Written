#if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
import Foundation

/// Distance commits a deliberate drag. A shorter flick needs a prediction
/// along the same axis. Ambiguous diagonal drags cancel.
struct PersonalitySwipe {
    let width: CGFloat
    var threshold: CGFloat { width * 0.27 }

    func direction(_ drag: CGSize) -> PersonalityAnswer? {
        if abs(drag.height) > abs(drag.width) * 1.3 {
            return drag.height > 0 ? .neutral : .favourite
        }
        guard abs(drag.width) > abs(drag.height) * 1.3 else { return nil }
        return drag.width > 0 ? .yes : .no
    }

    func answer(translation: CGSize, predicted: CGSize) -> PersonalityAnswer? {
        guard let value = direction(translation) else { return nil }
        func travel(_ offset: CGSize) -> CGFloat {
            switch value {
            case .yes: return offset.width
            case .no: return -offset.width
            case .neutral: return offset.height
            case .favourite: return -offset.height
            }
        }
        let distance = travel(translation)
        let projected = travel(predicted)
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
    let number: Int
    let total: Int
    let question: PersonalityQuestion
    let nextIfNo: PersonalityQuestion?
    let nextIfYes: PersonalityQuestion?
    let nextIfNeutral: PersonalityQuestion?
    let failed: Bool
    let departing: PersonalityAnswer?
    let answer: (PersonalityAnswer) -> Void
    let close: () -> Void
    var sourceName: String? = nil
}

extension PersonalityAnswer {
    var target: Tutorial.Target {
        switch self {
        case .yes: return .ambiguityTrue
        case .no: return .ambiguityFalse
        case .favourite: return .ambiguityFavourite
        case .neutral: return .ambiguityNeutral
        }
    }

    fileprivate var title: String {
        switch self {
        case .yes: return "True"
        case .no: return "False"
        case .favourite: return "Favourite"
        case .neutral: return "I don’t care"
        }
    }

    fileprivate var symbol: String {
        switch self {
        case .yes: return "arrow.right"
        case .no: return "arrow.left"
        case .favourite: return "arrow.up"
        case .neutral: return "arrow.down"
        }
    }

    fileprivate var isVertical: Bool { self == .neutral || self == .favourite }

    fileprivate var accent: Color {
        switch self {
        case .yes: return Color(red: 0.38, green: 0.78, blue: 0.54)
        case .no: return Color(red: 0.97, green: 0.47, blue: 0.49)
        case .favourite: return GardenPalette.badgeGold
        case .neutral: return .white
        }
    }

    fileprivate var stampInk: Color {
        switch self {
        case .yes: return Color(red: 0.17, green: 0.37, blue: 0.28)
        case .no: return Color(red: 0.57, green: 0.20, blue: 0.25)
        case .neutral, .favourite: return accent
        }
    }
}

struct PersonalitySwipeView: View {
    let review: PersonalityReview
    var practiceStep: Tutorial.Step? = nil
    var practiceDrag: CGSize = .zero
    var practiceAction: (Tutorial.Target) -> Void = { _ in }

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @GestureState(resetTransaction: Transaction(animation: .spring(response: 0.34, dampingFraction: 0.81)))
    private var drag: CGSize = .zero

    private var practicing: Bool { practiceStep != nil }
    private static let buttonHeight: CGFloat = 55
    private static let buttonSpacing: CGFloat = 12

    @ViewBuilder var body: some View {
        if practicing {
            cardSurface
        } else {
            cardSurface
                .accessibilityElement(children: .contain)
                .accessibilityAddTraits(.isModal)
                .accessibilityAction(.escape, review.close)
                .onAppear(perform: recordAppearance)
        }
    }

    private var cardSurface: some View {
        GeometryReader { proxy in
            let size = proxy.size
            let swipe = PersonalitySwipe(width: max(1, size.width))
            let translation = practicing ? practiceDrag : drag
            let departure = practicing ? nil : review.departing
            let direction = departure ?? swipe.direction(translation)
            let offset = practicing ? CGSize.zero : movement(size: size, direction: direction)
            let rotation = max(-13.0, min(13.0, Double(offset.width / swipe.width) * 17.0))
            let distance = direction?.isVertical == true ? abs(translation.height) : abs(translation.width)
            let progress: CGFloat = departure == nil ? min(1, distance / swipe.threshold) : 1
            let bottomInset = min(48, max(12, size.height * 0.05))
            let footerInset = bottomInset + 3 * (Self.buttonHeight + Self.buttonSpacing)
            ZStack(alignment: .bottom) {
                GardenPalette.parchment.ignoresSafeArea()
                if !practicing, let next = successor(for: direction) {
                    face(next, front: false, size: size, footerInset: footerInset)
                        .overlay { GardenPalette.ink.opacity(0.10 * (1 - progress)).ignoresSafeArea() }
                        .scaleEffect(reduceMotion ? 1 : 0.96 + 0.04 * progress)
                        .allowsHitTesting(false)
                        .accessibilityHidden(true)
                }
                face(review.question, front: true, size: size, footerInset: footerInset, showClose: direction == nil)
                    .overlay {
                        if let direction { stamp(direction, progress: progress, footerInset: footerInset) }
                    }
                    .background {
                        GardenPalette.parchment.ignoresSafeArea()
                            .shadow(color: GardenPalette.ink.opacity(progress * 0.20), radius: 14)
                    }
                    .rotationEffect(.degrees(reduceMotion ? 0 : rotation))
                    .offset(reduceMotion ? .zero : offset)
                    .opacity(reduceMotion && departure != nil ? 0 : 1)
                // One stationary set of controls, shared by the moving card and its successor.
                actions(width: min(200, max(1, (size.width - 60) / 2)), selection: direction)
                    .contentShape(Rectangle())
                    .highPriorityGesture(gesture(swipe), including: practicing ? .subviews : .all)
                    .padding(.bottom, bottomInset)
            }
            .animation(.easeOut(duration: PersonalityReview.duration), value: review.departing)
            .contentShape(Rectangle())
            .allowsHitTesting(review.departing == nil)
        }
        .foregroundStyle(GardenPalette.ink)
    }

    private func recordAppearance() {
        #if DEBUG && WRITTEN_PHONE_TIMING
        PhoneCardClock.appeared(review.importID, review.question.id)
        #endif
        #if DEBUG && WRITTEN_PHOTO_TIMING
        PhotoTiming.mark("cardVisible")
        #endif
    }

    private func successor(for direction: PersonalityAnswer?) -> PersonalityQuestion? {
        switch direction {
        case .yes, .favourite: return review.nextIfYes
        case .neutral: return review.nextIfNeutral
        case .no, nil: return review.nextIfNo
        }
    }

    private func movement(size: CGSize, direction: PersonalityAnswer?) -> CGSize {
        switch review.departing {
        case .yes: return CGSize(width: size.width * 1.45, height: 0)
        case .no: return CGSize(width: -size.width * 1.45, height: 0)
        case .neutral: return CGSize(width: 0, height: size.height * 1.25)
        case .favourite: return CGSize(width: 0, height: -size.height * 1.25)
        case nil:
            if direction?.isVertical == true { return CGSize(width: 0, height: drag.height) }
            return CGSize(width: drag.width, height: drag.height * 0.45)
        }
    }

    private func choose(_ value: PersonalityAnswer) {
        if let practiceStep {
            if practiceStep.targets.contains(value.target) { practiceAction(value.target) }
        } else if review.departing == nil {
            review.answer(value)
        }
    }

    private func gesture(_ swipe: PersonalitySwipe, allowVertical: Bool = true) -> some Gesture {
        DragGesture(minimumDistance: 12, coordinateSpace: .global)
            .updating($drag) { value, state, _ in
                guard !practicing, review.departing == nil,
                      let direction = swipe.direction(value.translation),
                      allowVertical || !direction.isVertical else {
                    state = .zero
                    return
                }
                state = value.translation
            }
            .onEnded { value in
                guard !practicing, let answer = swipe.answer(translation: value.translation,
                                                predicted: value.predictedEndTranslation),
                      allowVertical || !answer.isVertical else { return }
                choose(answer)
            }
    }

    private func face(_ question: PersonalityQuestion, front: Bool, size: CGSize, footerInset: CGFloat, showClose: Bool = false) -> some View {
        let swipe = PersonalitySwipe(width: max(1, size.width))
        let number = review.number + (front ? 0 : 1)
        let total = max(number, review.total)
        return VStack(spacing: 12) {
            if practicing {
                // The shared coach mark puts its instruction in this header space.
                Color.clear.frame(height: 68).accessibilityHidden(true)
            } else {
                ZStack(alignment: .trailing) {
                    (review.sourceName.map { Text(verbatim: $0) } ?? Text("Question \(number) of \(total)"))
                        .font(BrandFont.body(17).bold())
                        .frame(maxWidth: .infinity, minHeight: 44)
                        .contentShape(Rectangle())
                        .simultaneousGesture(gesture(swipe))
                    if showClose {
                        Button(action: review.close) {
                            Image(systemName: "xmark")
                                .font(.system(size: 15, weight: .medium))
                                .frame(width: 36, height: 36)
                                .background(GardenPalette.card, in: Circle())
                                .frame(minWidth: 44, minHeight: 44)
                        }
                        .accessibilityLabel("Return to Grow")
                    }
                }
                if review.sourceName == nil {
                    GeometryReader { bar in
                        ZStack(alignment: .leading) {
                            Capsule().fill(GardenPalette.ink.opacity(0.085))
                            Capsule().fill(GardenPalette.gold.opacity(0.77))
                                .frame(width: bar.size.width * CGFloat(number) / CGFloat(total))
                        }
                    }
                    .frame(height: 2)
                    .accessibilityHidden(true)
                }
            }

            Group {
                if practicing {
                    prompt(question, front: front, height: size.height)
                } else {
                    ViewThatFits(in: .vertical) {
                        prompt(question, front: front, height: size.height)
                            .frame(maxWidth: .infinity, maxHeight: .infinity)
                            .contentShape(Rectangle())
                            .simultaneousGesture(gesture(swipe))
                        // Reading a long question must never accidentally submit a vertical answer.
                        ScrollView { prompt(question, front: front, height: size.height) }
                            .simultaneousGesture(gesture(swipe, allowVertical: false))
                    }
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .padding(.horizontal, 24)
        .padding(.top, 8)
        .padding(.bottom, footerInset)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .buttonStyle(.plain)
    }

    private func prompt(_ question: PersonalityQuestion, front: Bool, height: CGFloat) -> some View {
        let text = Text(verbatim: practicing ? "You enjoy trying new recipes." : question.text)
            .font(BrandFont.title(38).bold())
            .lineSpacing(2)

        return VStack(spacing: max(16, min(68, height * 0.075))) {
            if practicing {
                Button {
                    if practiceStep?.targets.contains(.ambiguityQuestion) == true {
                        practiceAction(.ambiguityQuestion)
                    }
                } label: { text.padding(4).contentShape(Rectangle()) }
                .accessibilityLabel("You enjoy trying new recipes.")
                .accessibilityIdentifier("personality.question")
                .tutorialTarget(front ? .ambiguityQuestion : nil)
                .disabled(practiceStep?.targets.contains(.ambiguityQuestion) != true)
            } else {
                text.privacySensitive()
                    .accessibilityAddTraits(.isHeader)
                    .accessibilityIdentifier("personality.question")
            }
            if front, review.failed, !practicing {
                Text("Your answer didn’t save. Please try again.")
                    .font(BrandFont.body(16).bold())
                    .foregroundStyle(PersonalityAnswer.no.stampInk)
            }
            Image("WrittenSignature")
                .resizable().scaledToFit()
                .frame(width: 88, height: min(88, height * 0.12))
                .accessibilityHidden(true)
        }
        .multilineTextAlignment(.center)
        .fixedSize(horizontal: false, vertical: true)
    }

    private func stamp(_ value: PersonalityAnswer, progress: CGFloat, footerInset: CGFloat) -> some View {
        let placement: (alignment: Alignment, tilt: Double)
        switch value {
        case .yes: placement = (.topLeading, -14)
        case .no: placement = (.topTrailing, 14)
        case .favourite: placement = (.bottom, -8)
        case .neutral: placement = (.top, 8)
        }
        let outline = RoundedRectangle(cornerRadius: 9, style: .continuous)
        return Text(value.title.uppercased())
            .font(BrandFont.title(31).bold())
            .tracking(1.8)
            .lineLimit(1)
            .minimumScaleFactor(0.65)
            .foregroundStyle(value.stampInk)
            .outlineLightInk(value.isVertical)
            .padding(.vertical, 6)
            .padding(.horizontal, 15)
            .background(GardenPalette.card, in: outline)
            .overlay { outline.strokeBorder(value == .neutral ? GardenPalette.muted : value.stampInk, lineWidth: 2.5) }
            .rotationEffect(.degrees(placement.tilt))
            .padding(.horizontal, 25)
            .padding(.top, value == .favourite ? 0 : 67)
            .padding(.bottom, value == .favourite ? footerInset : 0)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: placement.alignment)
            .environment(\.layoutDirection, .leftToRight)
            .opacity(min(1, progress * 1.7))
            .allowsHitTesting(false)
            .accessibilityHidden(true)
    }

    private func actions(width: CGFloat, selection: PersonalityAnswer?) -> some View {
        VStack(spacing: Self.buttonSpacing) {
            answerButton(.favourite, width: width, selection: selection)
            HStack(spacing: Self.buttonSpacing) {
                answerButton(.no, width: width, selection: selection)
                answerButton(.yes, width: width, selection: selection)
            }
            answerButton(.neutral, width: width, selection: selection)
        }
        .environment(\.layoutDirection, .leftToRight)
        .buttonStyle(.plain)
        .animation(reduceMotion ? nil : .easeOut(duration: 0.10), value: selection)
    }

    private func answerButton(_ value: PersonalityAnswer, width: CGFloat, selection: PersonalityAnswer?) -> some View {
        let selected = selection == value
        let visible = selection == nil || selected
        let restingInk: Color = value.isVertical ? .black : value.stampInk
        return Button { choose(value) } label: {
            HStack(spacing: 7) {
                if value == .favourite {
                    Image(systemName: "star.fill")
                        .foregroundStyle(selected ? GardenPalette.ink : GardenPalette.badgeGold)
                }
                if value == .no || value == .neutral { Image(systemName: value.symbol) }
                Text(value.title)
                if value == .yes || value == .favourite { Image(systemName: value.symbol) }
            }
            .font(value.isVertical ? .body : BrandFont.body(19).bold())
            .lineLimit(1)
            .minimumScaleFactor(0.65)
            .foregroundStyle(selected ? GardenPalette.ink : restingInk)
            .padding(.horizontal, 8)
            .frame(width: width, height: Self.buttonHeight)
            .background(selected ? value.accent : GardenPalette.connectedSurface, in: Capsule())
            .overlay {
                Capsule().strokeBorder(selected ? GardenPalette.ink.opacity(0.52) : GardenPalette.connectedBorder,
                                       lineWidth: selected ? 1.25 : 1)
            }
            .contentShape(Capsule())
            .tutorialTarget(practicing ? value.target : nil)
        }
        .opacity(visible ? 1 : 0)
        .allowsHitTesting(visible)
        .accessibilityHidden(!visible)
        .accessibilityLabel(value.title)
        .accessibilityIdentifier("personality.\(value.rawValue)")
        .disabled(practicing && practiceStep?.targets.contains(value.target) != true)
    }
}

private extension View {
    // Give light lettering a fine edge on parchment.
    @ViewBuilder func outlineLightInk(_ enabled: Bool) -> some View {
        if enabled {
            let ink = GardenPalette.softInk
            self.compositingGroup()
                .shadow(color: ink, radius: 0, x: -0.65)
                .shadow(color: ink, radius: 0, x: 0.65)
                .shadow(color: ink, radius: 0, y: -0.65)
                .shadow(color: ink, radius: 0, y: 0.65)
        } else {
            self
        }
    }
}

#Preview {
    PersonalitySwipeView(review: PersonalityReview(
        importID: UUID(), number: 1, total: 30,
        question: .init(id: "a", text: "I enjoy making things by hand.", position: 1),
        nextIfNo: .init(id: "b", text: "I have been to Kyoto.", position: 2),
        nextIfYes: .init(id: "b", text: "I have been to Kyoto.", position: 2),
        nextIfNeutral: .init(id: "b", text: "I have been to Kyoto.", position: 2),
        failed: false, departing: nil, answer: { _ in }, close: {}
    ))
}
#endif
#endif
