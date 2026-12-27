#if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
import Foundation
import CoreGraphics

/// The note and sticker collection share one binding. Neither the active
/// page nor an asynchronous status message is an input to its geometry.
struct NotebookGeometry {
    enum Controls {
        case app(petRow: CGFloat?)
        case staging(statusHeight: CGFloat)
    }

    static let buttonHeight: CGFloat = 46
    static let controlGap: CGFloat = 8
    let gap: CGFloat
    let controlHeight: CGFloat
    let heroHeight: CGFloat
    let bookSize: CGSize

    init(available: CGSize, accessibility: Bool, controls: Controls) {
        let fraction: CGFloat
        let maximum: CGFloat
        switch controls {
        case .app(let petRow):
            gap = 10
            controlHeight = Self.buttonHeight + (petRow.map { Self.controlGap + min(104, max(44, $0)) } ?? 0)
            fraction = accessibility ? 0.24 : 0.38
            maximum = 360
        case .staging(let statusHeight):
            gap = 8
            controlHeight = min(128, max(88, statusHeight))
            fraction = accessibility ? 0.22 : 0.35
            maximum = 345
        }
        let artwork = max(1, available.height - controlHeight - 2 * gap)
        heroHeight = min(maximum, artwork * fraction)
        bookSize = CGSize(width: max(1, available.width), height: max(1, artwork - heroHeight))
    }
}

/// The December five-sticker design has two independent coordinate systems.
/// A center is a fraction of the available surface. Size is always in points.
enum GardenStickerLayout: Equatable {
    case toon, origin, music, hobby(Int), pet

    // The original 340 × 322 notebook left 193 pt below its title.
    private static let maxPaperUnit: CGFloat = 193 * 0.90

    // In the five-sticker preview the 3:2 laptop occupied 341 pt and the
    // decals used the 240 pt template. Keep that ratio at every screen size.
    private static let referenceLidWidth: CGFloat = 341
    private static let decalTemplateWidth: CGFloat = 240
    private static let lidStampScale: CGFloat = 0.60

    static func lidSize(fitting bounds: CGSize) -> CGSize {
        let width = min(bounds.width, bounds.height * 1.5, referenceLidWidth)
        return CGSize(width: width, height: width / 1.5)
    }

    struct Slot {
        let center: CGPoint
        let size: CGSize
        let angle: Double

        init(_ x: CGFloat, _ y: CGFloat, _ width: CGFloat, _ height: CGFloat, _ angle: Double) {
            center = CGPoint(x: x, y: y)
            size = CGSize(width: width, height: height)
            self.angle = angle
        }

        var footprint: CGSize {
            let radians = angle * .pi / 180
            let c = abs(cos(radians)), s = abs(sin(radians))
            return CGSize(width: c * size.width + s * size.height, height: s * size.width + c * size.height)
        }

        // Draw, hit-test and clamp the same capped frame. Centers stay relative to
        // the entire lid even when the artwork has stopped growing.
        func lidCenter(in lid: CGSize, saved: CGPoint?) -> CGPoint {
            guard lid.width > 0, lid.height > 0 else { return center }
            let point = saved ?? center
            let bounds = footprint
            let dx = bounds.width / (2 * lid.width) + 0.012
            let dy = bounds.height / (2 * lid.height) + 0.018
            return CGPoint(x: min(max(point.x, 0.05 + dx), 0.95 - dx),
                           y: min(max(point.y, 0.045 + dy), 0.93 - dy))
        }

        func paperPosition(in field: CGSize, saved: CGPoint?, offset: CGSize = .zero) -> CGPoint {
            let start = saved ?? center
            let bounds = footprint
            func axis(_ value: CGFloat, _ length: CGFloat, _ extent: CGFloat, _ delta: CGFloat) -> CGFloat {
                let inset = min(length / 2, extent / 2 + 3)
                func clamp(_ p: CGFloat) -> CGFloat { min(max(p, inset), length - inset) }
                // Clamp first so a saved sticker on an edge follows the finger immediately.
                return clamp(clamp(value * length) + delta)
            }
            return CGPoint(x: axis(start.x, field.width, bounds.width, offset.width),
                           y: axis(start.y, field.height, bounds.height, offset.height))
        }
    }

    /// Shrink the decals with the 3:2 preview on smaller devices.
    func lid(width availableWidth: CGFloat) -> Slot {
        let width = Self.decalTemplateWidth * min(1, availableWidth / Self.referenceLidWidth)
        let height = width / 1.5
        switch self {
        case .toon: return Slot(0.24, 0.34, width * 0.22, height * 0.43, -11)
        case .origin:
            return Slot(0.78, 0.30, width * 0.16 * Self.lidStampScale, height * 0.39 * Self.lidStampScale, 10)
        case .music: return Slot(0.18, 0.73, width * 0.14, height * 0.21, -14)
        case .hobby(let letters):
            let fraction = min(0.22, max(0.13, CGFloat(letters) * 0.017))
            return Slot(0.44, 0.76, width * fraction, height * 0.26, -5)
        case .pet: return Slot(0.77, 0.74, width * 0.20, height * 0.30, 6)
        }
    }

    /// The notebook and Story emphasize the toon and city together.
    /// The product preview above keeps the relative print dimensions.
    static func paper(in field: CGSize, bookWidth: CGFloat, items: [Self]) -> [Slot] {
        let lower = items.contains { $0 != .toon && $0 != .origin }
        let fitted = lower ? min(field.width * 0.80, field.height * 0.90, bookWidth * 0.55)
                           : min(field.width * 0.90, field.height * 1.40)
        let side = min(fitted, maxPaperUnit) * 0.35
        let featuredSide = side * 1.30
        return items.map { item in
            switch item {
            case .toon:
                return Slot(items.count == 1 ? 0.48 : 0.21, lower ? 0.31 : 0.50, featuredSide, featuredSide, -9)
            case .origin:
                // Preserve the 2:3 print. The tilted rectangle fills its corners.
                return Slot(0.77, lower ? 0.24 : 0.43, featuredSide * 0.72, featuredSide * 1.08, 12)
            case .music:
                // The opaque headphone art has an extra paper edge outside its frame.
                return Slot(0.14, 0.80, side * 0.85, side * 0.85, -16)
            case .pet: return Slot(0.83, 0.78, side, side, 5)
            case .hobby:
                // Keep the lettering's existing 120% treatment, including its cut edge.
                return Slot(0.49, 0.76, side * 0.96, side * 0.96, -6)
            }
        }
    }
}
#endif
