#if WRITTEN_INTERNAL_RECALL
import SwiftUI
import UIKit

/// Mount behind the prompt only while the garden is waiting for a reveal.
struct GardenShakeListener: UIViewRepresentable {
    @Environment(\.scenePhase) private var scenePhase
    let onShake: () -> Void

    func makeUIView(context: Context) -> ShakeView {
        ShakeView()
    }

    func updateUIView(_ view: ShakeView, context: Context) {
        view.onShake = scenePhase == .active ? onShake : nil
    }

    static func dismantleUIView(_ view: ShakeView, coordinator: ()) {
        view.onShake = nil
    }

    final class ShakeView: UIView {
        var onShake: (() -> Void)? {
            didSet { updateFocus() }
        }

        override var canBecomeFirstResponder: Bool {
            onShake != nil && window?.isKeyWindow == true
        }

        override func point(inside point: CGPoint, with event: UIEvent?) -> Bool {
            false
        }

        override func didMoveToWindow() {
            super.didMoveToWindow()
            let center = NotificationCenter.default
            for name in [UIWindow.didBecomeKeyNotification, UIWindow.didResignKeyNotification,
                         UIResponder.keyboardDidHideNotification] {
                center.removeObserver(self, name: name, object: nil)
                if let window {
                    let source = name == UIResponder.keyboardDidHideNotification ? nil : window
                    center.addObserver(self, selector: #selector(updateFocus(_:)), name: name, object: source)
                }
            }
            updateFocus()
        }

        @objc private func updateFocus(_ notification: Notification? = nil) {
            guard canBecomeFirstResponder, let window else {
                if isFirstResponder { resignFirstResponder() }
                return
            }
            // Let a focused control keep its keyboard and its normal shake-to-undo.
            guard !isFirstResponder, !window.subviews.contains(where: hasFocus) else { return }
            becomeFirstResponder()
        }

        private func hasFocus(_ view: UIView) -> Bool {
            view.isFirstResponder || view.subviews.contains(where: hasFocus)
        }

        override func motionEnded(_ motion: UIEvent.EventSubtype, with event: UIEvent?) {
            guard motion == .motionShake, isFirstResponder, canBecomeFirstResponder, let onShake else {
                super.motionEnded(motion, with: event)
                return
            }
            onShake()
        }
    }
}
#endif
