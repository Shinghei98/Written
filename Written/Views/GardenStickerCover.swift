#if WRITTEN_INTERNAL_RECALL
import UIKit
import SwiftUI

enum GardenSticker: Identifiable {
    case toon(GardenIdentity), origin(GardenOriginStamp), music(String), pet(Image), hobby(String)

    var id: String {
        switch self {
        case .toon(let identity): identity.title
        case .origin(let stamp): stamp.rawValue
        case .music(let word): word
        case .pet: "Pet watercolor"
        case .hobby(let word): word
        }
    }

    @ViewBuilder var artwork: some View {
        switch self {
        case .toon(let identity): Image(identity == .gunner ? "GardenGunnerSticker" : "GardenNomadSticker").resizable().scaledToFit()
        case .origin(let stamp): GardenPostageStamp(stamp: stamp)
        case .music(let word): HeadphoneSticker(word: word)
        case .pet(let image): image.resizable().scaledToFit()
        case .hobby(let word):
            if word == "COOK" || word == "BASKETBALL" {
                Image(word == "COOK" ? "GardenHobbyCook" : "GardenHobbyBasketball").resizable().scaledToFit()
            } else {
                Canvas { context, size in
                    let ink = context.resolve(Text("EAT,\nSLEEP,\n" + word + ",\nREPEAT.")
                        .font(.custom("AvenirNextCondensed-Heavy", fixedSize: 48)).foregroundColor(.black))
                    let measured = ink.measure(in: CGSize(width: 1000, height: 1000))
                    let scale = min(size.width / max(1, measured.width), size.height / max(1, measured.height))
                    context.translateBy(x: size.width / 2, y: size.height / 2)
                    context.scaleBy(x: scale, y: scale)
                    context.draw(ink, at: .zero, anchor: .center)
                }
            }
        }
    }

    @ViewBuilder var printedArtwork: some View {
        if case .origin = self { artwork } else { artwork.modifier(StickerCutLine()) }
    }

    var lidPlacement: (x: CGFloat, y: CGFloat, w: CGFloat, h: CGFloat, angle: Double) {
        switch self {
        case .toon: (0.24, 0.34, 0.176, 0.344, -11)
        case .origin: (0.78, 0.30, 0.08, 0.195, 10)
        case .music: (0.18, 0.73, 0.07, 0.105, -14)
        case .hobby: (0.44, 0.76, 0.104, 0.208, -5)
        case .pet: (0.77, 0.74, 0.20, 0.30, 6)
        }
    }

    // Each surface scales the same artwork proportions.
    func printSize(surfaceWidth: CGFloat) -> CGSize {
        CGSize(width: surfaceWidth * lidPlacement.w, height: surfaceWidth / 1.5 * lidPlacement.h)
    }

    func decal(surfaceWidth: CGFloat) -> some View {
        let size = printSize(surfaceWidth: surfaceWidth)
        return printedArtwork.frame(width: size.width, height: size.height)
            .rotationEffect(.degrees(lidPlacement.angle))
    }

    // The aluminium surface inside the feet, hinge and rounded rim of the lid art.
    func lidCenter(_ proposed: CGPoint?) -> CGPoint {
        let p = lidPlacement
        let angle = p.angle * .pi / 180
        let dx = (abs(cos(angle)) * p.w + abs(sin(angle)) * p.h / 1.5) / 2 + 0.012
        let dy = (abs(sin(angle)) * p.w * 1.5 + abs(cos(angle)) * p.h) / 2 + 0.018
        let center = proposed ?? CGPoint(x: p.x, y: p.y)
        return CGPoint(x: min(max(center.x, 0.05 + dx), 0.95 - dx),
                       y: min(max(center.y, 0.045 + dy), 0.93 - dy))
    }

    static func collection(_ reading: GardenReading) -> [Self] {
        var stickers: [Self] = [.toon(reading.identity)]
        if let stamp = reading.originStamp { stickers.append(.origin(stamp)) }
        if let word = reading.musicStickerWord { stickers.append(.music(word)) }
        if let bytes = reading.petWatercolor, let image = UIImage(data: bytes) { stickers.append(.pet(Image(uiImage: image))) }
        if let word = reading.hobbyWord { stickers.append(.hobby(word)) }
        return stickers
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
                        let center = sticker.lidCenter(positions[sticker.id])
                        sticker.decal(surfaceWidth: box.size.width)
                            .position(x: box.size.width * center.x, y: box.size.height * center.y)
                    }
                }
            }
    }
}

struct GardenStickerShare: UIViewControllerRepresentable {
    let image: UIImage
    func makeUIViewController(context: Context) -> UIActivityViewController {
        UIActivityViewController(activityItems: [image], applicationActivities: nil)
    }
    func updateUIViewController(_ controller: UIActivityViewController, context: Context) {}
}

enum GardenStickerPanel: Identifiable {
    case sharing(UIImage), story(UIImage), purchase
    var id: String {
        switch self {
        case .sharing: "share"
        case .story: "story"
        case .purchase: "purchase"
        }
    }
}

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
            let w = min(bounds.width, bounds.height * 1.5)
            let size = CGSize(width: w, height: w / 1.5)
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
                let p = item.lidPlacement
                let center = item.lidCenter(scroll.decalLayout.positions[item.id])
                let delta = CGPoint(x: touchStart.x - center.x * size.width, y: touchStart.y - center.y * size.height)
                    .applying(CGAffineTransform(rotationAngle: -p.angle * .pi / 180))
                let distance = hypot(delta.x, delta.y)
                if abs(delta.x) <= max(touchRadius, size.width * p.w / 2),
                   abs(delta.y) <= max(touchRadius, size.height * p.h / 2), distance < nearest {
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
                scroll.decalLayout.positions[sticker.id] = sticker.lidCenter(point)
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
