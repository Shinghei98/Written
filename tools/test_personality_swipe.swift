// Compile alongside PersonalityDeck.swift and PersonalitySwipe.swift with WRITTEN_INTERNAL_RECALL.
import Foundation

@main enum TestPersonalitySwipe {
    static func main() {
        for width: CGFloat in [320, 375, 390, 440] {
            let swipe = PersonalitySwipe(width: width)
            for sign: CGFloat in [-1, 1] {
                func answer(_ x: CGFloat, _ y: CGFloat, _ predictedX: CGFloat, _ predictedY: CGFloat = 0) -> PersonalityAnswer? {
                    swipe.answer(translation: CGSize(width: x * width * sign, height: y * width),
                                 predicted: CGSize(width: predictedX * width * sign, height: predictedY * width))
                }
                precondition(answer(0.30, 0.12, 0.30) == (sign > 0 ? .yes : .no))
                precondition(answer(0.12, 0, 0.60) == (sign > 0 ? .yes : .no))
                precondition(answer(0.04, 0.30, 0.03, 0.33) == .neutral)
                precondition(answer(0.01, 0.10, 0.03, 0.55) == .neutral)
                precondition(answer(0, 0.03, 0, 0.98) == nil)
                precondition(answer(0, 0.37, 0, -0.05) == nil)
                precondition(answer(0, -0.80, 0, -0.97) == .favourite)
                precondition(answer(0.01, -0.10, 0.02, -0.55) == .favourite)
                precondition(answer(0.01, -0.03, 0, -0.98) == nil)
                precondition(answer(0, -0.32, 0, 0.10) == nil)
                precondition(answer(0.32, -0.36, 0.65, -0.50) == nil)
                precondition(answer(0.04, 0.11, 0.65, 0.55) == nil)
                precondition(answer(0.12, 0, 0.18) == nil)
                precondition(answer(0.03, 0, 0.80) == nil)
                precondition(answer(0.32, 0.36, 0.65) == nil)
                precondition(answer(0.12, 0.01, 0.60, 0.70) == nil)
                precondition(answer(0.35, 0, -0.16) == nil)
            }
        }
        print("Left, right, down and up swipes, flicks and cancellations passed at four widths")
    }
}
