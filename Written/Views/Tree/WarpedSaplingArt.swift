import SwiftUI

/// **The sapling's own drawing, warped from the canopy's shape back to its
/// own** on the climb from stage 4 (owner, 2026-11-27).
///
/// The plant travels forward onto the artwork (`SaplingWarp.map`); this draws
/// the artwork's paths travelling the other way (`mapBack`), from the canopy's
/// layout at the start of the climb to exactly the drawing at its end. At every
/// frame the two therefore share one shape, and the cross-fade between them —
/// spread across the whole climb rather than left to the last moment — blends
/// style, not position. Cross-fading two different shapes is what read as a
/// jump, however well the plant was fitted.
///
/// **At the end of the climb this is the drawing exactly** — the same paths,
/// fills and clips as the PDF (`tools/sapling_art_paths.py` makes the file
/// from the same SVG), offset by zero — and `PlantIllustration` then shows the
/// PDF itself. At stage 4 it draws nothing.
struct WarpedSaplingArt: View, Animatable {
    /// 0 at the canopy, 1 at the sapling: `SeedlingArt.saplingMorph`.
    var morph: CGFloat
    /// How far the canvas reaches above the plant's frame. The drawing runs
    /// above it (the PDF image is not clipped; a `Canvas` is), so the caller
    /// makes the canvas this much taller and it draws this much lower.
    var overhang: CGFloat = 0

    var animatableData: CGFloat {
        get { morph }
        set { morph = newValue }
    }

    var body: some View {
        // Painted off the main thread: through two clips, this is the frame's
        // heaviest work, and on the main thread it cost frames at the climb's
        // busiest moment — each a jump.
        Canvas(rendersAsynchronously: true) { context, size in
            guard morph > 0.001, let art = SaplingArtPaths.shared else { return }
            let back = 1 - morph
            // Never computed here: a first frame that has to stop for sixty
            // thousand spline evaluations is the jump this view exists to
            // remove. `prepare()` runs well ahead; if it somehow has not
            // finished, the drawing is drawn unwarped rather than late.
            // Points and offsets come already in view units for this size, so
            // a frame is one multiply-add per point (measured: path building
            // was ~4 ms a frame before).
            func path(_ index: Int) -> Path { art.path(index, size: size, overhang: overhang, back: back) }

            // The plant fades out as this fades in, in step (`SeedlingView`).
            context.opacity = Double(morph)
            if let ink = art.inkClip {
                let clip = path(ink)
                context.drawLayer { layer in
                    layer.clip(to: clip, style: FillStyle(eoFill: true))
                    for i in art.inkFills { layer.fill(path(i), with: .color(art.layers[i].color)) }
                }
            }
            if let leaf = art.leafClip {
                let clip = path(leaf)
                context.drawLayer { layer in
                    layer.clip(to: clip, style: FillStyle(eoFill: true))
                    for i in art.veinFills { layer.fill(path(i), with: .color(art.layers[i].color)) }
                }
            }
        }
        .allowsHitTesting(false)
    }
}

/// The sapling artwork's paths (`SaplingArtPaths.bin`, made from the SVG by
/// `tools/sapling_art_paths.py`) and, for each point, the offset that carries
/// it back to the canopy's shape.
final class SaplingArtPaths {
    struct Layer {
        let role: UInt8
        let color: Color
        let ops: [UInt8]
        let points: [CGPoint]
    }

    static let shared: SaplingArtPaths? = SaplingArtPaths()

    let layers: [Layer]
    let inkClip: Int?, leafClip: Int?
    let inkFills: [Int], veinFills: [Int]

    private let lock = NSLock()
    private var computed: [[CGPoint]]?

    /// Each point's offset (art units) to where `SaplingWarp.mapBack` puts it.
    /// Computed once — about sixty thousand points through the spline — and
    /// worth starting early: `prepare()`.
    var offsets: [[CGPoint]] {
        lock.lock(); defer { lock.unlock() }
        if let computed { return computed }
        let made = Self.makeOffsets(layers)
        computed = made
        return made
    }

    /// The offsets if they are ready, without waiting for them.
    var readyOffsets: [[CGPoint]]? {
        lock.lock(); defer { lock.unlock() }
        return computed
    }

    /// Loads the paths and computes the offsets off the main thread, ahead of
    /// the climb — and, given the plant's size, the view-unit copies too, so
    /// the climb's first frame is as light as the rest.
    static func prepare(size: CGSize? = nil, overhang: CGFloat = 0) {
        DispatchQueue.global(qos: .utility).async {
            guard let art = shared else { return }
            _ = art.offsets
            if let size, size.width > 0 {
                _ = art.viewPoints(size: size, overhang: overhang)
                // And the paths that never move, so the climb's first frame
                // builds none of them.
                for i in art.layers.indices where art.isPinned(i) {
                    _ = art.path(i, size: size, overhang: overhang, back: 0)
                }
            }
        }
    }

    /// Whether a layer has no offset anywhere — the mound's stones and the
    /// ground — so its path can be built once and reused every frame.
    func isPinned(_ index: Int) -> Bool {
        guard let offsets = readyOffsets else { return false }
        return pinnedLayers(offsets)[index]
    }

    private var pinnedFlags: [Bool]?
    private let flagLock = NSLock()
    private func pinnedLayers(_ offsets: [[CGPoint]]) -> [Bool] {
        flagLock.lock(); defer { flagLock.unlock() }
        if let pinnedFlags { return pinnedFlags }
        let flags = offsets.map { $0.allSatisfy { $0 == .zero } }
        pinnedFlags = flags
        return flags
    }

    /// One layer's path for this size at this much of the way back. The
    /// mound and ground never move, so theirs is built once per size.
    func path(_ index: Int, size: CGSize, overhang: CGFloat, back: CGFloat) -> Path {
        if isPinned(index) {
            return pinnedPath(index, size: size, overhang: overhang) {
                buildPath(index, size: size, overhang: overhang, back: 0)
            }
        }
        return buildPath(index, size: size, overhang: overhang, back: back)
    }

    private func buildPath(_ index: Int, size: CGSize, overhang: CGFloat, back: CGFloat) -> Path {
        let view = viewPoints(size: size, overhang: overhang)
        let ops = layers[index].ops
        let base = view.base[index]
        let offset = view.offset?[index]
        let path = CGMutablePath()
        var k = 0
        func pt(_ i: Int) -> CGPoint {
            let p = base[i]
            guard let offset else { return p }
            let d = offset[i]
            return CGPoint(x: p.x + d.x * back, y: p.y + d.y * back)
        }
        for op in ops {
            switch op {
            case 0: path.move(to: pt(k)); k += 1
            case 1: path.addLine(to: pt(k)); k += 1
            case 2: path.addCurve(to: pt(k + 2), control1: pt(k), control2: pt(k + 1)); k += 3
            default: path.closeSubpath()
            }
        }
        return Path(path)
    }

    /// Every point, and its offset once ready, in view units for one size.
    private var viewCache: (size: CGSize, overhang: CGFloat, base: [[CGPoint]], offset: [[CGPoint]]?)?
    private let viewLock = NSLock()
    func viewPoints(size: CGSize, overhang: CGFloat) -> (base: [[CGPoint]], offset: [[CGPoint]]?) {
        viewLock.lock(); defer { viewLock.unlock() }
        let ready = readyOffsets
        if let c = viewCache, c.size == size, c.overhang == overhang, (c.offset != nil || ready == nil) {
            return (c.base, c.offset)
        }
        let unit = size.width / 358, origin = SaplingArt.origin, scale = SaplingArt.scale
        let base = layers.map { layer in
            layer.points.map { CGPoint(x: (origin.x + $0.x * scale) * unit, y: (origin.y + $0.y * scale) * unit + overhang) }
        }
        let offset = ready.map { all in all.map { $0.map { CGPoint(x: $0.x * scale * unit, y: $0.y * scale * unit) } } }
        viewCache = (size, overhang, base, offset)
        return (base, offset)
    }

    private var pinnedCache: (size: CGSize, overhang: CGFloat, paths: [Int: Path]) = (.zero, 0, [:])
    private let pinnedLock = NSLock()
    func pinnedPath(_ index: Int, size: CGSize, overhang: CGFloat, make: () -> Path) -> Path {
        pinnedLock.lock(); defer { pinnedLock.unlock() }
        if pinnedCache.size != size || pinnedCache.overhang != overhang {
            pinnedCache = (size, overhang, [:])
        }
        if let path = pinnedCache.paths[index] { return path }
        let path = make()
        pinnedCache.paths[index] = path
        return path
    }

    private init?() {
        guard let url = Bundle.main.url(forResource: "SaplingArtPaths", withExtension: "bin"),
              let data = try? Data(contentsOf: url), data.count > 8,
              data.prefix(4) == Data("SAP1".utf8) else { return nil }
        var cursor = 4
        func read<T: FixedWidthInteger>(_: T.Type) -> T {
            let size = MemoryLayout<T>.size
            var value: T = 0
            withUnsafeMutableBytes(of: &value) { $0.copyBytes(from: data[cursor..<cursor + size]) }
            cursor += size
            return T(littleEndian: value)
        }
        let count = Int(read(UInt32.self))
        var layers: [Layer] = []
        for _ in 0..<count {
            let role = read(UInt8.self)
            let rgba = read(UInt32.self)
            _ = read(UInt8.self)  // even-odd: both clips are, and fills do not overlap themselves
            let opCount = Int(read(UInt32.self)), floatCount = Int(read(UInt32.self))
            let ops = [UInt8](data[cursor..<cursor + opCount]); cursor += opCount
            var points: [CGPoint] = []
            points.reserveCapacity(floatCount / 2)
            for _ in 0..<floatCount / 2 {
                let x = Float(bitPattern: read(UInt32.self)), y = Float(bitPattern: read(UInt32.self))
                points.append(CGPoint(x: CGFloat(x), y: CGFloat(y)))
            }
            let color = Color(red: Double((rgba >> 24) & 0xFF) / 255,
                              green: Double((rgba >> 16) & 0xFF) / 255,
                              blue: Double((rgba >> 8) & 0xFF) / 255)
            layers.append(Layer(role: role, color: color, ops: ops, points: points))
        }
        self.layers = layers
        inkClip = layers.firstIndex { $0.role == 0 }
        leafClip = layers.firstIndex { $0.role == 1 }
        inkFills = layers.indices.filter { layers[$0].role == 2 }
        veinFills = layers.indices.filter { layers[$0].role == 3 }
    }

    /// The mound and the ground under it stay where they are: the warp is
    /// pinned on the plant, and the soil is drawn by both stages in place.
    private static func pin(_ y: CGFloat) -> CGFloat {
        min(max((925 - y) / 30, 0), 1)
    }

    private static func makeOffsets(_ layers: [Layer]) -> [[CGPoint]] {
        let origin = SaplingArt.origin, scale = SaplingArt.scale
        let warp = SaplingWarp.shared
        return layers.map { layer in
            layer.points.map { p in
                let weight = pin(p.y)
                guard weight > 0 else { return .zero }
                let canvas = CGPoint(x: (origin.x + p.x * scale) / 358, y: (origin.y + p.y * scale) / 330)
                let back = warp.mapBack(canvas)
                let art = CGPoint(x: (back.x * 358 - origin.x) / scale, y: (back.y * 330 - origin.y) / scale)
                return CGPoint(x: (art.x - p.x) * weight, y: (art.y - p.y) * weight)
            }
        }
    }
}
