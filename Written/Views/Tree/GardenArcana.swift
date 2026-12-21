#if WRITTEN_INTERNAL_RECALL
import SwiftUI

extension GardenIdentity {
    var title: String {
        switch self {
        case .star: return "The Star"
        case .magician: return "The Magician"
        case .world: return "The World"
        case .sun: return "The Sun"
        case .bloom: return "The Rose"
        }
    }

    var inscription: String {
        switch self {
        case .star: return "XVII"
        case .magician: return "I"
        case .world: return "XXI"
        case .sun: return "XIX"
        case .bloom: return "✧"
        }
    }

    var portrait: String {
        switch self {
        case .star: return "The dreamer"
        case .magician: return "The maker"
        case .world: return "The explorer"
        case .sun: return "The connector"
        case .bloom: return "In bloom"
        }
    }
}

/// The plates are static. The reveal turns the entire card, including the type,
/// so the drawing never depends on the rotation or a fresh random seed.
struct GardenArcana: View {
    let identity: GardenIdentity?
    static let ratio: CGFloat = 300 / 480

    var body: some View {
        Canvas { graphics, size in
            let unit = size.width / 300
            graphics.scaleBy(x: unit, y: unit)
            graphics.withCGContext { ctx in
                let plate = ArcanaPlate(c: ctx)
                if let identity { plate.front(identity) } else { plate.back() }
            }
            if let identity {
                let title = Text(verbatim: identity.title)
                    .font(.system(size: 31, weight: .regular, design: .serif))
                    .foregroundColor(Color(red: 0.12, green: 0.20, blue: 0.18))
                let index = Text(verbatim: identity.inscription)
                    .font(.system(size: 15, weight: .medium, design: .serif))
                    .kerning(1.1).foregroundColor(.white)
                graphics.draw(title, at: CGPoint(x: 150, y: 423))
                graphics.draw(index, at: CGPoint(x: 151, y: 45))
            }
        }
        .aspectRatio(Self.ratio, contentMode: .fit)
        .clipShape(RoundedRectangle(cornerRadius: 17, style: .continuous))
        .accessibilityHidden(true)
    }
}

private struct ArcanaPlate {
    let c: CGContext
    private let ink = 0x153738, gilt = 0xD7B371, light = 0xFFE4A9, ivory = 0xFCF4DF
    private let rect = CGRect(x: 0, y: 0, width: 300, height: 480)

    private func color(_ hex: Int, _ alpha: CGFloat = 1) -> CGColor {
        CGColor(srgbRed: CGFloat((hex >> 16) & 255) / 255,
                green: CGFloat((hex >> 8) & 255) / 255, blue: CGFloat(hex & 255) / 255, alpha: alpha)
    }

    private func gradient(_ colors: [Int], _ start: CGFloat, _ end: CGFloat) {
        let stops = colors.map { color($0) } as CFArray
        guard let wash = CGGradient(colorsSpace: CGColorSpace(name: CGColorSpace.sRGB),
                                    colors: stops, locations: nil) else { return }
        c.drawLinearGradient(wash, start: CGPoint(x: 150, y: start), end: CGPoint(x: 150, y: end),
                             options: [.drawsBeforeStartLocation, .drawsAfterEndLocation])
    }

    private func place(_ x: CGFloat, _ y: CGFloat, _ angle: CGFloat = 0, _ draw: () -> Void) {
        c.saveGState()
        c.translateBy(x: x, y: y)
        c.rotate(by: angle)
        draw()
        c.restoreGState()
    }

    private func rule(_ x: CGFloat, _ y: CGFloat, _ u: CGFloat, _ v: CGFloat,
                      _ paint: Int, _ width: CGFloat = 0.65) {
        c.setStrokeColor(color(paint))
        c.setLineWidth(width)
        c.move(to: CGPoint(x: x, y: y))
        c.addLine(to: CGPoint(x: u, y: v))
        c.strokePath()
    }

    private func circle(_ x: CGFloat, _ y: CGFloat, _ radius: CGFloat, _ paint: Int, line: CGFloat = 0) {
        let box = CGRect(x: x-radius, y: y-radius, width: 2*radius, height: 2*radius)
        if line > 0 {
            c.setStrokeColor(color(paint))
            c.setLineWidth(line)
            c.strokeEllipse(in: box)
        } else {
            c.setFillColor(color(paint))
            c.fillEllipse(in: box)
        }
    }

    private func shape(_ points: [CGFloat], _ hue: Int) {
        c.move(to: CGPoint(x: points[0], y: points[1]))
        for i in stride(from: 2, to: points.count, by: 2) {
            c.addLine(to: CGPoint(x: points[i], y: points[i+1]))
        }
        c.setFillColor(color(hue))
        c.fillPath()
    }

    private func star(_ x: CGFloat, _ y: CGFloat, _ r: CGFloat, _ hue: Int, count: Int = 4) {
        place(x, y) {
            c.setFillColor(color(hue))
            c.move(to: CGPoint(x: 0, y: -r))
            for i in 1...count*2 {
                let a = CGFloat(i) * .pi / CGFloat(count)
                let length = i % 2 == 1 ? r * 0.23 : (i % 4 == 2 ? r*0.76 : r)
                c.addLine(to: CGPoint(x: sin(a)*length, y: -cos(a)*length))
            }
            c.fillPath()
        }
    }

    private func rays(x: CGFloat, y: CGFloat, inner: CGFloat, length: CGFloat, n: Int, hue: Int) {
        for i in 0..<n {
            place(x, y, CGFloat(i)*2 * .pi/CGFloat(n)) {
                let l = inner + length * (i % 4 == 0 ? 1 : i % 2 == 0 ? 0.78 : 0.49)
                rule(0, -inner, 0, -l, hue, i % 4 == 0 ? 1 : 0.48)
                if i % 4 == 0 { circle(0, -l-3, 1.1, hue) }
            }
        }
    }

    // Fine tapered leaf with a reserved midrib. Repeat it along curved stems.
    private func leaf(_ x: CGFloat, _ y: CGFloat, _ a: CGFloat, _ l: CGFloat, _ hue: Int) {
        place(x, y, a) {
            c.setFillColor(color(hue))
            c.move(to: .zero)
            c.addCurve(to: CGPoint(x: 0, y: -l), control1: CGPoint(x: -l*0.3, y: -l*0.33),
                       control2: CGPoint(x: -l*0.11, y: -l*0.66))
            c.addCurve(to: .zero, control1: CGPoint(x: l*0.18, y: -l*0.76),
                       control2: CGPoint(x: l*0.23, y: -l*0.23))
            c.fillPath()
            rule(0, 0, 0, -l*0.75, ink, 0.42)
        }
    }

    private func sprig(_ x: CGFloat, _ y: CGFloat, _ angle: CGFloat, _ scale: CGFloat) {
        place(x, y, angle) {
            c.scaleBy(x: scale, y: scale)
            var last = CGPoint.zero
            for i in 1...7 {
                let t = CGFloat(i)
                let p = CGPoint(x: t*t*0.45, y: -t*10)
                rule(last.x, last.y, p.x, p.y, gilt, 1.1)
                leaf(p.x, p.y, t*0.09 - 0.74, 22-t, light)
                leaf(p.x, p.y, t*0.09 + 0.78, 21-t, gilt)
                last = p
            }
            leaf(last.x, last.y, 0.52, 17, light)
        }
    }

    private func rails(_ inset: CGFloat, _ radius: CGFloat, _ paint: Int, _ width: CGFloat) {
        let frame = CGPath(roundedRect: rect.insetBy(dx: inset, dy: inset),
                           cornerWidth: radius, cornerHeight: radius, transform: nil)
        c.addPath(frame)
        c.setStrokeColor(color(paint))
        c.setLineWidth(width)
        c.strokePath()
    }

    func back() {
        gradient([0x112931, 0x20544F, 0x112931], 0, 480)
        rails(8, 12, gilt, 1.2)
        rails(13, 9, gilt, 0.6)
        for i in 0..<2 {
            place(150, 240, CGFloat(i) * .pi) {
                for side: CGFloat in [-1, 1] {
                    place(0, 0) {
                        c.scaleBy(x: side, y: 1)
                        sprig(14, -135, 0.55, 1.22)
                        sprig(106, -126, -0.39, 0.95)
                        star(117, -205, 10, light)
                        circle(117, -205, 13, gilt, line: 0.48)
                        rule(20, -206, 93, -206, gilt)
                        star(67, -148, 5, light)
                        star(117, -92, 6, light)
                    }
                }
                star(0, -181, 28, light, count: 8)
                circle(0, -181, 15, gilt, line: 0.8)
                circle(0, -217, 2, light)
                circle(0, -141, 2, light)
            }
        }
        rays(x: 150, y: 240, inner: 81, length: 43, n: 96, hue: gilt)
        for r: CGFloat in [76, 80, 113, 129] { circle(150, 240, r, gilt, line: 0.7) }
        circle(150, 240, 73, ivory)
        place(150, 278) {
            c.scaleBy(x: 0.32, y: 0.32)
            Rose.rose(c, 1)
        }
    }

    func front(_ id: GardenIdentity) {
        let sky: [Int], ridge: Int, shore: Int
        switch id {
        case .star: (sky, ridge, shore) = ([0x101F40, 0x315880, 0xD7989A, 0xFBD79E], 0x535881, 0x102E44)
        case .magician: (sky, ridge, shore) = ([0x301F3C, 0x824563, 0xE88962, 0xF6D697], 0x834F65, 0x30213F)
        case .world: (sky, ridge, shore) = ([0x072E3F, 0x14676C, 0x86B7A3, 0xFFE3AC], 0x367273, 0x0A333C)
        case .sun: (sky, ridge, shore) = ([0x783732, 0xDC693D, 0xF9B754, 0xFFF4B3], 0xC96332, 0x593139)
        case .bloom: (sky, ridge, shore) = ([0x193833, 0x477668, 0xDDC291, 0xFCEDC1], 0x639079, 0x193B38)
        }
        gradient([ivory, 0xF7E9CC], 370, 480)
        rails(5, 14, gilt, 1.2)
        rails(9, 11, 0x997443, 0.58)
        let field = CGPath(roundedRect: CGRect(x: 16, y: 16, width: 268, height: 366),
                           cornerWidth: 9, cornerHeight: 9, transform: nil)
        c.saveGState()
        c.addPath(field)
        c.clip()
        gradient(sky, 20, 286)
        // A fixed star field and small windblown hatch marks on the water.
        for i in 0..<92 {
            let x = CGFloat((i*83 + i*i*7) % 267) + 16
            let y = CGFloat((i*101 + i*i*3) % 204) + 18
            if abs(x-150) < 28 && y < 63 { continue }
            if i % 11 == 0 { star(x, y, 5, ivory) }
            else { circle(x, y, i % 4 == 0 ? 0.95 : 0.48, light) }
        }
        switch id {
        case .star:
            rays(x: 150, y: 147, inner: 37, length: 37, n: 48, hue: light)
            circle(150, 147, 47, light, line: 0.55)
            star(150, 147, 82, light, count: 8)
            star(150, 147, 59, ivory)
            for i in 0..<7 {
                let a = CGFloat(i) * .pi / 3
                star(150-93*cos(a/2), 155-73*sin(a/2), i % 2 == 0 ? 10 : 6, ivory, count: 8)
            }
            for i: CGFloat in [0, 12, 17] { rule(50+i, 191, 92+i, 149, light, 0.65) }
            star(50, 191, 6, ivory)
        case .sun:
            rays(x: 150, y: 158, inner: 64, length: 55, n: 64, hue: light)
            circle(150, 158, 60, light, line: 1)
            circle(150, 158, 55, 0xFFDC7C)
            circle(150, 158, 49, 0xFFEDAE)
            for i: CGFloat in [0, 1] {
                place(130+54*i, 158+22*i, -0.38+i*0.55) {
                    c.scaleBy(x: 1-i*0.3, y: 1-i*0.3)
                    shape([-40,-12, -19,-11, -2,-2, 5,-7, 14,-6, 37,-25, 23,-4, 9,1,
                           7,6, 1,4, -18,21, -10,7, -25,10, -7,0, -18,-5], shore)
                }
            }
        case .world:
            rays(x: 150, y: 154, inner: 74, length: 20, n: 48, hue: gilt)
            place(150, 154, 0.34) {
                circle(0, 0, 69, light, line: 1.45)
                c.setStrokeColor(color(light))
                c.setLineWidth(0.67)
                for w: CGFloat in [23, 48, 62] {
                    c.strokeEllipse(in: CGRect(x: -w, y: -69, width: w*2, height: 138))
                    c.strokeEllipse(in: CGRect(x: -69, y: -w, width: 138, height: w*2))
                }
                rule(-74, 0, 74, 0, light)
                rule(0, -76, 0, 76, light)
                star(44, -53, 14, ivory)
            }
        case .magician:
            rays(x: 150, y: 155, inner: 56, length: 40, n: 56, hue: gilt)
            circle(150, 155, 61, gilt, line: 0.75)
            star(150, 108, 30, ivory, count: 8)
            // A single continuous golden thread in the shape of infinity.
            for i in 0...144 {
                let a = CGFloat(i)*2 * .pi/144
                let p = CGPoint(x: 150+45*cos(a), y: 161+17*sin(2*a))
                if i == 0 { c.move(to: p) } else { c.addLine(to: p) }
            }
            c.setStrokeColor(color(light))
            c.setLineWidth(3)
            c.strokePath()
            for i in 0..<12 {
                star(150+sin(CGFloat(i))*13, 193+CGFloat(i)*6, i % 4 == 0 ? 6 : 2, ivory)
            }
        case .bloom:
            rays(x: 150, y: 160, inner: 84, length: 22, n: 64, hue: light)
            circle(150, 160, 81, gilt, line: 1.2)
            circle(150, 160, 77, ivory)
            place(150, 205) { c.scaleBy(x: 0.36, y: 0.36); Rose.rose(c, 1) }
        }

        shape([0,222, 31,210, 65,242, 90,231, 127,257, 167,268, 199,237, 215,246, 273,201,
               300,215, 300,302, 0,302], ridge)
        shape([0,241, 32,230, 57,261, 97,271, 123,288, 182,288, 231,253, 262,249, 300,228,
               300,304, 0,304], shore)
        c.saveGState()
        c.clip(to: CGRect(x: 0, y: 284, width: 300, height: 108))
        gradient([sky[3], sky[1], shore], 284, 375)
        for i in 1...70 {
            let t = CGFloat(i)
            let y = 284 + t*1.25
            let x = 150 + sin(t*9.21)*(7+t*0.7)
            let l = 1.5 + abs(sin(t*2.9))*(7+t*0.2)
            rule(x-l, y, x+l, y, light, i % 3 == 0 ? 1.4 : 0.55)
            let u = CGFloat(i*47 % 244) + 22
            rule(u, y, u+9, y, ridge, 0.55)
        }
        c.restoreGState()
        if id == .world {
            shape([107,312, 199,310, 188,320, 119,320], shore)
            rule(150, 236, 150, 315, shore, 2)
            shape([147,238, 147,305, 102,306], ivory)
            shape([154,245, 156,304, 195,304], light)
            shape([150,236, 150,246, 175,242], 0xC34F35)
        }
        if id == .magician {
            for side: CGFloat in [-1, 1] {
                place(150, 310) {
                    c.scaleBy(x: side, y: 1)
                    shape([0,-28, 29,-39, 84,-30, 97,6, 26,1, 0,11], shore)
                    shape([0,-32, 31,-45, 80,-38, 95,2, 31,-4, 0,8], light)
                    shape([0,-32, 34,-58, 67,-52, 86,-10, 36,-14, 0,4], ivory)
                    for i in 0..<5 {
                        let y = CGFloat(i)*6
                        rule(12, -32+y, 35, -49+y, gilt)
                        rule(35, -49+y, 58+y*0.5, -45+y, gilt)
                    }
                }
            }
        }
        for side: CGFloat in [-1, 1] {
            place(150, 0) {
                c.scaleBy(x: side, y: 1)
                shape([0,389, 0,377, 49,358, 67,335, 99,316, 111,286, 141,269, 151,385], shore)
                sprig(73, 378, 0.02, 1.08)
                sprig(78, 380, -1.18, 0.84)
                sprig(115, 369, -0.17, 1.04)
                rule(16, 45, 85, 45, gilt)
                star(96, 45, 5, light)
                star(37, 45, 9, light, count: 8)
                star(77, 348, 6, light)
            }
        }
        c.restoreGState()
        c.addPath(field)
        c.setStrokeColor(color(0xAE8644))
        c.setLineWidth(1.2)
        c.strokePath()
        for side: CGFloat in [-1, 1] {
            rule(150+14*side, 454, 150+87*side, 454, gilt)
            circle(150+91*side, 454, 1.5, gilt)
            star(150+117*side, 421, 8, 0xAD7D3A)
        }
        star(150, 454, 9, 0xAD7D3A, count: 8)
    }
}
#endif
