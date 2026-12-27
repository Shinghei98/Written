#if (WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT) && os(iOS)
import SwiftUI
import UIKit

/// The walkthrough is mounted only while a playable deck is on screen. Practice
/// uses the card controls without staging an answer or changing the deck.
struct AmbiguityReviewScreen: View {
    let review: PersonalityReview
    @State private var step = Tutorial.Progress.next(in: .ambiguity)
    @GestureState private var practiceDrag: CGSize = .zero
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        GeometryReader { geometry in
            PersonalitySwipeView(review: review, practiceStep: step, practiceDrag: practiceDrag, practiceAction: advance)
                .id(review.question.id)
                .tutorial(step)
                // Start a practice swipe anywhere on the card, including its
                // dimmed area. Taps still belong to the highlighted control.
                .simultaneousGesture(practiceSwipe(width: geometry.size.width),
                                     including: step == nil ? .subviews : .all)
        }
        .onAppear { announce(step) }
        .onChange(of: step) { announce($0) }
    }

    private func practiceSwipe(width: CGFloat) -> some Gesture {
        let swipe = PersonalitySwipe(width: width)
        return DragGesture(minimumDistance: 12, coordinateSpace: .global)
            .updating($practiceDrag) { drag, preview, _ in
                guard let value = swipe.direction(drag.translation),
                      step?.targets.contains(value.target) == true else { preview = .zero; return }
                preview = drag.translation
            }
            .onEnded { drag in
                guard let value = swipe.answer(translation: drag.translation, predicted: drag.predictedEndTranslation)
                else { return }
                advance(value.target)
            }
    }

    private func advance(_ target: Tutorial.Target) {
        guard let step, step.targets.contains(target) else { return }
        Tutorial.Progress.complete(step)
        withAnimation(reduceMotion ? nil : .easeInOut(duration: 0.22)) {
            self.step = Tutorial.Progress.next(in: .ambiguity)
        }
    }

    private func announce(_ step: Tutorial.Step?) {
        guard UIAccessibility.isVoiceOverRunning else { return }
        UIAccessibility.post(notification: .announcement,
                             argument: step?.text ?? "Practice complete. Your first card is ready.")
    }
}
#endif
