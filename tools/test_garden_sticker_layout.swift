// swiftc -D WRITTEN_INTERNAL_RECALL Written/Views/GardenStickerLayout.swift tools/test_garden_sticker_layout.swift -o /tmp/slots && /tmp/slots
import Foundation
import CoreGraphics

@main
struct StickerLayoutChecks {
    typealias Layout = GardenStickerLayout
    static func equal(_ actual: CGFloat, _ expected: CGFloat) {
        precondition(abs(actual - expected) < 0.001, "Got \(actual), expected \(expected)")
    }

    static func verify(_ slot: Layout.Slot, _ reference: [CGFloat]) {
        let components = [slot.center.x, slot.center.y, slot.size.width, slot.size.height, slot.angle]
        for (value, expected) in zip(components, reference) { equal(value, expected) }
    }

    static func main() {
        let five: [Layout] = [.toon, .origin, .music, .hobby(4), .pet]
        // Product frames preserve the approved laptop proportions. Notebook
        // and Story frames account for the artwork’s aspect ratio and white edge.
        let lid: [[CGFloat]] = [
            [0.24, 0.34, 52.8, 68.8, -11], [0.78, 0.30, 23.04, 37.44, 10],
            [0.18, 0.73, 33.6, 33.6, -14], [0.44, 0.76, 31.2, 41.6, -5],
            [0.77, 0.74, 48, 48, 6]
        ]
        let paper: [[CGFloat]] = [
            [0.21, 0.31, 79.0335, 79.0335, -9], [0.77, 0.24, 56.90412, 85.35618, 12],
            [0.14, 0.80, 51.67575, 51.67575, -16], [0.49, 0.76, 58.3632, 58.3632, -6],
            [0.83, 0.78, 60.795, 60.795, 5]
        ]
        let slots = Layout.paper(in: CGSize(width: 268, height: 193), bookWidth: 340, items: five)
        precondition(slots.count == five.count)
        for i in five.indices {
            verify(slots[i], paper[i])
            for (w, h, width) in [(180.0, 160.0, 180.0), (360, 160, 240), (324, 220, 324),
                                  (341, 260, 341), (398, 315, 341), (632, 420, 341)] {
                let size = Layout.lidSize(fitting: CGSize(width: w, height: h))
                equal(size.width, width)
                equal(size.height, width / 1.5)
                let cover = five[i].lid(width: size.width)
                var expected = lid[i]
                expected[2] *= width / 341
                expected[3] *= width / 341
                verify(cover, expected)
                precondition(cover.center == cover.lidCenter(in: size, saved: nil))
                let edge = cover.lidCenter(in: size, saved: CGPoint(x: 0, y: 1))
                equal(edge.x * width - cover.footprint.width / 2, width * 0.062)
                equal(edge.y * size.height + cover.footprint.height / 2, size.height * 0.912)
            }
        }
        let reference = CGSize(width: 240, height: 190)
        let three = Layout.paper(in: reference, bookWidth: 312, items: [.toon, .origin, .pet])
        equal(three[1].size.width / three[1].size.height, 2.0 / 3)
        equal(three[0].size.width, 59.85 * 1.30)
        equal(three[1].size.height, 59.85 * 1.08 * 1.30)
        equal(three[2].size.width, 59.85)
        equal(three[2].size.width, Layout.paper(in: reference, bookWidth: 312, items: five)[4].size.width)
        equal(Layout.paper(in: reference, bookWidth: 312, items: [.toon])[0].center.x, 0.48)
        equal(Layout.paper(in: reference, bookWidth: 312, items: [.toon, .origin])[1].center.y, 0.43)
        equal(Layout.hobby(22).lid(width: 341).size.width, 52.8)

        equal(Layout.hobby(22).lid(width: 632).size.width, 52.8)
        for bookWidth: CGFloat in [288, 315, 340, 374, 398, 632] {
            let field = CGSize(width: bookWidth * 0.94 - 60, height: bookWidth)
            let large = Layout.paper(in: field, bookWidth: bookWidth, items: five)
            for i in five.indices {
                var expected = paper[i]
                if bookWidth <= 315 {
                    let factor = bookWidth * 0.55 / 173.7
                    expected[2] *= factor
                    expected[3] *= factor
                }
                verify(large[i], expected)
            }
            let sparse = Layout.paper(in: field, bookWidth: bookWidth, items: [.toon, .origin])
            for i in sparse.indices {
                equal(sparse[i].size.width, paper[i][2])
                equal(sparse[i].size.height, paper[i][3])
            }
        }

        // Every optional-sticker combination, including saved positions at a paper edge.
        let fields = [(170, 115), (210, 150), (240, 190), (268, 212), (296, 257), (314, 390), (510, 165)]
        for (w, h) in fields {
            let field = CGSize(width: w, height: h)
            for mask in 0..<16 {
                let items: [Layout] = [.toon] + five.dropFirst().enumerated().compactMap {
                    mask & (1 << $0.offset) == 0 ? nil : $0.element
                }
                var placed: [CGRect] = []
                let collection = Layout.paper(in: field, bookWidth: field.width + 78, items: items)
                let base = collection[0].size.width / 1.30
                precondition(collection.count == items.count)
                for (item, slot) in zip(items, collection) {
                    // Keep the 30% boost on the first row only, including sparse pages.
                    let scale: (CGFloat, CGFloat)
                    switch item {
                    case .toon: scale = (1.30, 1.30)
                    case .origin: scale = (0.72 * 1.30, 1.08 * 1.30)
                    case .music: scale = (0.85, 0.85)
                    case .hobby: scale = (0.96, 0.96)
                    case .pet: scale = (1, 1)
                    }
                    equal(slot.size.width, base * scale.0)
                    equal(slot.size.height, base * scale.1)
                    let at = slot.paperPosition(in: field, saved: nil)
                    let bounds = slot.footprint
                    let frame = CGRect(x: at.x - bounds.width/2, y: at.y - bounds.height/2,
                                       width: bounds.width, height: bounds.height)
                    precondition(CGRect(origin: .zero, size: field).contains(frame))
                    precondition(!placed.contains { $0.intersects(frame) })
                    placed.append(frame)
                    let midpoint = slot.paperPosition(in: field, saved: CGPoint(x: 0.5, y: 0.5))
                    equal(midpoint.x, field.width/2)
                    equal(midpoint.y, field.height/2)
                    let moved = slot.paperPosition(in: field, saved: .zero, offset: CGSize(width: 5, height: 6))
                    equal(moved.x, bounds.width / 2 + 8)
                    equal(moved.y, bounds.height / 2 + 9)
                }
            }
        }
        print("PASS: 60% city stamp on laptop, 30% larger toon and city on notebook and Story, 112 paper layouts, saved positions and dragging.")
    }
}
