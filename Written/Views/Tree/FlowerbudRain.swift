import SwiftUI

/// The two canvases share a clock. The rose occludes the finer, distant rain.
struct FlowerbudRain: View {
    enum Plane {
        case distant
        case near(rose: CGRect?)
    }

    let began: Date
    let plane: Plane

    private struct Drop {
        let lane: Double
        let phase: Double
        let depth: Double
        let period: Double
        let slant: Double
    }

    private static func drops(_ count: Int, depth: ClosedRange<Double>, seed: UInt64) -> [Drop] {
        var random = SeededGenerator(seed: seed)
        return (0..<count).map { index in
            Drop(lane: (Double(index) + random.next(in: 0...1)) / Double(count),
                 phase: random.next(in: 0...1), depth: random.next(in: depth),
                 period: random.next(in: 0.9...1.65), slant: random.next(in: 0.06...0.115))
        }
    }

    private static let distant = drops(60, depth: 0.08...0.66, seed: 0xB0D)
    private static let near = drops(16, depth: 0.71...1, seed: 0xBEAD)

    var body: some View {
        TimelineView(.animation(minimumInterval: 1.0 / 60)) { tick in
            let elapsed = max(0, tick.date.timeIntervalSince(began))
            let frequency = 2 * Double.pi / 30
            // Integrate the speed so the drops keep moving forward as the shower eases.
            let rate = 1.62 - 0.88 * cos(elapsed * frequency)
            let travel = 1.62 * elapsed - 0.88 * sin(elapsed * frequency) / frequency
            Canvas { context, size in
                switch plane {
                case .distant:
                    Self.draw(Self.distant, in: context, size: size, travel: travel, rate: rate)
                case .near(let rose):
                    Self.draw(Self.near, in: context, size: size, travel: travel, rate: rate)
                    if let rose { Self.drawImpacts(in: context, rose: rose, travel: travel, rate: rate) }
                }
            }
        }
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }

    private static func draw(_ drops: [Drop], in context: GraphicsContext, size: CGSize,
                             travel: Double, rate: Double) {
        let side = min(size.width, size.height)
        for drop in drops {
            let depth = drop.depth
            let fall = (travel * (0.72 + 0.95 * depth) / drop.period + drop.phase)
                .truncatingRemainder(dividingBy: 1)
            let span = size.height * drop.slant
            let tip = CGPoint(x: drop.lane * (size.width + span) - fall * span, y: fall * size.height)
            let length = side * (0.017 + 0.041 * depth) * (0.70 + rate * 0.30)
            let fade = min(1, fall / 0.07, (1 - fall) / 0.14)
            let opacity = (0.23 + 0.34 * depth) * fade
            stroke(from: CGPoint(x: tip.x + length * drop.slant, y: tip.y - length), to: tip,
                   width: max(0.65, side * (0.0016 + 0.0029 * depth)),
                   opacity: opacity, in: context)
        }
    }

    private static func stroke(from start: CGPoint, to end: CGPoint, width: CGFloat,
                               opacity: Double, in context: GraphicsContext) {
        var line = Path()
        line.move(to: start)
        line.addLine(to: end)
        context.stroke(line, with: .color(GardenPalette.softInk.opacity(opacity)),
                       style: StrokeStyle(lineWidth: width, lineCap: .round))
    }

    private struct Contact {
        let point: CGPoint
        let slope: Double
    }

    private struct Stream {
        let contacts: [Contact]
        let slant: Double
        let period: Double
        let phase: Double
        let strength: Double
    }

    /// Trace the first graphite mark on each slanted ray once, in rose art coordinates.
    /// The off-white backing rectangles in the rose drawing are transparent to the rain.
    private static let streams: [Stream] = {
        let bounds = CGRect(x: 485, y: -105, width: 285, height: 240)
        let scale = 2
        let width = Int(bounds.width) * scale, height = Int(bounds.height) * scale
        guard let mask = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8,
                                   bytesPerRow: width, space: CGColorSpaceCreateDeviceGray(),
                                   bitmapInfo: CGImageAlphaInfo.none.rawValue),
              let ink = mask.data?.assumingMemoryBound(to: UInt8.self) else { return [] }
        mask.setFillColor(gray: 1, alpha: 1)
        mask.fill(CGRect(x: 0, y: 0, width: width, height: height))
        mask.translateBy(x: 0, y: CGFloat(height))
        mask.scaleBy(x: CGFloat(scale), y: CGFloat(-scale))
        mask.translateBy(x: -bounds.minX, y: -bounds.minY)
        Rose.draw(on: mask, bud: 1, bloom: 0)
        func firstHit(intercept: Double, slant: Double) -> CGPoint? {
            for row in 0..<height {
                let y = bounds.minY + (Double(row) + 0.5) / Double(scale)
                let x = intercept - y * slant
                let column = Int((x - bounds.minX) * Double(scale))
                if (0..<width).contains(column), ink[row * mask.bytesPerRow + column] < 150 {
                    return CGPoint(x: x, y: y)
                }
            }
            return nil
        }
        // Two overlapping showers on each of the left blade, crown and right blade.
        let lanes: [ClosedRange<Double>] = [526...549, 553...582, 605...622, 625...654, 705...721, 726...748]
        var random = SeededGenerator(seed: 0x51A5)
        return lanes.compactMap { lane in
            let slant = random.next(in: 0.07...0.12)
            let contacts: [Contact] = (0..<8).compactMap { _ in
                let intercept = random.next(in: lane)
                guard let point = firstHit(intercept: intercept, slant: slant) else { return nil }
                let left = firstHit(intercept: intercept - 2, slant: slant) ?? point
                let right = firstHit(intercept: intercept + 2, slant: slant) ?? point
                let slope = (right.y - left.y) / max(1, right.x - left.x)
                return Contact(point: point, slope: min(1, max(-1, slope)))
            }
            guard !contacts.isEmpty else { return nil }
            return Stream(contacts: contacts, slant: slant, period: random.next(in: 1.55...2.5),
                          phase: random.next(in: 0...1), strength: random.next(in: 0.83...1.13))
        }
    }()

    private static func drawImpacts(in context: GraphicsContext, rose: CGRect, travel: Double, rate: Double) {
        let unit = rose.width / 360
        guard unit > 0 else { return }
        for stream in streams {
            let turns = travel / stream.period + stream.phase
            let hit = stream.contacts[Int(turns) % stream.contacts.count]
            let contact = CGPoint(x: rose.midX + (hit.point.x - Rose.junction.x) * unit,
                                  y: rose.minY + (hit.point.y + 255) * unit)
            let age = turns.truncatingRemainder(dividingBy: 1) * stream.period
            let speed = 385 * unit
            // The incoming streak shortens against the surface until its tail arrives.
            let arrival = 0.67
            let untilImpact = arrival - age
            let length = (12 + rate * 4) * unit
            let head = max(0, untilImpact * speed)
            let tail = max(0, untilImpact * speed + length)
            if tail > 0 {
                let fade = min(1, age / 0.10)
                stroke(from: CGPoint(x: contact.x + tail * stream.slant, y: contact.y - tail),
                       to: CGPoint(x: contact.x + head * stream.slant, y: contact.y - head),
                       width: max(1.0, 1.9 * unit), opacity: 0.76 * fade, in: context)
            }
            // Ballistic rebounds use seconds, so gravity stays steady through a gust.
            let seconds = -untilImpact / rate
            if seconds >= 0 && seconds < 0.75 {
                splash(at: contact, slope: hit.slope, seconds: seconds, scale: unit * stream.strength,
                       intensity: rate, in: context)
            }
        }
    }

    private static let spray = [(-70.0, 145.0, 1.8), (54.0, 114.0, 1.45), (82.0, 72.0, 1.05)]

    private static func splash(at contact: CGPoint, slope: Double, seconds: Double, scale: CGFloat,
                               intensity: Double, in context: GraphicsContext) {
        for (spread, upward, radius) in spray {
            let sideways = spread + slope * 42
            let lift = upward * (0.86 + 0.13 * intensity)
            // Fade as a returning bead meets the local slope again.
            let rest = 2 * (lift + slope * sideways) / 630
            guard seconds < rest else { continue }
            let x = contact.x + scale * sideways * seconds
            let y = contact.y + scale * (315 * seconds * seconds - lift * seconds)
            let amount = min(1, seconds / 0.027, (rest - seconds) / 0.105)
            let r = max(0.65, radius * scale)
            let bead = Path(ellipseIn: CGRect(x: x - r, y: y - r * 1.12, width: r * 2, height: r * 2.24))
            context.fill(bead, with: .color(GardenPalette.ink.opacity(0.7 * amount)))
        }
    }
}
