#if WRITTEN_INTERNAL_RECALL
import SwiftUI

/// A paper edge with cuts large enough to read on the smallest laptop sticker.
struct GardenPostageStamp: View {
    let stamp: GardenOriginStamp

    var body: some View {
        GeometryReader { box in
            let edge = PerforatedPaper()
            ZStack {
                Color(red: 0.99, green: 0.94, blue: 0.83)
                Image(stamp.asset).resizable()
                edge.stroke(Color(red: 0.58, green: 0.50, blue: 0.37),
                            lineWidth: min(2.4, max(1.05, box.size.width * 0.025)))
            }
            .clipShape(edge)
        }
        .aspectRatio(2.0 / 3.0, contentMode: .fit)
    }
}

private struct PerforatedPaper: Shape {
    func path(in rect: CGRect) -> Path {
        let corners = [CGPoint(x: rect.minX, y: rect.minY), CGPoint(x: rect.maxX, y: rect.minY),
                       CGPoint(x: rect.maxX, y: rect.maxY), CGPoint(x: rect.minX, y: rect.maxY)]
        let radius = rect.width * 0.042
        var path = Path()
        path.move(to: corners[0])
        for index in corners.indices {
            let start = corners[index], end = corners[(index + 1) % 4]
            let length = hypot(end.x - start.x, end.y - start.y)
            guard length > 0 else { return Path() }
            let cuts = index.isMultiple(of: 2) ? 7 : 11
            let dx = (end.x - start.x) / length, dy = (end.y - start.y) / length
            func point(_ along: CGFloat, _ inward: CGFloat = 0) -> CGPoint {
                CGPoint(x: start.x + along * dx - inward * dy, y: start.y + along * dy + inward * dx)
            }
            for i in 0..<cuts {
                let middle = (CGFloat(i) + 0.5) * length / CGFloat(cuts)
                path.addLine(to: point(middle - radius))
                path.addQuadCurve(to: point(middle, radius), control: point(middle - radius, radius))
                path.addQuadCurve(to: point(middle + radius), control: point(middle + radius, radius))
            }
            path.addLine(to: end)
        }
        path.closeSubpath()
        return path
    }
}
#endif
