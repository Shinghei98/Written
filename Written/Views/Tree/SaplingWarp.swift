import CoreGraphics
import Foundation

/// **Carries the canopy onto the sapling's artwork** (owner, 2026-11-27).
///
/// The sapling is the designer's drawing (`SaplingArt`) and is never redrawn,
/// so the climb from stage 4 has to *arrive* at it: every point of the stem,
/// the petioles and the branch stalks, and every leaf's base and tip, travels
/// continuously from where the canopy has it to where the drawing has it, and
/// the drawing fades in only once the two coincide. A cross-fade between two
/// different plants is what read as a jump.
///
/// **How:** a thin-plate spline fitted through pairs of points — a point on the
/// canopy and the same part of the drawing — which passes exactly through
/// every pair and bends smoothly everywhere between. Each leaf is paired at
/// its base and its tip, each branch where it leaves the stem, and the stem
/// along its length, paired so that each branch leaves it where the drawing's
/// does. The art points were read off the drawing in its own 1254 × 1142 units
/// against a grid; they are the drawing's, not a guess at it.
///
/// Leaves the drawing has and the canopy does not (a leaf near the soil, two
/// small leaves on the right of the stem, the bud at the very top) arrive with
/// the drawing's fade; the one canopy leaf with no counterpart fades out
/// (`SeedlingArt.fadesOnClimb`).
final class SaplingWarp {
    static let shared = SaplingWarp()

    /// One fitted spline, in canvas-height units (x scaled by the aspect
    /// ratio, so distances are not sheared by the canvas being wider than tall).
    private struct Spline {
        let sources: [CGPoint]
        let weightsX: [Double], weightsY: [Double]
        let affineX: [Double], affineY: [Double]

        func map(_ point: CGPoint) -> CGPoint {
            let p = CGPoint(x: point.x * SeedlingArt.aspectRatio, y: point.y)
            var x = affineX[0] + affineX[1] * Double(p.x) + affineX[2] * Double(p.y)
            var y = affineY[0] + affineY[1] * Double(p.x) + affineY[2] * Double(p.y)
            for (i, q) in sources.enumerated() {
                let u = SaplingWarp.kernel(hypot(Double(p.x - q.x), Double(p.y - q.y)))
                x += weightsX[i] * u
                y += weightsY[i] * u
            }
            return CGPoint(x: CGFloat(x) / SeedlingArt.aspectRatio, y: CGFloat(y))
        }
    }

    /// Canopy → artwork, and the same pairs the other way round.
    private let forward: Spline
    private let backward: Spline

    /// A canvas point (fractions of width and height) to where the warp
    /// carries it at the end of the climb.
    ///
    /// **Memoised.** Above stage 4 the plant's own geometry is frozen, so every
    /// point fed in is the same point on every frame of the climb; evaluating
    /// the spline afresh for each was most of a frame's budget and the frames
    /// it cost were the jumps (measured: ~6.6 ms a frame for the stem alone).
    func map(_ point: CGPoint) -> CGPoint {
        // **Never trap on a bad point.** Converting an infinite or NaN
        // coordinate to `Int` for the memo key is a runtime trap, and a
        // zero-sized layout produced exactly that — the app closed whenever a
        // sheet (the Netflix sign-in) opened over a stage-5 garden.
        guard point.x.isFinite, point.y.isFinite, abs(point.x) < 1_000, abs(point.y) < 1_000 else { return point }
        let key = Key(x: Int((point.x * 1_000_000).rounded()), y: Int((point.y * 1_000_000).rounded()))
        lock.lock()
        if let hit = memo[key] { lock.unlock(); return hit }
        lock.unlock()
        let mapped = forward.map(point)
        lock.lock()
        if memo.count > 50_000 { memo.removeAll(keepingCapacity: true) }
        memo[key] = mapped
        lock.unlock()
        return mapped
    }

    private struct Key: Hashable { let x: Int, y: Int }
    private let lock = NSLock()
    private var memo: [Key: CGPoint] = [:]

    /// A point of the artwork back to where the canopy has that part — the
    /// inverse map, fitted through the same pairs swapped, so the drawing can
    /// start the climb in the canopy's shape and relax into its own while the
    /// plant travels the other way (`WarpedSaplingArt`).
    func mapBack(_ point: CGPoint) -> CGPoint { backward.map(point) }

    fileprivate static func kernel(_ r: Double) -> Double {
        r < 1e-9 ? 0 : r * r * log(r * r)
    }

    // MARK: - The pairs

    /// The drawing's stem centre line, foot to fork, in art units — traced
    /// row by row off the drawing (the midpoint of its two inked edges every 15
    /// units), not read by eye: by eye it lost most of the S.
    private static let artStem: [CGPoint] = [
        CGPoint(x: 612, y: 930), CGPoint(x: 615, y: 905), CGPoint(x: 608, y: 890), CGPoint(x: 602, y: 875),
        CGPoint(x: 594, y: 860), CGPoint(x: 593, y: 845), CGPoint(x: 589, y: 830), CGPoint(x: 585, y: 815),
        CGPoint(x: 580, y: 800), CGPoint(x: 585, y: 785), CGPoint(x: 587, y: 770), CGPoint(x: 590, y: 755),
        CGPoint(x: 597, y: 740), CGPoint(x: 602, y: 725), CGPoint(x: 602, y: 710), CGPoint(x: 607, y: 695),
        CGPoint(x: 613, y: 680), CGPoint(x: 620, y: 665), CGPoint(x: 620, y: 650), CGPoint(x: 623, y: 635),
        CGPoint(x: 625, y: 620), CGPoint(x: 627, y: 605), CGPoint(x: 627, y: 590), CGPoint(x: 627, y: 575),
        CGPoint(x: 625, y: 560), CGPoint(x: 623, y: 545), CGPoint(x: 620, y: 530), CGPoint(x: 616, y: 515),
        CGPoint(x: 612, y: 500), CGPoint(x: 609, y: 485), CGPoint(x: 607, y: 470), CGPoint(x: 606, y: 455),
        CGPoint(x: 606, y: 440), CGPoint(x: 606, y: 425), CGPoint(x: 608, y: 410), CGPoint(x: 611, y: 395),
        CGPoint(x: 613, y: 380), CGPoint(x: 615, y: 365), CGPoint(x: 617, y: 350), CGPoint(x: 619, y: 335),
        CGPoint(x: 621, y: 320), CGPoint(x: 622, y: 310),
    ]

    /// Where each branch leaves the drawing's stem, by height (art units).
    /// Keyed by the canopy shoot it is paired with.
    private static let artBranchHeight: [Int: CGFloat] = [
        1: 775,   // L1 → the lower-left branch
        0: 710,   // R1 → the big right branch
        3: 656,   // R2 → the small leaf low on the right of the stem
        2: 490,   // L2 → the upper-left cluster
    ]

    /// Each paired leaf: canopy shoot and leaflet index → the drawing's leaf
    /// base and tip (art units).
    private static let artLeaves: [(shoot: Int, leaflet: Int, base: CGPoint, tip: CGPoint)] = [
        (1, 0, CGPoint(x: 415, y: 725), CGPoint(x: 275, y: 822)),   // L1 terminal
        (1, 1, CGPoint(x: 480, y: 665), CGPoint(x: 372, y: 620)),   // L1 side
        (2, 0, CGPoint(x: 415, y: 362), CGPoint(x: 248, y: 415)),   // L2 terminal
        (2, 1, CGPoint(x: 525, y: 432), CGPoint(x: 448, y: 477)),   // L2 lower side
        (2, 3, CGPoint(x: 520, y: 365), CGPoint(x: 445, y: 305)),   // L2 upper side
        (0, 1, CGPoint(x: 840, y: 638), CGPoint(x: 995, y: 696)),   // R1 terminal
        (0, 0, CGPoint(x: 795, y: 560), CGPoint(x: 730, y: 483)),   // R1 upper sub-branch
        (0, 2, CGPoint(x: 720, y: 710), CGPoint(x: 800, y: 765)),   // R1 lower
        (3, 0, CGPoint(x: 640, y: 650), CGPoint(x: 695, y: 612)),   // R2 → low right leaf
    ]

    /// Point on the art stem at a fraction of its length, foot (0) to fork (1).
    private static func artStemPoint(at fraction: CGFloat) -> CGPoint {
        let lengths = zip(artStem, artStem.dropFirst()).map { hypot($1.x - $0.x, $1.y - $0.y) }
        let total = lengths.reduce(0, +)
        var remaining = min(max(fraction, 0), 1) * total
        for (i, l) in lengths.enumerated() {
            if remaining <= l || i == lengths.count - 1 {
                let t = l > 0 ? remaining / l : 0
                let a = artStem[i], b = artStem[i + 1]
                return CGPoint(x: a.x + (b.x - a.x) * t, y: a.y + (b.y - a.y) * t)
            }
            remaining -= l
        }
        return artStem.last!
    }

    /// The fraction of the art stem's length at which it reaches a height.
    private static func artStemFraction(atHeight y: CGFloat) -> CGFloat {
        var best: CGFloat = 0, bestGap = CGFloat.infinity
        for step in 0...400 {
            let f = CGFloat(step) / 400
            let gap = abs(artStemPoint(at: f).y - y)
            if gap < bestGap { bestGap = gap; best = f }
        }
        return best
    }

    private init() {
        let canopy: CGFloat = 4
        let art = { (p: CGPoint) in SaplingArt.canvasFraction(p) }
        var pairs: [(CGPoint, CGPoint)] = []

        // The stem, with each branch's attachment paired to where the drawing's
        // branch leaves its stem; between them the stem is matched by length.
        let shoots = SeedlingArt.shoots(by: canopy)
        var knots: [(t: CGFloat, f: CGFloat)] = [(0, 0), (1, 1)]
        for shoot in shoots {
            guard let height = Self.artBranchHeight[shoot.id] else { continue }
            knots.append((SeedlingArt.attachment(of: shoot, extended: canopy), Self.artStemFraction(atHeight: height)))
        }
        knots.sort { $0.t < $1.t }
        func fraction(for t: CGFloat) -> CGFloat {
            for (a, b) in zip(knots, knots.dropFirst()) where t >= a.t && t <= b.t {
                return b.t > a.t ? a.f + (b.f - a.f) * (t - a.t) / (b.t - a.t) : a.f
            }
            return t
        }
        // Dense enough that the stem between branch joints follows the
        // drawing's line rather than being bent by the leaves nearby.
        var stemTs = (0...20).map { CGFloat($0) / 20 }
        stemTs.append(contentsOf: knots.map(\.t))
        for t in Set(stemTs).sorted() {
            pairs.append((SeedlingArt.stemPoint(at: t, extended: canopy), art(Self.artStemPoint(at: fraction(for: t)))))
        }

        // The cotyledons, at the base and tip of each blade.
        pairs.append((SeedlingArt.stalkPoint(mirrored: false, extended: canopy), art(CGPoint(x: 572, y: 252))))
        pairs.append((SeedlingArt.cotyledonTip(mirrored: false, extended: canopy), art(CGPoint(x: 300, y: 117))))
        pairs.append((SeedlingArt.stalkPoint(mirrored: true, extended: canopy), art(CGPoint(x: 675, y: 267))))
        pairs.append((SeedlingArt.cotyledonTip(mirrored: true, extended: canopy), art(CGPoint(x: 960, y: 150))))

        // The top sprout becomes the drawing's leader and its pair.
        let fork = SeedlingArt.junction(extended: canopy)
        let tip = SeedlingArt.sproutFullTip(extended: canopy)
        pairs.append((CGPoint(x: (fork.x + tip.x) / 2, y: (fork.y + tip.y) / 2), art(CGPoint(x: 630, y: 215))))
        pairs.append((tip, art(CGPoint(x: 640, y: 122))))
        let box = SeedlingArt.leafSize(mirrored: false)
        let leaf = CGSize(width: box.width * SeedlingArt.sproutLeafScale, height: box.height * SeedlingArt.sproutLeafScale)
        pairs.append((SeedlingArt.bladeTip(base: tip, box: leaf, tilt: -14, mirrored: false), art(CGPoint(x: 558, y: 93))))
        pairs.append((SeedlingArt.bladeTip(base: tip, box: leaf, tilt: 14, mirrored: true), art(CGPoint(x: 710, y: 82))))

        // Every paired branch leaf, at its base and its tip.
        for entry in Self.artLeaves {
            guard let shoot = shoots.first(where: { $0.id == entry.shoot }),
                  entry.leaflet < shoot.leaflets.count else { continue }
            let leaflet = shoot.leaflets[entry.leaflet]
            pairs.append((SeedlingArt.leafletBase(leaflet, of: shoot, extended: canopy), art(entry.base)))
            pairs.append((SeedlingArt.leafletTip(leaflet, of: shoot, extended: canopy), art(entry.tip)))
        }

        forward = Self.fit(pairs.map(\.0), pairs.map(\.1))
        backward = Self.fit(pairs.map(\.1), pairs.map(\.0))
    }

    /// A thin-plate spline through `from` → `to`, in height units.
    private static func fit(_ from: [CGPoint], _ to: [CGPoint]) -> Spline {
        let a = SeedlingArt.aspectRatio
        let src = from.map { CGPoint(x: $0.x * a, y: $0.y) }
        let dst = to.map { CGPoint(x: $0.x * a, y: $0.y) }
        let n = src.count
        let size = n + 3
        var matrix = [[Double]](repeating: [Double](repeating: 0, count: size), count: size)
        for i in 0..<n {
            for j in 0..<n where i != j {
                matrix[i][j] = kernel(hypot(Double(src[i].x - src[j].x), Double(src[i].y - src[j].y)))
            }
            matrix[i][n] = 1; matrix[i][n + 1] = Double(src[i].x); matrix[i][n + 2] = Double(src[i].y)
            matrix[n][i] = 1; matrix[n + 1][i] = Double(src[i].x); matrix[n + 2][i] = Double(src[i].y)
        }
        let sx = solve(matrix, dst.map { Double($0.x) } + [0, 0, 0])
        let sy = solve(matrix, dst.map { Double($0.y) } + [0, 0, 0])
        return Spline(sources: src,
                      weightsX: Array(sx[0..<n]), weightsY: Array(sy[0..<n]),
                      affineX: Array(sx[n...]), affineY: Array(sy[n...]))
    }

    /// Gaussian elimination with partial pivoting.
    private static func solve(_ m: [[Double]], _ v: [Double]) -> [Double] {
        var a = m, b = v
        let n = b.count
        for col in 0..<n {
            var pivot = col
            for row in col + 1..<n where abs(a[row][col]) > abs(a[pivot][col]) { pivot = row }
            a.swapAt(col, pivot); b.swapAt(col, pivot)
            let d = a[col][col]
            guard abs(d) > 1e-12 else { continue }
            for row in col + 1..<n {
                let f = a[row][col] / d
                guard f != 0 else { continue }
                for k in col..<n { a[row][k] -= f * a[col][k] }
                b[row] -= f * b[col]
            }
        }
        var x = [Double](repeating: 0, count: n)
        for row in stride(from: n - 1, through: 0, by: -1) {
            var s = b[row]
            for k in row + 1..<n { s -= a[row][k] * x[k] }
            x[row] = abs(a[row][row]) > 1e-12 ? s / a[row][row] : 0
        }
        return x
    }
}
