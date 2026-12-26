import Foundation
import CoreGraphics
import ImageIO

/// Hand-inked in Written's original 1254 × 1142 sapling coordinates. +y points down.
/// The bud and reveal are independent. An unresolved analysis keeps bloom at zero.
enum Rose {
    static let paper = CGColor(srgbRed: 243/255, green: 239/255, blue: 233/255, alpha: 1)
    static let junction = CGPoint(x:638, y:97)
    static func ease(_ x: CGFloat, _ start: CGFloat, _ end: CGFloat) -> CGFloat {
        let t = min(1, max(0, (x-start)/(end-start)))
        return t*t*(3-2*t)
    }

    /// Each glaze has its own lighting, paper texture and reserves. The patches
    /// are packed together and travel with the petals, including the inner curl.
    struct Wash {
        enum Hue { case red, green }
        let hue: Hue
        let amount: CGFloat

        static func foliage(bloom: CGFloat) -> Wash {
            Wash(hue: .green, amount: 0.26*ease(bloom,0,0.29) + 0.74*ease(bloom,0,0.9))
        }

        static let sapling = load("SaplingWash")
        // Atlas order: outer backs (0–3), rotating heart (4–10), side
        // and front petals (11–16), sepals (17–19), neck, stem and two leaves.
        static let glazes: [CGImage?] = {
            let atlas = load("RoseGlazes", ext: "jpg")
            // Materialise the tiles once. A crop alone shares the full JPEG
            // backing store and forces large resamples on every unfolding petal.
            let side = (atlas?.width ?? 0) / 5
            let format = CGImageAlphaInfo.noneSkipFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue
            return (0..<24).map { index in
                let bounds = CGRect(x: (index % 5)*side, y: (index / 5)*side, width: side, height: side)
                guard let tile = atlas?.cropping(to: bounds),
                      let bitmap = CGContext(data: nil, width: side, height: side, bitsPerComponent: 8,
                                             bytesPerRow: 0, space: CGColorSpace(name: CGColorSpace.sRGB)!,
                                             bitmapInfo: format) else { return nil }
                bitmap.draw(tile, in: CGRect(origin: .zero, size: bounds.size))
                return bitmap.makeImage()
            }
        }()

        private static func load(_ name: String, ext: String = "png") -> CGImage? {
            guard let url = Bundle.main.url(forResource: name, withExtension: ext),
                  let source = CGImageSourceCreateWithURL(url as CFURL, nil) else { return nil }
            return CGImageSourceCreateImageAtIndex(source, 0, [
                kCGImageSourceShouldCacheImmediately: true
            ] as CFDictionary)
        }

        static func deposit(_ image: CGImage, in r: CGRect, on c: CGContext, amount: CGFloat) {
            c.saveGState()
            c.setAlpha(amount)
            c.translateBy(x: r.minX, y: r.maxY)
            c.scaleBy(x: 1, y: -1)
            c.interpolationQuality = .low
            c.draw(image, in: CGRect(origin: .zero, size: r.size))
            c.restoreGState()
        }
    }

    private final class Pen {
        let c: CGContext
        let p: CGFloat
        let wash: Wash
        private var plate: Int
        private var mask: CGPath?

        init(c: CGContext, p: CGFloat, wash: Wash, plate: Int) {
            self.c = c
            self.p = p
            self.wash = wash
            self.plate = plate
        }

        private func stroke(_ points: [CGFloat], _ width: CGFloat, fill: Bool) {
            precondition(points.count >= 8 && points.count % 6 == 2)
            let edge = CGMutablePath()
            edge.move(to: CGPoint(x:points[0], y:points[1]))
            let material = wash.amount
            let red = wash.hue == .red
            for i in stride(from: 2, to: points.count, by: 6) {
                edge.addCurve(to: CGPoint(x: points[i+4], y: points[i+5]),
                              control1: CGPoint(x: points[i], y: points[i+1]),
                              control2: CGPoint(x: points[i+2], y: points[i+3]))
            }
            c.saveGState()
            defer { c.restoreGState() }
            if fill {
                let surface = plate
                plate += 1
                edge.closeSubpath()
                mask = edge
                let rect = edge.boundingBoxOfPath
                let box = rect.insetBy(dx: -0.06*rect.width, dy: -0.06*rect.height)
                // Each swatch has a 6% margin for color that reaches the very edge.
                c.addPath(edge)
                c.setFillColor(paper)
                c.fillPath()
                if material > 0, let pigment = Wash.glazes[surface] {
                    c.saveGState()
                    c.addPath(edge)
                    c.clip()
                    Wash.deposit(pigment, in: box, on: c, amount: material)
                    c.restoreGState()
                }
            } else if let mask {
                c.addPath(mask)
                c.clip()
            }
            // The Blush washes already contain the painted creases. Fade
            // the graphite construction lines as the pigment takes over.
            let graphite = 1 - ease(material,0,0.68)
            let color: (CGFloat, CGFloat, CGFloat) = red ? (0.76,0.215,0.315) : (0.39,0.36,0.15)
            func channel(_ target: CGFloat) -> CGFloat { target + (0.14 - target)*graphite }
            let contour: CGFloat = red ? 0.78 : 0.83
            let alpha = fill ? contour + (0.90-contour)*graphite : 0.9*(1-material)
            c.setStrokeColor(CGColor(srgbRed: channel(color.0), green: channel(color.1),
                                     blue: channel(color.2), alpha: alpha))
            let weight: CGFloat = red ? 0.22 : 0.29
            c.setLineWidth(width * (weight + (0.74-weight)*graphite))
            c.setLineJoin(.round)
            c.addPath(edge)
            c.strokePath()
        }

        private func mixed(_ shut: [CGFloat], _ open: [CGFloat]) -> [CGFloat] {
            precondition(shut.count == open.count)
            return zip(shut,open).map { a,b in a + (b-a)*p }
        }
        func petal(_ shut: [CGFloat], _ open: [CGFloat], _ width: CGFloat = 3.15) {
            stroke(mixed(shut,open), width, fill: true)
        }
        func line(_ shut: [CGFloat], _ open: [CGFloat], _ width: CGFloat = 1.05) {
            stroke(mixed(shut,open), width, fill: false)
        }
        func fixed(_ points: [CGFloat], _ width: CGFloat, fill: Bool = true) {
            stroke(points, width, fill: fill)
        }
    }

    typealias Blossom = (CGContext, CGFloat) -> Void
    static func draw(on c: CGContext, bud: CGFloat, bloom: CGFloat,
                     onSapling: Bool = true, flower: Blossom? = nil) {
        guard bud > 0 else { return }
        let b = ease(bud, 0, 1)
        let t = min(1, max(0, bloom)) * b
        c.saveGState()
        defer { c.restoreGState() }
        let foliage = Wash.foliage(bloom: t)
        growLeaves(c, b, foliage)
        // The garden supplies these petioles in the sapling artwork. On the
        // question and reveal screens the flower is drawn on its own.
        if !onSapling {
            let tint = foliage.amount
            c.setStrokeColor(CGColor(srgbRed: 0.20 + 0.26*tint, green: 0.20 + 0.23*tint,
                                     blue: 0.20 + 0.01*tint, alpha: 1))
            c.setLineWidth(1.9)
            c.setLineCap(.round)
            c.move(to: CGPoint(x:619, y:121))
            c.addQuadCurve(to: CGPoint(x:638.5, y:137), control: CGPoint(x:631, y:129))
            c.move(to: CGPoint(x:655, y:117))
            c.addQuadCurve(to: CGPoint(x:639, y:135), control: CGPoint(x:645, y:125))
            c.strokePath()
        }
        c.translateBy(x:junction.x, y:junction.y)
        // Replace the terminal at x=631...645, y=67...97 and continue the stem.
        c.setFillColor(paper)
        c.fill(CGRect(x:-9,y:-33,width:18,height:33))
        // Taper the overlap into the old stem to avoid a hard crossbar.
        c.move(to: CGPoint(x:-4, y:-1))
        c.addLine(to: CGPoint(x:4, y:-1))
        c.addLine(to: CGPoint(x:2, y:14))
        c.addLine(to: CGPoint(x:-2, y:14))
        c.fillPath()
        let root = Pen(c:c,p:b,wash:foliage,plate:21)
        let lift = 33*b + 11*ease(t,0,0.48)
        let lean = 1*b + 4*sin(.pi*ease(t,0,1)) - 3*ease(t,0.48,1)
        root.fixed([1.6,47, -1.7,32,-1.7,8,-1.65,0,
                    -1.6,-3, lean-2.4,-lift*0.64, lean-2.45,-lift-3,
                    lean-1,-lift-4, lean+1,-lift-4, lean+2.7,-lift-3,
                    lean+2,-lift*0.58, 1.6,-2, 1.55,0,
                    1.65,14,1.9,34,1.6,47],1.46)
        root.fixed([-0.3,33, -1.1,14,lean+0.35,-lift*0.74,lean-1,-lift-2],0.92,fill:false)
        c.translateBy(x:lean,y:-lift)
        c.rotate(by: -0.045*b + 0.03*ease(t,0.28,1))
        let scale = 0.23 + 0.77*b
        c.scaleBy(x:scale*(0.67 + 0.33*b), y:scale)
        if let flower { flower(c,t) }
        else { rose(c, t) }
    }

    /// Each blade grows from its own joint, veins included.
    private static func growLeaves(_ c: CGContext, _ growth: CGFloat, _ wash: Wash) {
        // Cover only the old blades, so a second outline can't show through
        // as the leaves lift. The large leaves begin outside these bounds.
        c.setFillColor(paper)
        c.fill(CGRect(x:546,y:84,width:73,height:43))
        c.fill(CGRect(x:655,y:75,width:66,height:48))

        // The petiole continues into a graphite midrib. Each side vein has
        // a gentler grey and tapers to the paper before it reaches the edge.
        func vein(_ v: [CGFloat], midrib: Bool = false) {
            let width: CGFloat = midrib ? 0.405 : 0.235
            let path = CGMutablePath()
            let dx = v[2]-v[0], dy = v[3]-v[1]
            let scale = width / max(0.001, hypot(dx, dy))
            let nx = -dy*scale, ny = dx*scale
            path.move(to: CGPoint(x: v[0]+nx, y: v[1]+ny))
            path.addCurve(to: CGPoint(x:v[6], y:v[7]),
                          control1: CGPoint(x:v[2]+nx, y:v[3]+ny),
                          control2: CGPoint(x:v[4]+0.38*nx, y:v[5]+0.38*ny))
            path.addCurve(to: CGPoint(x:v[0]-nx, y:v[1]-ny),
                          control1: CGPoint(x:v[4]-0.38*nx, y:v[5]-0.38*ny),
                          control2: CGPoint(x:v[2]-nx, y:v[3]-ny))
            c.addPath(path)
            c.setFillColor(gray: midrib ? 0.22 : 0.39, alpha: (midrib ? 0.73 : 0.56) * (1 - wash.amount))
            c.fillPath()
        }

        func blade(at base: CGPoint, tilt: CGFloat, plate: Int, draw: (Pen) -> Void) {
            c.saveGState()
            defer { c.restoreGState() }
            c.translateBy(x: base.x, y: base.y)
            c.rotate(by: tilt * sin(.pi * growth))
            c.scaleBy(x: 1 + 0.72*growth, y: 1 + 0.80*growth)
            c.translateBy(x: -base.x, y: -base.y)
            draw(Pen(c:c, p:growth, wash:wash, plate:plate))
        }

        blade(at: CGPoint(x:619,y:121), tilt:0.06, plate:22) { pen in
            pen.fixed([619,121,616,105,610,99,597,93, 585,88,570,92,554,93,
                       566,99,573,113,586,118, 600,123,609,119,619,121],1.86)
            vein([619,121,600,106,578,100,554,93], midrib:true)
            vein([612,116,611,109,608,105,605,102])
            vein([608.5,113.7,604,116,599,117,592,117])
            vein([599.9,109,599,102,595,97,590,94.5])
            vein([596.1,107.3,592,110,586,112,580,111])
            vein([587.1,103.5,585,98,581,95,576,94])
            vein([583.1,102,580,103.7,576,104,571,103])
        }
        blade(at: CGPoint(x:655,y:117), tilt:-0.055, plate:23) { pen in
            pen.fixed([655,117,656,101,665,91,680,85, 691,81,701,83,712,82,
                       703,90,700,101,688,108, 678,116,666,117,655,117],1.86)
            vein([655,117,677,103,681,91,712,82], midrib:true)
            vein([662.2,112,662,107,663.5,102,666,98])
            vein([665.4,109.6,670,111,676,111,681,109])
            vein([672.1,104.2,672,98,674,93,677,90])
            vein([674.8,102,680,104,686,104,691,102])
            vein([681,96.9,682,91.5,685,88,689,86])
            vein([683.9,94.9,688,96,694,95.6,698,93])
        }
    }

    /// A petal has a tightly wrapped start, a lifted cup and a reflexed lip.
    /// The leading edge travels before the underside is visible. The foot stays buried.
    private struct Fold {
        let pen: Pen
        let spread: CGFloat
        let roll: CGFloat
        init(_ c: CGContext, _ time: CGFloat, _ start: CGFloat, _ end: CGFloat, wash: Wash, plate: Int) {
            let u = (time-start)/(end-start)
            spread = ease(u,0,0.88)
            roll = ease(u,0.34,1)
            let tint = Wash(hue: wash.hue, amount: wash.amount * (0.84 + 0.16*spread))
            pen = Pen(c:c, p:roll, wash:tint, plate: plate)
        }
        func pointSet(_ bud:[CGFloat], _ cup:[CGFloat], _ reflex:[CGFloat]) -> [CGFloat] {
            precondition(cup.count == bud.count && cup.count == reflex.count)
            return bud.indices.map { i in
                let lifted = bud[i] + (cup[i]-bud[i])*spread
                return lifted + (reflex[i]-cup[i])*roll
            }
        }
        func petal(_ bud:[CGFloat], _ cup:[CGFloat], _ reflex:[CGFloat], _ w:CGFloat = 3.5) {
            pen.fixed(pointSet(bud,cup,reflex),w)
        }
        func crease(_ bud:[CGFloat], _ cup:[CGFloat], _ reflex:[CGFloat], _ w:CGFloat = 1.12) {
            guard w > 0 else { return }
            let path = pointSet(bud,cup,reflex)
            pen.line(path,path,w)
        }
    }

    static func rose(_ c: CGContext, _ t: CGFloat) {
        let red = Wash(hue: .red, amount: 0.23*ease(t,0,0.28) + 0.77*ease(t,0,0.95))
        let green = Wash.foliage(bloom: t)
        // An initial rise, before the widening of the corolla. Steady the stem so
        // the turn reads inside the flower instead of as a nod of the whole plant.
        c.saveGState()
        defer { c.restoreGState() }
        let rise = sin(.pi * ease(t,0,0.58))
        c.scaleBy(x:1, y:1+0.064*rise+0.215*ease(t,0.24,1))
        // Keep the whorl down inside the bud while its outer petals are clasped.
        // Only their overlapping edges are visible until the sepals let go.
        let closed = 1 - ease(t,0.075,0.45)
        // As the guards lift, the floral cup remains visible between the
        // sepal whorl and the stalk. Keep its narrow foot over the stalk.
        let cup = Pen(c:c,p:ease(t,0.05,0.54),wash:green,plate:20)
        cup.petal(
            [-2,2,-5,-4,-14,-5,-12,-23, -6,-29,9,-30,12,-23,
             14,-9,5,-5,2,2, 1,3,-1,3,-2,2],
            [-2.02,19.46,-1.93,14.24,-15.98,17.09,-9.9,-5.34, -8.53,-7.51,8.13,-7.31,14.76,-5.03,
             16.69,17.22,3.08,13.76,2.31,19.78, 1.4,20.1,-1.1,20,-2.02,19.46],2.5)
        cup.line([-2,1,-6,-6,-7,-8,-8,-17],
                 [9.93,3.96,10.82,9.99,4.76,13.23,3.71,15.96],1.2)
        c.saveGState()
        c.translateBy(x: -3*closed, y: -13*closed)
        c.scaleBy(x: 1-0.38*closed, y: 1-0.27*closed)
        let rear = Fold(c,t,0.14,0.87,wash:red,plate:0)
        rear.petal(
            [0,-7, -32,-12,-40,-71,-23,-106, -16,-120,-3,-135,6,-132, 16,-129,21,-112,26,-99, 41,-51,20,-12,0,-7],
            [0,-7, -62,-15,-88,-146,-59,-188, -47,-205,-23,-203,-7,-211, 22,-226,59,-203,65,-182, 85,-122,36,-39,0,-7],
            [0,-7, -57,-19,-106,-149,-78,-190, -57,-221,-40,-208,-15,-218, 9,-237,68,-215,69,-187, 87,-142,49,-23,0,-7])
        rear.crease(
            [-22,-108,-9,-121,-9,-125,2,-123, 9,-122,14,-118,20,-112],
            [-64,-175,-60,-200,-37,-190,-13,-202, 14,-216,39,-209,57,-193],
            [-78,-190,-48,-181,-40,-199,-15,-203, 24,-210,35,-188,78,-189],2.18)
        let west = Fold(c,t,0.125,0.79,wash:red,plate:1)
        west.petal(
            [-2,-4,-45,-26,-45,-72,-27,-107, -16,-118,-6,-113,8,-110, 22,-96,18,-25,-2,-4],
            [-2,-4,-89,-40,-92,-132,-80,-171, -72,-196,-42,-194,-23,-190, 5,-144,39,-35,-2,-4],
            [-2,-4,-64,-32,-143,-110,-118,-162, -113,-197,-83,-205,-34,-187, 4,-150,54,-33,-2,-4])
        west.crease(
            [-27,-107,-25,-109,-16,-112,6,-110],
            [-80,-171,-71,-189,-56,-184,-23,-190],
            [-118,-162,-95,-192,-62,-177,-34,-187],2.5)
        let east = Fold(c,t,0.108,0.798,wash:red,plate:2)
        east.petal(
            [0,-8, -20,-35,-27,-91,-6,-104, 17,-111,31,-98,34,-82, 41,-50,28,-20,0,-8],
            [0,-8,-19,-101,-29,-187,20,-193, 49,-196,77,-181,85,-160, 104,-95,82,-20,0,-8],
            [0,-8,-22,-94,-26,-170,30,-182, 87,-195,115,-181,130,-144, 112,-97,100,-25,0,-8])
        east.crease(
            [-6,-104,9,-106,20,-100,28,-96],
            [20,-193,44,-183,72,-189,85,-160],
            [30,-182,66,-188,91,-145,130,-144],2.5)

        middle(c,t,red)
        c.restoreGState()
        guards(c,t,red)
        calyx(c,t,green)
    }

    private static func middle(_ c:CGContext,_ t:CGFloat,_ red:Wash) {
        let back = Fold(c,t,0.145,0.856,wash:red,plate:3)
        back.petal(
            [0,-10,-46,-34,-24,-104,-9,-110, 3,-115,14,-114,21,-105, 48,-69,22,-23,0,-10],
            [0,-10,-77,-42,-73,-170,-29,-177, -8,-180,27,-200,46,-173, 77,-128,61,-39,0,-10],
            [0,-10,-84,-62,-103,-161,-51,-180, -14,-202,22,-203,59,-169, 100,-136,63,-38,0,-10],3.0)
        back.crease(
            [-10,-122,-2,-124,5,-123,14,-117],
            [-29,-177,-12,-179,30,-189,46,-173],
            [-51,-180,-15,-169,21,-197,59,-169],2.2)
        heart(c,t,red)
        let a = Fold(c,t,0.175,0.9,wash:red,plate:11)
        a.petal(
            [0,-9,-28,-14,-47,-68,-23,-107, -16,-118,-4,-117,5,-117, 2,-90,27,-62,23,-37, 21,-22,8,-15,0,-9],
            [0,-9,-68,-39,-88,-101,-65,-150, -54,-170,-45,-172,-35,-177, -47,-110,8,-111,35,-89, 55,-61,35,-28,0,-9],
            [0,-9,-77,-32,-117,-78,-100,-143, -95,-163,-78,-176,-61,-185, -75,-126,-24,-124,27,-88, 49,-63,37,-36,0,-9],3.1)
        a.crease(
            [-23,-107,-14,-105,-7,-112,5,-117],
            [-65,-150,-53,-148,-43,-151,-35,-177],
            [-100,-143,-85,-146,-68,-152,-61,-185],2.3)
        a.crease(
            [-20,-104,-22,-85,-20,-56,-4,-41],
            [-44,-141,-41,-112,-24,-112,-16,-104],
            [-67,-149,-74,-119,-56,-112,-40,-105])
        let b = Fold(c,t,0.226,0.913,wash:red,plate:12)
        b.petal(
            [-2,-9,-25,-17,-44,-71,-23,-94, -24,-113,-13,-121,6,-122, 32,-116,41,-78,35,-53, 29,-27,15,-11,-2,-9],
            [-2,-9,-26,-18,-48,-83,-24,-109, 7,-139,42,-111,56,-153, 80,-153,85,-119,83,-98, 73,-53,45,-23,-2,-9],
            [-2,-9,-28,-16,-52,-77,-15,-90, 31,-107,74,-114,73,-161, 97,-151,120,-125,107,-89, 94,-40,39,-16,-2,-9],3.1)
        b.crease(
            [6,-122,14,-111,26,-110,32,-77],
            [56,-153,65,-130,82,-130,83,-98],
            [73,-161,79,-132,99,-135,107,-89],2.4)
        b.crease(
            [-9,-101,-13,-77,-11,-73,-8,-39],
            [52,-139,40,-121,9,-118,1,-112],
            [68,-137,65,-114,40,-104,19,-96])
    }

    private static func heart(_ c:CGContext,_ t:CGFloat,_ red:Wash) {
        // Opening changes the view down the throat. Rotate in the flower's plane,
        // before foreshortening. Each nested set unwinds on its own schedule.
        let reach = ease(t,0.125,0.855)
        let opening = ease(t,0.31,0.96)
        let spread = 0.34+0.49*reach+0.09*opening
        c.saveGState()
        defer { c.restoreGState() }
        c.translateBy(x:-3*reach,y:-105-23*reach)
        c.scaleBy(x:spread, y:spread*(0.60+0.33*opening))
        let outer = Pen(c:c,p:ease(t,0.375,0.91),wash:red,plate:4)
        let inner = Pen(c:c,p:ease(t,0.5,0.97),wash:red,plate:5)
        c.rotate(by:0.52*(1-outer.p)-0.04)
        outer.petal([-58,26,-80,-22,-60,-46,-13,-50, 30,-54,58,-32,58,3, 56,35,-30,71,-58,26],
                    [-69,25,-89,-25,-42,-75,9,-65, 46,-58,75,-33,65,5, 56,43,-46,70,-69,25],3.6)
        outer.line([-58,-28,-31,-55,-15,-43,22,-46],
                   [-64,-33,-40,-73,-6,-41,31,-57],2.45)
        c.saveGState()
        c.rotate(by:0.64*(1-inner.p)-0.16)
        inner.petal([-32,38,-60,2,-22,-50,27,-35, 54,-27,53,24,27,31, 4,37,-10,41,-32,38],
                    [-36,37,-57,-11,-20,-52,36,-42, 60,-24,56,30,12,44, -5,50,-16,44,-36,37],3.15)
        c.saveGState()
        c.rotate(by:0.5*(1-ease(t,0.59,1)))
        inner.petal([-28,4,-20,-36,31,-24,25,6, 18,29,-37,29,-28,4],
                    [-35,-4,-31,-34,29,-39,29,3, 29,34,-35,36,-35,-4],3.0)
        inner.line([-28,3,-15,-21,14,-15,13,-3, 12,4,1,9,-6,7, -13,4,-13,-5,-1,-4],
                   [-34,-7,-11,-25,17,-14,15,1, 14,12,-3,14,-9,10, -17,5,-9,-4,1,-3],3.0)
        inner.petal([-34,-4,-21,27,11,-9,27,25, 16,43,-38,40,-34,-4],
                    [-35,-6,-21,34,22,0,35,23, 15,42,-36,41,-35,-6],3)
        c.restoreGState()
        inner.petal([34,-37,30,4,4,7,-5,32, 8,52,55,18,49,-10, 47,-23,43,-29,34,-37],
                    [36,-42,43,-5,6,8,-7,31, 13,55,64,23,51,-12, 48,-24,46,-35,36,-42],3.1)
        inner.line([34,-37,39,-25,48,-22,49,-10],
                   [36,-42,32,-17,42,-14,51,-12],2.15)
        c.restoreGState()
        let lower = Pen(c:c,p:outer.p,wash:red,plate:9)
        lower.petal([-54,-30,-31,25,-3,10,22,39, -11,65,-74,40,-54,-30],
                    [-66,-34,-52,18,-4,12,32,50, -21,83,-90,33,-66,-34],3.35)
        lower.line([-54,-30,-48,-8,-32,6,-20,9],
                   [-66,-34,-65,-2,-53,9,-30,19],1.36)
        lower.petal([55,-19,38,27,4,12,-24,53, 14,70,77,28,55,-19],
                    [70,-31,54,42,12,11,-30,60, 4,74,90,41,70,-31],3.34)
        lower.line([55,-19,51,12,37,18,18,28],[70,-31,61,27,40,31,9,42],1.5)
    }

    private static func guards(_ c:CGContext,_ t:CGFloat,_ red:Wash) {
        // The tips reach out and then turn down around the still cupped inner petals.
        let rim = ease(t,0.12,0.43)
        let right = Fold(c,t,0.14,0.755,wash:red,plate:13)
        right.petal(
            [0,-17,-20,-29,-31,-98,-18,-125, -15,-132,-4,-138,1,-136,
             8,-134,11,-110,22,-90, 30,-53,19,-22,0,-17],
            [0,-5,-41,-24,-18,-81,8,-100, 39,-121,72,-118,72,-161,
             99,-138,123,-150,118,-116, 123,-51,69,-14,0,-5],
            [0,-5,-44,-19,-19,-69,17,-82, 75,-92,89,-133,112,-148,
             139,-152,160,-131,148,-92, 161,-48,79,-8,0,-5])
        right.crease(
            [1,-136,-3,-130,19,-118,22,-90],
            [72,-161,76,-122,113,-135,118,-116],
            [112,-148,122,-106,145,-103,148,-92],2.65*rim)
        right.crease(
            [14,-105,24,-79,25,-55,10,-34],
            [101,-124,113,-101,78,-72,53,-60],
            [115,-109,116,-85,104,-65,70,-48])
        let left = Fold(c,t,0.126,0.71,wash:red,plate:14)
        left.petal(
            [-2,-15,-24,-22,-38,-55,-29,-91, -25,-112,-17,-121,-11,-126,
             -6,-111,20,-119,26,-76, 29,-38,16,-20,-2,-15],
            [-2,-4,-50,-22,-103,-61,-106,-120, -108,-136,-85,-150,-72,-166,
             -70,-113,5,-117,35,-78, 46,-50,33,-20,-2,-4],
            [-2,-4,-68,-12,-149,-28,-150,-96, -163,-132,-130,-159,-105,-151,
             -96,-94,-30,-98,23,-73, 51,-48,39,-18,-2,-4])
        left.crease(
            [-29,-91,-27,-113,-15,-119,-11,-126],
            [-106,-120,-87,-132,-70,-140,-72,-166],
            [-150,-96,-151,-131,-114,-115,-105,-151],2.6*rim)
        left.crease(
            [-35,-91,-30,-60,-21,-48,-12,-42],
            [-81,-132,-72,-106,-61,-93,-43,-87],
            [-105,-122,-79,-87,-46,-86,-29,-78])
        left.crease(
            [-36,-83,-42,-63,-30,-44,-25,-39],
            [-101,-113,-95,-81,-62,-68,-48,-56],
            [-142,-99,-128,-74,-97,-59,-73,-51])

        // Low petals. Their rolled rims are attached to the very same endpoints.
        let second = Fold(c,t,0.105,0.629,wash:red,plate:15)
        second.petal(
            [0,-16,-25,-22,-41,-41,-37,-75, -34,-104,-26,-123,-13,-132,
             -7,-120,23,-130,28,-77, 33,-40,18,-21,0,-16],
            [0,-4,-39,-7,-89,-43,-90,-85, -93,-101,-87,-112,-80,-118,
             -48,-83,25,-105,62,-74, 73,-33,35,-9,0,-4],
            [0,-4,-34,-6,-110,-20,-128,-56, -132,-69,-126,-85,-117,-93,
             -79,-54,20,-121,79,-50, 44,-14,32,-10,0,-4],2.92+0.53*rim)
        second.crease(
            [-13,-132,-14,-115,22,-114,28,-77],
            [-80,-118,-66,-67,21,-101,62,-74],
            [-117,-93,-101,-25,10,-106,79,-50],2.65*rim)
        second.crease(
            [-24,-108,-29,-85,-22,-66,-17,-48],
            [-85,-97,-80,-74,-67,-61,-47,-49],
            [-108,-63,-94,-46,-68,-44,-52,-32])
        let first = Fold(c,t,0.08,0.58,wash:red,plate:16)
        first.petal(
            [1,-16, -22,-23,-30,-41,-32,-54, -42,-98,26,-89,7,-132,
             20,-130,39,-74,38,-61, 34,-35,16,-21,1,-16],
            [1,-3, -39,-11,-52,-42,-63,-75, -24,-69,22,-98,58,-105,
             84,-110,93,-88,92,-71, 89,-32,40,-7,1,-3],
            [0,0, -36,-1,-63,-26,-77,-38, -17,-30,21,-81,76,-74,
             90,-68,106,-47,136,-64, 124,-22,51,0,0,0],3.1+0.5*rim)
        first.crease(
            [-32,-54,-30,-90,28,-91,7,-132, 21,-112,34,-83,38,-64],
            [-63,-75,-21,-54,29,-98,58,-99, 77,-100,89,-84,92,-71],
            [-77,-38,-31,-18,25,-60,68,-57, 88,-54,113,-28,136,-64],1.2+1.5*rim)
        first.crease(
            [25,-96,33,-71,22,-46,11,-35],
            [83,-84,71,-62,45,-54,22,-29],
            [83,-32,56,-32,42,-30,20,-19])
        first.crease(
            [7,-92,-6,-80,-16,-57,-14,-43],
            [65,-89,28,-86,2,-65,-11,-44],
            [47,-35,24,-43,0,-30,-9,-24],1.03)
    }

    // Three of the five sepals are visible from this angle. They peel away
    // from different points on the rim, then curl back as the petals spread.
    private static func calyx(_ c: CGContext, _ t: CGFloat, _ green: Wash) {
        let left = Fold(c,t,0.012,0.56,wash:green,plate:17)
        left.petal(
            [-1,-13, -29.5,-21.5,-38.25,-45.75,-39.875,-69.125,
             -41.5,-92.5,-36,-115,-36,-120, -27.5,-107,-28.25,-88.5,-26.375,-69.125,
             -24.5,-49.75,-20,-29.5,-1,-13],
            [-4,-7, -24,-12,-30,-24,-37,-34,
             -42,-41,-47,-55,-56,-62, -42,-56,-35,-49,-29,-39,
             -21,-26,-10,-24,-4,-7],
            [-5.65,-0.89, -13.37,1.76,-31.29,-2.58,-39.55,-6.52,
             -49.13,-11.31,-55.48,-10.84,-61.82,-10.09, -56.1,-13.04,-49.05,-15.97,-39.75,-13.94,
             -27.8,-11.32,-14.11,-12.25,-5.65,-0.89],2.4)
        left.crease(
            [-1,-13,-42,-44,-31,-91,-36,-119],
            [-4,-7,-28,-24,-34,-44,-54,-60],
            [-12.61,-2.9,-25,-7.17,-43.49,-7.98,-55.1,-11.9],1.25)

        let right = Fold(c,t,0,0.52,wash:green,plate:18)
        right.petal(
            [0,-14,27.5,-20,35.25,-34.75,39.25,-50.25, 43.25,-65.75,43.5,-82,56,-91,
             39.5,-85,34.5,-74,29.125,-60.375, 23.75,-46.75,18,-30.5,0,-14],
            [4,-7,25,-9,33,-20,38,-30, 43,-41,47,-49,56,-52,
             43,-52,36,-43,29,-35, 22,-27,8,-21,4,-7],
            [2.38,-2.44,13.58,5.11,26.63,1.98,35.36,-1.21, 43.08,-4.13,49.8,-7.07,55.7,-1.51,
             52.81,-7.58,46.85,-9.57,39.16,-8.57, 26.8,-7.08,17.91,-13.5,2.38,-2.44],2.35)
        right.crease(
            [1,-14,41,-39,30,-71,55,-90],
            [4,-7,31,-19,40,-39,55,-52],
            [11,-2.06,19.78,-6.34,31.06,-2.91,42.12,-6.61],1.25)

        let front = Fold(c,t,0.02,0.48,wash:green,plate:19)
        front.petal(
            [-2,-11,-6.5,-15,-10.75,-21.5,-9.875,-31.75, -9,-42,-3,-56,13,-75,
             8,-60,8.75,-48.75,8.5,-38.875, 8.25,-29,7,-20.5,-2,-11],
            [3,-5,-6,0,-22,-5,-25,-14, -28,-22,-26,-31,-32,-42,
             -23,-33,-18,-27,-12,-25, -3,-22,6,-18,3,-5],
            [8.37,-1.82,5.92,4.46,0.87,7.14,-6.16,8.98, -14.88,11.34,-16,18.46,-30.67,18.28,
             -19.3,16.22,-18.15,8.28,-15.05,2.83, -9.9,-5.61,-0.24,-4.94,8.37,-1.82],2.3)
        front.crease(
            [-2,-11,2,-37,-6,-38,13,-75],
            [3,-5,-17,-13,-20,-18,-32,-42],
            [2.36,-1.34,-10.68,0.69,-12.58,13.84,-21.97,16.47],1.25)
    }
}
