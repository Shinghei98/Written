#if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
import CoreText
import UIKit
import SwiftUI

enum GardenSticker: Identifiable {
    case toon(GardenIdentity), origin(GardenOriginStamp, GardenOriginArtwork?), music(String), pet(Image), hobby(String)

    var id: String {
        switch self {
        case .toon(let identity): identity.title
        case .origin: "origin.stamp"
        case .music(let word): word
        case .pet: "Pet watercolor"
        case .hobby(let word): "Hobby \(word)"
        }
    }

    // The layout ID stays stable across hometown changes. The hosted lid
    // captures the actual image at creation, so a different print needs a new view.
    var displayID: String {
        guard case .origin(let stamp, let artwork) = self else { return id }
        return [id, stamp.rawValue, artwork?.country ?? "", artwork?.image == nil ? "draft" : "print"].joined(separator: "|")
    }

    var spokenLabel: String {
        if case .origin(let stamp, _) = self { return "\(stamp.rawValue) origin stamp" }
        return id
    }

    // Earlier notebooks keyed music by its compact label and hobbies by their word.
    private var legacyMusicID: String? {
        guard case .music(let word) = self else { return nil }
        return word.replacingOccurrences(of: " ", with: "")
    }

    func savedPosition(in positions: [String: CGPoint], stickers: [Self]) -> CGPoint? {
        if let point = positions[id] { return point }
        // Older layouts stored the bundled illustration's city as the key.
        if case .origin(let stamp, let art) = self, stamp.asset(in: art?.country) != nil { return positions[stamp.rawValue] }
        if let key = legacyMusicID { return positions[key] }
        guard case .hobby(let word) = self,
              !stickers.contains(where: { $0.id == word || $0.legacyMusicID == word }) else { return nil }
        return positions[word]
    }

    @ViewBuilder var artwork: some View {
        switch self {
        case .toon(let identity): Image(identity == .gunner ? "GardenGunnerSticker" : "GardenNomadSticker").resizable().scaledToFit()
        case .origin(let stamp, let art): GardenPostageStamp(stamp: stamp, artwork: art)
        case .music(let word): HeadphoneSticker(word: word)
        case .pet(let image): image.resizable().scaledToFit()
        case .hobby(let word): HobbyLettering(word: word)
        }
    }

    @ViewBuilder var printedArtwork: some View {
        switch self {
        case .origin, .pet: artwork // Already finished with a paper edge.
        default: artwork.modifier(StickerCutLine())
        }
    }

    var layout: GardenStickerLayout {
        switch self {
        case .toon: .toon
        case .origin: .origin
        case .music: .music
        case .hobby(let word): .hobby(word.count)
        case .pet: .pet
        }
    }

    func decal(in slot: GardenStickerLayout.Slot) -> some View {
        printedArtwork.frame(width: slot.size.width, height: slot.size.height)
            .rotationEffect(.degrees(slot.angle))
    }

    static func collection(_ reading: GardenReading) -> [Self] {
        var stickers: [Self] = [.toon(reading.identity)]
        if let stamp = reading.originStamp ?? reading.inferredOrigin {
            let art = reading.originArtwork
            stickers.append(.origin(stamp, art?.stamp == stamp ? art : nil))
        }
        if let word = GardenMusicSticker.printable(reading.musicStickerWord) { stickers.append(.music(word)) }
        if let bytes = reading.petWatercolor, let image = UIImage(data: bytes) { stickers.append(.pet(Image(uiImage: image))) }
        if let word = GardenHobbySticker.printable(reading.hobbyWord) { stickers.append(.hobby(word)) }
        return stickers
    }
}

/// Measure actual glyphs so a long word cannot wrap, truncate or change the line spacing.
private struct HobbyLettering: View {
    let word: String

    var body: some View {
        Canvas { context, size in
            let font = UIFont(name: "Impact", size: 180)
                ?? UIFont(name: "AvenirNextCondensed-Heavy", size: 180)
                ?? UIFont.systemFont(ofSize: 180, weight: .black)
            let rows = ["EAT,", "SLEEP,", word + ",", "REPEAT."].map { label in
                let line = CTLineCreateWithAttributedString(NSAttributedString(
                    string: label, attributes: [.font: font, .foregroundColor: UIColor.black]
                ))
                return (line: line, ink: CTLineGetBoundsWithOptions(line, .useGlyphPathBounds))
            }
            // Match the Impact master even on phones with a wider fallback face.
            // Allow extra leading for deeper commas or a tall accented letter.
            let widthRatio = min(1, 3.6 * font.capHeight / max(1, rows[3].ink.width))
            let clearance = zip(rows, rows.dropFirst()).map { upper, lower in
                lower.ink.maxY - upper.ink.minY + 2
            }.max() ?? 0
            let step = ceil(max(font.capHeight * 1.15, clearance))
            var block = CGRect.null
            for (index, row) in rows.enumerated() {
                block = block.union(CGRect(x: 0, y: row.ink.minY - CGFloat(index) * step,
                                           width: row.ink.width, height: row.ink.height))
            }
            block = block.insetBy(dx: -12, dy: -12)
            let scale = min(size.width / (block.width * widthRatio), size.height / block.height)
            guard scale > 0 else { return }
            context.withCGContext { canvas in
                canvas.translateBy(x: size.width / 2, y: size.height / 2)
                canvas.scaleBy(x: scale * widthRatio, y: -scale)
                canvas.textMatrix = .identity
                for (index, row) in rows.enumerated() {
                    canvas.textPosition = CGPoint(x: -block.midX - row.ink.minX,
                                                  y: -block.midY - CGFloat(index) * step)
                    CTLineDraw(row.line, canvas)
                }
            }
        }
    }
}

struct GardenCoverArtwork: View {
    let stickers: [GardenSticker]
    var positions: [String: CGPoint] = [:]
    var body: some View {
        Image("GardenLaptopLid").resizable().aspectRatio(1.5, contentMode: .fit)
            .overlay {
                GeometryReader { box in
                    ForEach(stickers) { sticker in
                        let slot = sticker.layout.lid(width: box.size.width)
                        let saved = sticker.savedPosition(in: positions, stickers: stickers)
                        let center = slot.lidCenter(in: box.size, saved: saved)
                        sticker.decal(in: slot)
                            .position(x: box.size.width * center.x, y: box.size.height * center.y)
                    }
                }
            }
    }
}

#if !WRITTEN_STAGING
struct GardenStickerShare: UIViewControllerRepresentable {
    let image: UIImage
    func makeUIViewController(context: Context) -> UIActivityViewController {
        UIActivityViewController(activityItems: [image], applicationActivities: nil)
    }
    func updateUIViewController(_ controller: UIActivityViewController, context: Context) {}
}

enum GardenStickerPanel: Identifiable {
    case sharing(UIImage), story(UIImage)
#if !WRITTEN_CAMPUS_PROFILE
    case purchase
#endif
    var id: String {
        switch self {
        case .sharing: "share"
        case .story: "story"
#if !WRITTEN_CAMPUS_PROFILE
        case .purchase: "purchase"
#endif
        }
    }
}

#endif

private final class GardenLidLayout: ObservableObject {
    @Published var positions: [String: CGPoint]
    init(_ positions: [String: CGPoint]) { self.positions = positions }
}

private struct LiveGardenLid: View {
    let stickers: [GardenSticker]
    @ObservedObject var layout: GardenLidLayout

    var body: some View { GardenCoverArtwork(stickers: stickers, positions: layout.positions) }
}

struct GardenStickerCover: UIViewRepresentable {
    let stickers: [GardenSticker]
    let positions: [String: CGPoint]
    let onDrop: ([String: CGPoint]) -> Void

    func makeCoordinator() -> Driver { Driver() }

    func makeUIView(context: Context) -> CoverScroll {
        let scroll = CoverScroll(stickers: stickers, positions: positions)
        scroll.delegate = context.coordinator
        context.coordinator.scroll = scroll
        context.coordinator.onDrop = onDrop
        let drag = UIPanGestureRecognizer(target: context.coordinator, action: #selector(Driver.moveSticker(_:)))
        drag.maximumNumberOfTouches = 1
        drag.delegate = context.coordinator
        scroll.addGestureRecognizer(drag)
        scroll.panGestureRecognizer.require(toFail: drag)
        let tap = UITapGestureRecognizer(target: context.coordinator, action: #selector(Driver.doubleTap(_:)))
        tap.numberOfTapsRequired = 2
        scroll.addGestureRecognizer(tap)
        scroll.accessibilityIdentifier = "zoom.canvas"
        return scroll
    }

    func updateUIView(_ scroll: CoverScroll, context: Context) {
        context.coordinator.onDrop = onDrop
        if context.coordinator.dragging == nil, positions != scroll.decalLayout.positions {
            scroll.decalLayout.positions = positions
        }
    }

    final class CoverScroll: UIScrollView {
        let picture: UIView
        let stickers: [GardenSticker]
        fileprivate let decalLayout: GardenLidLayout
        var lastSize = CGSize.zero

        init(stickers: [GardenSticker], positions: [String: CGPoint]) {
            let layout = GardenLidLayout(positions)
            self.decalLayout = layout
            self.stickers = stickers
            picture = UIHostingConfiguration { LiveGardenLid(stickers: stickers, layout: layout) }
                .margins(.all, 0).makeContentView()
            super.init(frame: .zero)
            minimumZoomScale = 1; maximumZoomScale = 4
            showsHorizontalScrollIndicator = false; showsVerticalScrollIndicator = false
            contentInsetAdjustmentBehavior = .never
            backgroundColor = .clear
            clipsToBounds = true
            bouncesZoom = false
            bounces = false
            accessibilityLabel = "MacBook cover"
            accessibilityHint = "Drag a sticker to move it. Pinch or double-tap to zoom."
            accessibilityValue = "1.00"
            addSubview(picture)
        }
        required init?(coder: NSCoder) { nil }
        override func layoutSubviews() {
            super.layoutSubviews()
            guard bounds.size != lastSize, bounds.width > 0, bounds.height > 0 else { return }
            lastSize = bounds.size
            setZoomScale(1, animated: false)
            let size = GardenStickerLayout.lidSize(fitting: bounds.size)
            picture.frame = CGRect(origin: .zero, size: size)
            contentSize = size
            centerContent()
        }
        func centerContent() {
            let x = max(0,(bounds.width-contentSize.width)/2), y = max(0,(bounds.height-contentSize.height)/2)
            let insets = UIEdgeInsets(top:y,left:x,bottom:y,right:x)
            if contentInset != insets { contentInset = insets }
        }
        func zoomTo(_ scale: CGFloat, around point: CGPoint) {
            if scale <= 1 { setZoomScale(1, animated: true); return }
            let size = CGSize(width:bounds.width/scale, height:bounds.height/scale)
            zoom(to: CGRect(x:point.x-size.width/2,y:point.y-size.height/2,width:size.width,height:size.height),animated:true)
        }
    }
    final class Driver: NSObject, UIScrollViewDelegate, UIGestureRecognizerDelegate {
        var onDrop: (([String: CGPoint]) -> Void)?
        var dragging: GardenSticker?
        private var origin = CGPoint.zero
        private var touchStart = CGPoint.zero
        private var initialPositions: [String: CGPoint] = [:]

        func gestureRecognizer(_ gesture: UIGestureRecognizer, shouldReceive touch: UITouch) -> Bool {
            guard let scroll, gesture.numberOfTouches == 0 else { return false }
            touchStart = touch.location(in: scroll.picture)
            return true
        }

        // Reserve a drag only when it starts on a decal. Else the notebook or lid can scroll.
        func gestureRecognizerShouldBegin(_ gesture: UIGestureRecognizer) -> Bool {
            guard let scroll else { return false }
            let size = scroll.picture.bounds.size
            guard size.width > 0, size.height > 0 else { return false }
            let touchRadius = 22 / scroll.zoomScale
            var nearest: CGFloat = .infinity
            dragging = nil
            for item in scroll.stickers.reversed() {
                let p = item.layout.lid(width: size.width)
                let saved = item.savedPosition(in: scroll.decalLayout.positions, stickers: scroll.stickers)
                let center = p.lidCenter(in: size, saved: saved)
                let delta = CGPoint(x: touchStart.x - center.x * size.width, y: touchStart.y - center.y * size.height)
                    .applying(CGAffineTransform(rotationAngle: -p.angle * .pi / 180))
                let distance = hypot(delta.x, delta.y)
                if abs(delta.x) <= max(touchRadius, p.size.width / 2),
                   abs(delta.y) <= max(touchRadius, p.size.height / 2), distance < nearest {
                    dragging = item
                    origin = center
                    nearest = distance
                }
            }
            initialPositions = scroll.decalLayout.positions
            return dragging != nil
        }

        func gestureRecognizer(_ gesture: UIGestureRecognizer, shouldBeRequiredToFailBy other: UIGestureRecognizer) -> Bool {
            guard let scroll, let ancestor = other.view as? UIScrollView else { return false }
            return other === ancestor.panGestureRecognizer && scroll.isDescendant(of: ancestor)
        }

        func gestureRecognizer(_ gesture: UIGestureRecognizer, shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer) -> Bool {
            other is UIPinchGestureRecognizer
        }

        @objc func moveSticker(_ gesture: UIPanGestureRecognizer) {
            guard let scroll, let sticker = dragging else { return }
            switch gesture.state {
            case .began, .changed, .ended:
                let size = scroll.picture.bounds.size
                let finger = gesture.location(in: scroll.picture)
                let point = CGPoint(x: origin.x + (finger.x - touchStart.x) / size.width,
                                    y: origin.y + (finger.y - touchStart.y) / size.height)
                let slot = sticker.layout.lid(width: size.width)
                scroll.decalLayout.positions[sticker.id] = slot.lidCenter(in: size, saved: point)
                if gesture.state == .ended {
                    dragging = nil
                    onDrop?(scroll.decalLayout.positions)
                }
            case .cancelled, .failed:
                scroll.decalLayout.positions = initialPositions
                dragging = nil
            default: break
            }
        }

        weak var scroll: CoverScroll?
        func viewForZooming(in scrollView: UIScrollView) -> UIView? { scroll?.picture }
        func scrollViewDidZoom(_ scrollView: UIScrollView) {
            scroll?.centerContent()
            let scale = scrollView.zoomScale
            scrollView.accessibilityValue = String(format: "%.2f", Double(scale))
        }
        @objc func doubleTap(_ sender: UITapGestureRecognizer) {
            guard let scroll else { return }
            scroll.zoomTo(scroll.zoomScale > 1.02 ? 1 : 2, around: sender.location(in: scroll.picture))
        }
    }
}

#endif
