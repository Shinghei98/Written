import CoreGraphics
import Foundation

/// Written's 300 × 480 point tarot back. The same paths can be painted in a
/// SwiftUI Canvas or in the high-resolution plate used by the animation.
struct CelestialCardBack {
    let c: CGContext

    private func ink(_ hue: Int) -> CGColor {
        CGColor(srgbRed: CGFloat(hue >> 16 & 255) / 255,
                green: CGFloat(hue >> 8 & 255) / 255, blue: CGFloat(hue & 255) / 255, alpha: 1)
    }
    private let foil = 0xF9C26B

    private func circle(_ x: CGFloat, _ y: CGFloat, _ r: CGFloat, filled: Bool = false) {
        let box = CGRect(x: x-r, y: y-r, width: 2*r, height: 2*r)
        if filled { c.fillEllipse(in: box) } else { c.strokeEllipse(in: box) }
    }
    private func line(_ x: CGFloat, _ y: CGFloat, _ u: CGFloat, _ v: CGFloat) {
        c.move(to: CGPoint(x: x, y: y))
        c.addLine(to: CGPoint(x: u, y: v))
    }
    private func bend(_ x: CGFloat, _ y: CGFloat, _ cx: CGFloat, _ cy: CGFloat,
                      _ dx: CGFloat, _ dy: CGFloat, _ u: CGFloat, _ v: CGFloat) {
        c.move(to: CGPoint(x: x, y: y))
        c.addCurve(to: CGPoint(x: u, y: v), control1: CGPoint(x: cx, y: cy),
                   control2: CGPoint(x: dx, y: dy))
    }
    private func glint(x: CGFloat, y: CGFloat, r: CGFloat) {
        c.saveGState()
        c.translateBy(x: x, y: y)
        c.scaleBy(x: r*0.81, y: r)
        c.move(to: CGPoint(x: 0, y: -1))
        for i in 0..<4 {
            let a = CGFloat(i) * .pi / 2
            let east = CGPoint(x: cos(a), y: sin(a))
            let north = CGPoint(x: sin(a), y: -cos(a))
            c.addCurve(to: east, control1: CGPoint(x: north.x*0.22, y: north.y*0.22),
                       control2: CGPoint(x: east.x*0.22, y: east.y*0.22))
        }
        c.closePath()
        c.fillPath()
        c.restoreGState()
    }

    // One quarter of two concentric frames. Their corners are concave and
    // centered on the same point, leaving space for the four printed stars.
    private func corner(_ inset: CGFloat, _ radius: CGFloat) {
        let delta = inset-16
        let tangent = sqrt(radius*radius-delta*delta)
        let a = asin(delta/radius)
        c.move(to: CGPoint(x: 150, y: inset))
        c.addLine(to: CGPoint(x: 16+tangent, y: inset))
        c.addArc(center: CGPoint(x: 16, y: 16), radius: radius, startAngle: a,
                 endAngle: .pi/2-a, clockwise: false)
        c.addLine(to: CGPoint(x: inset, y: 240))
        c.strokePath()
    }

    private func quarter() {
        c.setLineWidth(1.65)
        corner(16, 25)
        corner(26, 37)
        glint(x: 24, y: 24, r: 8.5)
        c.setLineWidth(1.62)
        circle(43, 92, 6.25)
        circle(88, 50, 6.25)

        // Tangent branches, scalloped rays and the horizontal compass point.
        // All stop at the medallion so the nib reads clearly.
        c.setLineWidth(1.54)
        let start = 16 + 37 / sqrt(CGFloat(2))
        let bearing = atan2(150-start, 240-start)
        let u = sin(bearing), v = cos(bearing)
        let x = 150-112*u, y = 240-112*v
        let bx = 150-174*u, by = 240-174*v
        line(start, start, 150-55*u, 240-55*v)
        bend(bx, by, 58, 76, 32, 58, 26, 67)
        bend(bx, by, 64, 73, 61, 36, 68, 26)
        bend(x, y, 119, 175, 143, 191, 150, 128)
        line(x, y, 150-55*sin(0.672), 240-55*cos(0.672))
        line(26, 240, 95, 240)
        line(38, 240, 150-55*cos(0.205), 240-55*sin(0.205))
        c.strokePath()
    }

    private func sunAndMoon() {
        c.setLineWidth(1.68)
        circle(150, 80, 12)
        for i in 0..<12 {
            let a = CGFloat(i) * .pi / 6
            let r: CGFloat = i % 3 == 0 ? 29 : 25.5
            line(150+12*cos(a), 80+12*sin(a), 150+r*cos(a), 80+r*sin(a))
        }
        line(150, 26, 150, 51)
        line(150, 109, 150, 128)
        line(150, 352, 150, 359)
        // Crescent with points facing the foot of the card.
        bend(115, 403, 108, 379, 126, 359, 150, 359)
        bend(150, 359, 174, 359, 192, 379, 185, 403)
        bend(115, 403, 126, 368, 174, 368, 185, 403)
        line(150, 376.75, 150, 454)
        c.strokePath()
    }

    func draw() {
        c.saveGState()
        defer { c.restoreGState() }
        let colors = [0x0C1931, 0x142345, 0x0C1931].map(ink) as CFArray
        let gradient = CGGradient(colorsSpace: CGColorSpace(name: CGColorSpace.sRGB),
                                  colors: colors, locations: nil)!
        c.drawLinearGradient(gradient, start: .zero, end: CGPoint(x: 300, y: 480),
                             options: [.drawsBeforeStartLocation, .drawsAfterEndLocation])
        c.setStrokeColor(ink(foil))
        c.setFillColor(ink(foil))
        c.setLineCap(.round)
        c.setLineJoin(.round)
        for sx: CGFloat in [1, -1] {
            for sy: CGFloat in [1, -1] {
                c.saveGState()
                c.translateBy(x: sx < 0 ? 300 : 0, y: sy < 0 ? 480 : 0)
                c.scaleBy(x: sx, y: sy)
                quarter()
                c.restoreGState()
            }
        }
        c.setLineWidth(1.62)
        circle(150, 240, 112)
        circle(150, 240, 55)
        sunAndMoon()
        for (x,y,r): (CGFloat,CGFloat,CGFloat) in [
            (55,132,1), (94,85,0.98), (117,112,0.88), (182,109,1.06), (202,76,0.79),
            (252,137,0.9), (81,194,1.0), (209,199,0.83), (61,284,0.81), (232,274,1.05),
            (95,318,0.83), (179,333,1.03), (46,349,0.85), (246,353,1.04),
            (110,421,1.0), (190,429,0.86), (207,395,0.79)
        ] { circle(x, y, r, filled: true) }
        wordmark()
    }

    // Outline traced from WrittenLogo.imageset/written.png in its 1024-unit
    // coordinates. Keeping the nib as straight edges preserves its chisel tip.
    private func wordmark() {
        c.saveGState()
        defer { c.restoreGState() }
        c.translateBy(x: 151.5, y: 238)
        c.scaleBy(x: 69/575, y: 69/575)
        c.translateBy(x: -511.3, y: -511.7)
        c.move(to: CGPoint(x: 737.9, y: 407.1))
        let curves: [[CGFloat]] = [
            [686,508.2,635.5,623.5,574.5,718.5],
            [536.2,777.8,475.6,791.7,462.4,711.5],
            [455.7,661.6,467.3,611.7,471.8,562.4],
            [434,614,403.8,673.7,363.3,723.5],
            [326.6,772.6,258.5,799.4,230.7,730.5],
            [206.1,657.1,259,519.6,287.9,450.5],
            [299.1,426.5,332.8,441.5,324.9,466.5],
            [296,530.5,255.4,640.1,266.8,710.5],
            [281.7,761.2,330.7,701.3,344.9,680.5],
            [377.1,646.9,441.8,504.1,482,505.4],
            [539.2,507,495.3,636.7,500.9,675.5],
            [500.5,756.1,525.5,720.8,554.2,676.5],
            [609.9,583.6,655.9,482.5,704.8,386.4]
        ]
        for p in curves {
            c.addCurve(to: CGPoint(x: p[4], y: p[5]), control1: CGPoint(x: p[0], y: p[1]),
                       control2: CGPoint(x: p[2], y: p[3]))
        }
        for (x,y): (CGFloat,CGFloat) in [
            (718.2,376.2),(716.4,365.2),(722.3,357.8),(736.3,294.6),
            (790.6,251.5),(798.5,257.2),(791.6,328.4),(749.9,375.3),
            (747.1,383.8),(739.5,386.8)
        ] { c.addLine(to: CGPoint(x: x, y: y)) }
        c.closePath()
        c.fillPath()
    }
}

