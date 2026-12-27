#if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
import CoreText
import SwiftUI
import UIKit

/// Use the very same baseline for ink and ruling, including wrapped handwriting.
struct GardenRuledNote: View {
    let title: String
    let paragraphs: [String]
    let paperSize: CGSize
    @ScaledMetric(relativeTo: .body) private var bodySize = 18.0
    @ScaledMetric(relativeTo: .title) private var titleSize = 29.0
    @ScaledMetric(relativeTo: .body) private var pitch = 27.0
    private var left: CGFloat { paperSize.width * 0.119 }
    private let right: CGFloat = 16

    private struct Row {
        let line: CTLine
        let slot: Int
    }

    private struct Lettering {
        let rows: [Row]
        let firstBaseline: CGFloat
        let step: CGFloat
        let height: CGFloat
    }

    private func lettering(scale: CGFloat) -> Lettering {
        let titleFont = handwriting(titleSize * scale)
        let bodyFont = handwriting(bodySize * scale)
        let step = max(pitch * scale, ceil(bodyFont.lineHeight))
        let firstBaseline = ceil(titleFont.ascender) + paperSize.width * 0.058
        let rows = wrapped(titleFont: titleFont, bodyFont: bodyFont)
        let lastRow = rows.last?.slot ?? 0
        let height = firstBaseline + CGFloat(lastRow) * step + abs(bodyFont.descender) + 10
        return Lettering(rows: rows, firstBaseline: firstBaseline, step: step, height: height)
    }

    private func fittedLettering() -> Lettering {
        let full = lettering(scale: 1)
        guard full.height > paperSize.height else { return full }
        // Rewrap at each candidate size so the handwriting keeps the full paper width.
        var lower: CGFloat = 0
        var upper: CGFloat = 1
        for _ in 0..<8 {
            let scale = (lower + upper) / 2
            if lettering(scale: scale).height <= paperSize.height { lower = scale } else { upper = scale }
        }
        return lettering(scale: max(lower, 1 / 256))
    }

    var body: some View {
        let inkLayout = fittedLettering()
        Canvas { context, size in
            var lines = Path()
            for baseline in stride(from: inkLayout.firstBaseline, through: size.height - 9, by: inkLayout.step) {
                lines.move(to: CGPoint(x: 17, y: baseline + 1))
                lines.addLine(to: CGPoint(x: size.width - 10, y: baseline + 1))
            }
            context.stroke(lines, with: .color(Color(red: 0.84, green: 0.88, blue: 0.90)), lineWidth: 0.7)
            context.withCGContext { ink in
                ink.translateBy(x: 0, y: size.height)
                ink.scaleBy(x: 1, y: -1)
                ink.textMatrix = .identity
                for row in inkLayout.rows {
                    ink.textPosition = CGPoint(x: left, y: size.height - inkLayout.firstBaseline - CGFloat(row.slot) * inkLayout.step)
                    CTLineDraw(row.line, ink)
                }
            }
        }
        .frame(width: paperSize.width, height: paperSize.height)
        .background(NotebookBinding.paper)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(([title] + paragraphs).joined(separator: "\n"))
    }

    private func handwriting(_ size: CGFloat) -> UIFont {
        UIFont(name: "Noteworthy-Light", size: size) ?? UIFont.systemFont(ofSize: size)
    }

    private func wrapped(titleFont: UIFont, bodyFont: UIFont) -> [Row] {
        let width = max(1, paperSize.width - left - right)
        let ink = UIColor(red: 0.188, green: 0.220, blue: 0.286, alpha: 1)
        var rows: [Row] = []
        var slot = 0
        for (index, paragraph) in ([title] + paragraphs).enumerated() {
            if index > 0 { slot += 1 }
            for text in paragraph.components(separatedBy: "\n") {
                let string = NSAttributedString(string: text, attributes: [.font: index == 0 ? titleFont : bodyFont, .foregroundColor: ink])
                let setter = CTTypesetterCreateWithAttributedString(string)
                var offset = 0
                while offset < string.length {
                    let length = max(1, CTTypesetterSuggestLineBreak(setter, offset, width))
                    let range = CFRange(location: offset, length: length)
                    rows.append(Row(line: CTTypesetterCreateLine(setter, range), slot: slot))
                    slot += 1
                    offset += length
                }
            }
        }
        return rows
    }
}

/// The binder is stationary while the two sheets turn inside it. The same frame
/// surrounds the live notebook and its printed Story.
struct NotebookBinding: ViewModifier {
    let width: CGFloat
    static let paper = Color(red: 1, green: 0.996, blue: 0.98)
    private let blush = Color(red: 0.929, green: 0.671, blue: 0.757)

    static func paperInsets(width: CGFloat) -> EdgeInsets {
        let unit = width / 322
        return EdgeInsets(top: 6 * unit, leading: 12 * unit, bottom: 8 * unit, trailing: 6 * unit)
    }

    func body(content: Content) -> some View {
        let u = width / 322
        let leaf = RoundedRectangle(cornerRadius: 6 * u)
        let cover = RoundedRectangle(cornerRadius: 12 * u)
        content
            .clipShape(leaf)
            .background {
                ZStack {
                    leaf.fill(Self.paper).offset(x: 1.3 * u, y: 3.9 * u)
                    leaf.fill(Color(white: 0.83)).offset(x: u, y: 3.2 * u)
                    leaf.fill(Self.paper).offset(x: 0.7 * u, y: 2.1 * u)
                    leaf.fill(Color(white: 0.80)).offset(y: u)
                }
                .shadow(color: .black.opacity(0.09), radius: u, x: u, y: u)
            }
            .padding(Self.paperInsets(width: width))
            .background {
                cover.fill(blush.opacity(0.47))
                    .overlay {
                        cover.fill(LinearGradient(colors: [.white.opacity(0.38), .clear, .white.opacity(0.26), .clear],
                                                  startPoint: .topLeading, endPoint: .bottomTrailing))
                    }
                    .overlay { cover.strokeBorder(blush.opacity(0.86), lineWidth: 1.1 * u) }
                    .overlay { cover.inset(by: 1.3 * u).strokeBorder(.white.opacity(0.6), lineWidth: u) }
                    .shadow(color: Color(white: 0.23).opacity(0.16), radius: 4 * u, x: u, y: 3 * u)
                    .padding(.leading, 5 * u)
            }
            .overlay(alignment: .leading) {
                rings.frame(width: 33 * u)
                    .allowsHitTesting(false)
                    .accessibilityHidden(true)
            }
    }

    private var rings: some View {
        Canvas { context, size in
            let u = size.width / 33
            context.scaleBy(x: u, y: u)
            let height = size.height / u
            let rail = Path(roundedRect: CGRect(x: 0.6, y: 10, width: 10.6, height: max(1, height - 18)),
                            cornerRadius: 3.5)
            let metal = Gradient(stops: [
                .init(color: Color(white: 0.72), location: 0),
                .init(color: .white, location: 0.17),
                .init(color: Color(white: 0.85), location: 0.33),
                .init(color: .white.opacity(0.90), location: 0.49),
                .init(color: Color(white: 0.74).opacity(0.85), location: 0.73),
                .init(color: Color(white: 0.98), location: 0.88),
                .init(color: Color(white: 0.84), location: 1)
            ])
            context.fill(rail, with: .linearGradient(metal, startPoint: .zero, endPoint: CGPoint(x: 11.2, y: 0)))
            context.stroke(rail, with: .color(.gray.opacity(0.36)), lineWidth: 0.65)

            let first: CGFloat = 31, last = max(first, height - 29)
            for index in 0..<15 {
                let y = first + (last - first) * CGFloat(index) / 14
                let hole = Path(ellipseIn: CGRect(x: 23, y: y - 4.2, width: 8.1, height: 8.7))
                let holeLight = Color(red: 0.90, green: 0.86, blue: 0.87)
                let holeDark = Color(red: 0.57, green: 0.53, blue: 0.55)
                context.fill(hole, with: .radialGradient(Gradient(colors: [holeLight, holeLight, holeDark, holeLight]),
                                                        center: CGPoint(x: 28.5, y: y + 1.6), startRadius: 0, endRadius: 6.5))
                var metalRing = context
                metalRing.translateBy(x: 15.5, y: y)
                metalRing.rotate(by: .degrees(-7))
                let loop = Path(ellipseIn: CGRect(x: -10.6, y: -2.6, width: 21.2, height: 5.2))
                var shade = metalRing
                shade.translateBy(x: 0.25, y: 1)
                shade.addFilter(.blur(radius: 0.65))
                shade.stroke(loop, with: .color(.black.opacity(0.30)), lineWidth: 2.35)
                metalRing.stroke(loop, with: .linearGradient(Gradient(colors: [Color(white: 0.84), .white,
                                                                               Color(white: 0.96), Color(white: 0.81)]),
                                                             startPoint: CGPoint(x: -4, y: -3),
                                                             endPoint: CGPoint(x: 1, y: 3)), lineWidth: 2.2)
            }
        }
    }
}
#endif
