#if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
import SwiftUI

/// A paper edge with cuts large enough to read on the smallest laptop sticker.
struct GardenPostageStamp: View {
    let stamp: GardenOriginStamp
    var artwork: GardenOriginArtwork? = nil

    var body: some View {
        GeometryReader { box in
            // Both supplied and bundled prints already have a transparent paper edge.
            if let image = artwork?.image {
                Image(decorative: image, scale: 1).resizable()
            } else if let asset = stamp.asset(in: artwork?.country), let bundled = bundledImage(asset) {
                bundled.resizable()
            } else {
                let edge = PerforatedPaper()
                ZStack {
                    Color(red: 0.99, green: 0.94, blue: 0.83)
                    CityPrint(city: stamp.rawValue)
                    edge.stroke(Color(red: 0.58, green: 0.50, blue: 0.37),
                                lineWidth: min(2.4, max(1.05, box.size.width * 0.025)))
                }
                .clipShape(edge)
            }
        }
        .aspectRatio(2.0 / 3.0, contentMode: .fit)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(Text(verbatim: stamp.rawValue))
    }

    private func bundledImage(_ name: String) -> Image? {
        #if canImport(UIKit)
        return UIImage(named: name).map { Image(uiImage: $0) }
        #else
        return NSImage(named: name).map { Image(nsImage: $0) }
        #endif
    }
}

/// A folded letter over an abstract skyline. The same lettering works for
/// every city, without implying the illustration depicts a real landmark.
private struct CityPrint: View {
    let city: String

    var body: some View {
        Canvas { context, size in
            context.scaleBy(x: size.width / 384, y: size.height / 576)
            let printArea = Path(CGRect(x: 23, y: 24, width: 338, height: 528))
            context.clip(to: printArea)
            let paper = Color(red: 1, green: 0.92, blue: 0.76)
            let petrol = Color(red: 0.0, green: 0.27, blue: 0.3)
            let teal = Color(red: 0.05, green: 0.43, blue: 0.42)
            let orange = Color(red: 0.94, green: 0.29, blue: 0.13)
            context.fill(printArea, with: .color(petrol))
            context.fill(Path(CGRect(x: 23, y: 24, width: 338, height: 309)), with:
                .linearGradient(Gradient(colors: [Color(red: 1, green: 0.62, blue: 0.25), paper]),
                                startPoint: CGPoint(x: 0, y: 24), endPoint: CGPoint(x: 0, y: 320)))
            context.fill(Path(ellipseIn: CGRect(x: 54, y: 67, width: 112, height: 112)), with: .color(orange))

            // The spelling sets the rhythm of the rooftops on each edition.
            let letters = Array(city.utf8)
            for i in 0..<12 {
                let x = CGFloat(16 + i * 30)
                let y = CGFloat(231 + Int(letters[i % letters.count]) * (i + 7) % 77)
                let front = i.isMultiple(of: 2)
                let ink = front ? petrol : teal
                let roof = CGRect(x: x, y: y, width: 31, height: 340 - y)
                context.fill(Path(roof), with: .color(ink))
                context.fill(Path(CGRect(x: x + 6, y: y - 8, width: 16, height: 9)), with: .color(ink))
                for row in stride(from: y + 9, through: 320, by: 11) {
                    let light = CGRect(x: x + 6, y: row, width: 17, height: 3)
                    context.fill(Path(light), with: .color(row > 300 ? teal : paper))
                }
            }

            var route = Path()
            route.move(to: CGPoint(x: 14, y: 353))
            route.addCurve(to: CGPoint(x: 229, y: 186),
                           control1: CGPoint(x: 126, y: 386), control2: CGPoint(x: 127, y: 276))
            context.stroke(route, with: .color(paper), style: StrokeStyle(lineWidth: 5, lineCap: .round, dash: [9, 13]))
            let tip = CGPoint(x: 327, y: 71)
            func wing(_ a: CGPoint, _ b: CGPoint, _ ink: Color) {
                var shape = Path()
                shape.addLines([tip, a, b])
                shape.closeSubpath()
                context.fill(shape, with: .color(ink))
            }
            let fold = CGPoint(x: 226, y: 163)
            let keel = CGPoint(x: 238, y: 202)
            wing(CGPoint(x: 167, y: 143), fold, paper)
            wing(fold, keel, teal)
            wing(keel, CGPoint(x: 247, y: 173), petrol)
            wing(CGPoint(x: 246, y: 173), CGPoint(x: 301, y: 210), paper)
            letter(in: context, ink: paper)
        }
    }

    private func letter(in context: GraphicsContext, ink: Color) {
        let title = city.uppercased()
        let words = title.split(separator: " ")
        var lines: [String]
        if title.count > 7, let split = (1..<words.count).min(by: {
            abs(words.prefix($0).joined(separator: " ").count * 2 - title.count)
                < abs(words.prefix($1).joined(separator: " ").count * 2 - title.count)
        }) {
            lines = [words.prefix(split).joined(separator: " "), words.dropFirst(split).joined(separator: " ")]
        } else {
            lines = [title]
        }
        // Avoid shrinking an exceptionally long unbroken name to a hairline.
        if words.count == 1, title.count > 18 {
            let rows = (title.count + 17) / 18
            let length = (title.count + rows - 1) / rows
            lines = stride(from: 0, to: title.count, by: length).map {
                String(title.dropFirst($0).prefix(length))
            }
        }
        let text = lines.map {
            context.resolve(Text(verbatim: $0).font(.system(size: 86, weight: .black).width(.compressed))
                .foregroundColor(ink))
        }
        let sizes = text.map { $0.measure(in: CGSize(width: 10_000, height: 200)) }
        let step: CGFloat = 88
        let scale = min(1, 310 / max(1, sizes.map(\.width).max() ?? 1), 168 / (step * CGFloat(lines.count)))
        var drawing = context
        drawing.translateBy(x: 34, y: 538 - step * scale * (CGFloat(lines.count) - 0.5))
        drawing.scaleBy(x: scale, y: scale)
        for (i, line) in text.enumerated() {
            drawing.draw(line, at: CGPoint(x: 0, y: CGFloat(i) * step), anchor: .leading)
        }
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
