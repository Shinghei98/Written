// Measure the SwiftUI footer with controls from the two pages, including
// a wrapped error, both staging progress messages and large text overflow.
import SwiftUI

@main
struct NotebookAlignmentChecks {
    @MainActor static func main() {
        var checks = 0
        for viewport in [CGSize(width: 288, height: 426), CGSize(width: 343, height: 575),
                         CGSize(width: 361, height: 660), CGSize(width: 398, height: 730),
                         CGSize(width: 600, height: 1050)] {
            for largeText in [false, true] {
                let modes: [NotebookGeometry.Controls] = [
                    .app(petRow: nil), .app(petRow: largeText ? 122 : 44),
                    .staging(statusHeight: largeText ? 180 : 88)
                ]
                for mode in modes {
                    let layout = NotebookGeometry(available: viewport, accessibility: largeText, controls: mode)
                    let expectedTop = layout.heroHeight + layout.gap
                    let expectedBottom = expectedTop + layout.bookSize.height
                    for contentHeight: CGFloat in [46, 54, 88, 98, 134, 245] {
                        let footer = NotebookControlArea(height: layout.controlHeight) {
                            Color.clear.frame(height: contentHeight)
                        }
                        let renderer = ImageRenderer(content: footer)
                        renderer.proposedSize = ProposedViewSize(width: viewport.width, height: nil)
                        var measured: CGSize?
                        renderer.render { size, _ in measured = size }
                        guard let measured else { fatalError("Failed to measure the notebook controls") }
                        let bottom = viewport.height - measured.height - layout.gap
                        let top = bottom - layout.bookSize.height
                        precondition(abs(bottom - expectedBottom) < 0.001 && abs(top - expectedTop) < 0.001,
                                     "The footer moved the binding at height \(contentHeight)")
                        checks += 1
                    }
                }
            }
        }
        print("PASS: fixed notebook top and bottom across \(checks) SwiftUI footer measurements.")
    }
}
