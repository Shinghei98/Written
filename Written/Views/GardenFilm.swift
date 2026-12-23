#if WRITTEN_INTERNAL_RECALL
import AVFoundation
import Combine
import CoreGraphics
import CoreMedia
import Foundation
import CoreImage
import SwiftUI
import UIKit

/// One face per draw. Both the movie and the settled reading use this view.
struct GardenFront: View {
    let identity: GardenIdentity
    let artwork: UIImage?

    var body: some View {
        if let artwork {
            Color(red: 0.04, green: 0.08, blue: 0.17)
                .aspectRatio(GardenArcana.ratio, contentMode: .fit)
                .overlay { Image(uiImage: artwork).resizable().scaledToFill() }
                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                .accessibilityHidden(true)
        } else {
            GardenArcana(identity: identity)
        }
    }

    @MainActor
    func snapshot() -> CGImage? {
        let renderer = ImageRenderer(content: self.frame(width: 300, height: 480)
            .background(Color(red: 0.04, green: 0.08, blue: 0.17)))
        renderer.scale = 3
        renderer.isOpaque = true
        return renderer.cgImage
    }
}

/// Blender exports pixel positions from the top left. Core Image starts at
/// the bottom left. The mask sheet is row-major and starts at movie frame 361.
private struct GardenPlacement: Decodable, Sendable {
    struct Frame: Decodable, Sendable {
        let frame: Int
        let x, y, width, height: CGFloat
    }
    let width, height: CGFloat
    let fps: Int32
    let frames: [Frame]

    static let columns = 12
    static let rows = 8

    var valid: Bool {
        guard width == 1080, height == 1920, fps == 24,
              frames.count == Self.columns * Self.rows else { return false }
        return frames.enumerated().allSatisfy { index, p in
            p.frame == index + 361 && p.width > 0 && p.height > 0 &&
                p.x >= p.width / 2 && p.x <= width - p.width / 2 &&
                p.y >= p.height / 2 && p.y <= height - p.height / 2
        }
    }

    func rect(for p: Frame, in extent: CGRect) -> CGRect {
        let sx = extent.width / width, sy = extent.height / height
        return CGRect(x: extent.minX + (p.x - p.width / 2) * sx,
                      y: extent.maxY - (p.y + p.height / 2) * sy,
                      width: p.width * sx, height: p.height * sy)
    }
}

private struct GardenComposite {
    let face: CIImage
    let masks: CIImage
    let layout: GardenPlacement

    private func fit(_ image: CIImage, in rect: CGRect) -> CIImage {
        let src = image.extent
        let sx = rect.width / src.width, sy = rect.height / src.height
        let transform = CGAffineTransform(a: sx, b: 0, c: 0, d: sy,
                                          tx: rect.minX - src.minX * sx,
                                          ty: rect.minY - src.minY * sy)
        return image.clampedToExtent().transformed(by: transform).cropped(to: rect)
    }

    func compose(_ plate: CIImage, at time: CMTime) -> CIImage {
        guard time.isNumeric else { return plate }
        let frame = CMTimeConvertScale(time, timescale: layout.fps, method: .roundHalfAwayFromZero).value
        let start = Int64(layout.frames[0].frame - 1)
        guard frame >= start else { return plate }

        // No separate timer or second decoder. Dropped frames, pauses and
        // seeking always sample the same instant in the aperture and the film.
        let index = min(Int(frame - start), layout.frames.count - 1)
        let column = index % GardenPlacement.columns
        let row = GardenPlacement.rows - 1 - index / GardenPlacement.columns
        let tile = CGRect(x: column * 288, y: row * 512, width: 288, height: 512)
        let matte = fit(masks.cropped(to: tile), in: plate.extent)
        let rect = layout.rect(for: layout.frames[index], in: plate.extent)
        let front = fit(face, in: rect).clampedToExtent()
        return front.applyingFilter("CIBlendWithMask", parameters: [
            kCIInputBackgroundImageKey: plate, kCIInputMaskImageKey: matte
        ]).cropped(to: plate.extent)
    }

    static func makeItem(face: CGImage) async throws -> AVPlayerItem {
        guard let film = Bundle.main.url(forResource: "GardenFilm", withExtension: "mp4"),
              let json = Bundle.main.url(forResource: "GardenPlacement", withExtension: "json"),
              let sheet = Bundle.main.url(forResource: "GardenAperture", withExtension: "png"),
              let masks = CIImage(contentsOf: sheet, options: [.colorSpace: NSNull()]),
              masks.extent.size == CGSize(width: 3456, height: 4096),
              let space = CGColorSpace(name: CGColorSpace.sRGB) else { throw CocoaError(.fileReadCorruptFile) }
        let layout = try JSONDecoder().decode(GardenPlacement.self, from: Data(contentsOf: json))
        guard layout.valid else { throw CocoaError(.fileReadCorruptFile) }
        let asset = AVURLAsset(url: film)
        let compositor = GardenComposite(face: CIImage(cgImage: face), masks: masks, layout: layout)
        let context = CIContext(options: [.workingColorSpace: space, .cacheIntermediates: false])
        let composition = try await AVVideoComposition.videoComposition(with: asset) { request in
            let output = compositor.compose(request.sourceImage, at: request.compositionTime)
            request.finish(with: output, context: context)
        }
        let item = AVPlayerItem(asset: asset)
        item.videoComposition = composition
        return item
    }
}

/// AVPlayerLayer keeps the system transport controls out of the garden.
private struct FilmSurface: UIViewRepresentable {
    let player: AVPlayer

    final class Surface: UIView {
        override class var layerClass: AnyClass { AVPlayerLayer.self }
        var video: AVPlayerLayer { layer as! AVPlayerLayer }
    }

    func makeUIView(context: Context) -> Surface {
        let view = Surface()
        view.video.videoGravity = .resizeAspect
        view.video.player = player
        return view
    }

    func updateUIView(_ view: Surface, context: Context) {
        view.video.player = player
    }

    static func dismantleUIView(_ view: Surface, coordinator: ()) {
        view.video.player = nil
    }
}

struct GardenFilm: View {
    let front: GardenFront
    let onFinish: () -> Void
    @Environment(\.scenePhase) private var scenePhase
    @State private var player: AVPlayer?

    var body: some View {
        ZStack(alignment: .bottomTrailing) {
            Color(red: 0.018, green: 0.03, blue: 0.09).ignoresSafeArea()
            if let player, let item = player.currentItem {
                FilmSurface(player: player)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .ignoresSafeArea()
                    .accessibilityHidden(true)
                    .onAppear { if scenePhase == .active { player.play() } }
                    .onChange(of: scenePhase) { phase in
                        if phase == .active { player.play() } else { player.pause() }
                    }
                    .onReceive(item.publisher(for: \.status).receive(on: DispatchQueue.main)) {
                        if $0 == .failed { onFinish() }
                    }
                    .onReceive(NotificationCenter.default.publisher(
                        for: AVPlayerItem.didPlayToEndTimeNotification, object: item
                    ).receive(on: DispatchQueue.main)) { _ in onFinish() }
                    .onReceive(NotificationCenter.default.publisher(
                        for: AVPlayerItem.failedToPlayToEndTimeNotification, object: item
                    ).receive(on: DispatchQueue.main)) { _ in onFinish() }
            } else {
                ProgressView().tint(.white).frame(maxWidth: .infinity, maxHeight: .infinity)
            }

            Button(action: onFinish) {
                Text("Skip").font(.system(size: 15, weight: .medium))
                    .padding(.horizontal, 20).frame(minHeight: 44)
                    .foregroundStyle(.white)
                    .background(.black.opacity(0.42), in: Capsule())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Skip animation and show my card")
            .accessibilityIdentifier("garden.card.skip")
            .padding(16)
        }
        .task {
            guard let face = front.snapshot() else { onFinish(); return }
            do {
                let item = try await GardenComposite.makeItem(face: face)
                try Task.checkCancellation()
                let playback = AVPlayer(playerItem: item)
                playback.allowsExternalPlayback = false
                playback.actionAtItemEnd = .pause
                player = playback
            } catch {
                if !Task.isCancelled { onFinish() }
            }
        }
        .onDisappear {
            player?.pause()
            player?.replaceCurrentItem(with: nil)
            player = nil
        }
    }
}
#endif
