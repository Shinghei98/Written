#if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
import AVFoundation
import Combine
import CoreGraphics
import CoreMedia
import Foundation
import ImageIO
import SwiftUI
import UIKit

extension GardenIdentity {
    fileprivate var artworkName: String {
        switch self {
        case .gunner: return "GardenGunner"
        case .nomad: return "GardenNomad"
        }
    }
}

/// Images are printed edge to edge. The movie aperture and the finished
/// card each supply their own outer silhouette.
struct GardenFront: View {
    let identity: GardenIdentity
    static let ratio: CGFloat = 512 / 875

    var body: some View {
        GeometryReader { bounds in
            Image(identity.artworkName).resizable()
                .frame(width: bounds.size.width, height: bounds.size.height)
                .clipShape(RoundedRectangle(cornerRadius: bounds.size.width * 0.035))
        }
        .aspectRatio(Self.ratio, contentMode: .fit)
        .accessibilityHidden(true)
    }

    /// The printed card uses the same tilt on the notebook and both Story pages.
    func tilted(height: CGFloat) -> some View {
        frame(width: height * Self.ratio, height: height)
            .rotationEffect(.degrees(-5))
            .shadow(color: GardenPalette.ink.opacity(0.14), radius: 5, y: 3)
    }

    var movieFace: CGImage? {
        UIImage(named: identity.artworkName)?.cgImage
    }
}

/// Blender and the iOS layer tree both measure positions from the top left.
/// The mask sheet is row-major and starts at movie frame 361.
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

}

/// A timed layer over the original H.264 movie keeps its video and audio on the
/// native playback path. Each tile carries the aperture in its alpha channel.
private struct GardenOverlay {
    let face: CGImage
    let aperture: CGImage
    let layout: GardenPlacement

    static func load(face: CGImage) async throws -> Self {
        guard let json = Bundle.main.url(forResource: "GardenPlacement", withExtension: "json"),
              let sheet = Bundle.main.url(forResource: "GardenAperture", withExtension: "png"),
              let source = CGImageSourceCreateWithURL(sheet as CFURL, nil),
              let aperture = CGImageSourceCreateImageAtIndex(source, 0, [
                kCGImageSourceShouldCacheImmediately: true
              ] as CFDictionary),
              aperture.width == 3456, aperture.height == 4096,
              [.first, .last, .premultipliedFirst, .premultipliedLast, .alphaOnly].contains(aperture.alphaInfo)
        else { throw CocoaError(.fileReadCorruptFile) }
        let layout = try JSONDecoder().decode(GardenPlacement.self, from: Data(contentsOf: json))
        guard layout.valid else { throw CocoaError(.fileReadCorruptFile) }
        return Self(face: face, aperture: aperture, layout: layout)
    }

    @MainActor
    func install(in clock: AVSynchronizedLayer) {
        let canvas = CGRect(x: 0, y: 0, width: layout.width, height: layout.height)
        clock.bounds = canvas

        let artwork = CALayer()
        artwork.contents = face
        artwork.contentsGravity = .resize
        let reveal = CALayer()
        reveal.frame = canvas
        reveal.addSublayer(artwork)
        clock.addSublayer(reveal)

        let mask = CALayer()
        mask.frame = canvas
        mask.contents = aperture
        mask.contentsGravity = .resize
        reveal.mask = mask

        let frames = layout.frames
        let tileWidth = 1 / CGFloat(GardenPlacement.columns)
        let tileHeight = 1 / CGFloat(GardenPlacement.rows)
        let tiles = frames.indices.map { index in
            CGRect(x: CGFloat(index % GardenPlacement.columns) * tileWidth,
                   y: CGFloat(index / GardenPlacement.columns) * tileHeight,
                   width: tileWidth, height: tileHeight)
        }
        // Tile zero is transparent across the entire image, so the raw film
        // remains visible even before the animation begins or while seeking.
        mask.contentsRect = tiles[0]
        let times = (0...frames.count).map { NSNumber(value: Double($0) / Double(frames.count)) }
        func animate(_ layer: CALayer, _ key: String, _ values: [NSValue]) {
            let animation = CAKeyframeAnimation(keyPath: key)
            animation.beginTime = Double(frames[0].frame - 1) / Double(layout.fps)
            animation.duration = Double(frames.count) / Double(layout.fps)
            animation.calculationMode = .discrete
            animation.keyTimes = times
            animation.values = values + [values[values.count - 1]]
            animation.fillMode = .both
            animation.isRemovedOnCompletion = false
            layer.add(animation, forKey: key)
        }

        // All three tracks sample the same frame on the player's clock,
        // including after Skip, interruptions, dropped frames and resizes.
        animate(artwork, "position", frames.map { NSValue(cgPoint: CGPoint(x: $0.x, y: $0.y)) })
        animate(artwork, "bounds", frames.map {
            NSValue(cgRect: CGRect(x: 0, y: 0, width: $0.width, height: $0.height))
        })
        animate(mask, "contentsRect", tiles.map { NSValue(cgRect: $0) })
    }
}

/// Keep the synchronized artwork above the picture and within the exact same
/// aspect-fit video rectangle when the container rotates or changes size.
private struct FilmSurface: UIViewRepresentable {
    let player: AVPlayer
    let overlay: GardenOverlay?
    let onSurfaceReady: () -> Void
    let onArtworkReady: () -> Void

    final class Surface: UIView {
        let video = AVPlayerLayer()
        private(set) var clock: AVSynchronizedLayer?

        override init(frame: CGRect) {
            super.init(frame: frame)
            video.videoGravity = .resizeAspect
            layer.addSublayer(video)
        }

        required init?(coder: NSCoder) { nil }

        func bind(_ player: AVPlayer, item: AVPlayerItem) {
            clear()
            video.player = player
            // Bind the player's timebase before the first frame. Adding card
            // artwork later must not attach a new clock to a playing item.
            let timed = AVSynchronizedLayer(playerItem: item)
            clock = timed
            layer.addSublayer(timed)
        }

        override func layoutSubviews() {
            super.layoutSubviews()
            CATransaction.begin()
            CATransaction.setDisableActions(true)
            video.frame = bounds
            if let clock, !bounds.isEmpty, !clock.bounds.isEmpty {
                let rect = AVMakeRect(aspectRatio: clock.bounds.size, insideRect: bounds)
                let scale = rect.width / clock.bounds.width
                clock.position = CGPoint(x: rect.midX, y: rect.midY)
                clock.setAffineTransform(CGAffineTransform(scaleX: scale, y: scale))
            }
            CATransaction.commit()
        }

        func clear() {
            clock?.removeFromSuperlayer()
            clock?.playerItem = nil
            clock = nil
            video.player = nil
        }
    }

    func makeUIView(context: Context) -> Surface { Surface(frame: .zero) }

    func updateUIView(_ view: Surface, context: Context) {
        guard let item = player.currentItem else { return }
        if view.video.player !== player {
            view.bind(player, item: item)
            DispatchQueue.main.async { [weak view] in
                if view?.clock?.playerItem === item { onSurfaceReady() }
            }
        }
        guard let overlay, let clock = view.clock, clock.sublayers?.isEmpty != false else { return }
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        overlay.install(in: clock)
        view.setNeedsLayout()
        view.layoutIfNeeded()
        CATransaction.commit()
        DispatchQueue.main.async { [weak view] in
            if view?.clock?.playerItem === item { onArtworkReady() }
        }
    }

    static func dismantleUIView(_ view: Surface, coordinator: ()) { view.clear() }
}

enum GardenFilmPhase { case introduction, opening, finished }

struct GardenFilm: View {
    // Blender numbers from one. Frame 376 is fully closed; 377 is the first
    // with any exposed face pixels. Cap the player itself, independent of UI timing.
    static let closedFrameTime = CMTime(value: 375, timescale: 24)
    let phase: GardenFilmPhase
    let front: GardenFront?
    let onReveal: () -> Void
    let onFinish: () -> Void
    let onFailure: () -> Void
    @Environment(\.scenePhase) private var scenePhase
    @State private var player: AVPlayer?
    @State private var overlay: GardenOverlay?
    @State private var surfaceReady = false
    @State private var overlayInstalled = false
    @State private var revealObserver: Any?

    private struct Playback: Equatable {
        let phase: GardenFilmPhase
        let active: Bool
        let surfaceReady: Bool
        let canOpen: Bool
    }

    var body: some View {
        let playback = Playback(phase: phase, active: scenePhase == .active,
                                surfaceReady: surfaceReady, canOpen: phase == .opening && overlayInstalled)
        ZStack {
            Color(red: 0.018, green: 0.03, blue: 0.09)
            if let player, let item = player.currentItem {
                FilmSurface(player: player, overlay: overlay,
                            onSurfaceReady: { surfaceReady = true },
                            onArtworkReady: { overlayInstalled = true })
                    .onReceive(item.publisher(for: \.status).receive(on: DispatchQueue.main)) {
                        if $0 == .failed { onFailure() }
                    }
                    .onReceive(NotificationCenter.default.publisher(
                        for: AVPlayerItem.didPlayToEndTimeNotification, object: item
                    ).receive(on: DispatchQueue.main)) { _ in
                        // The cap and the actual end both send this notification.
                        // A delayed cap notification can arrive after the cap was lifted.
                        if item.duration.isNumeric && item.currentTime() >= item.duration - CMTime(value: 1, timescale: 24) {
                            onFinish()
                        } else {
                            onReveal()
                        }
                    }
                    .onReceive(NotificationCenter.default.publisher(
                        for: AVPlayerItem.failedToPlayToEndTimeNotification, object: item
                    ).receive(on: DispatchQueue.main)) { _ in onFailure() }
            }
        }
        .ignoresSafeArea()
        .accessibilityHidden(true)
        .onAppear {
            guard player == nil else { return }
            guard let url = Bundle.main.url(forResource: "GardenFilm", withExtension: "mp4") else {
                onFailure()
                return
            }
            let item = AVPlayerItem(url: url)
            item.forwardPlaybackEndTime = Self.closedFrameTime
            let playback = AVPlayer(playerItem: item)
            playback.allowsExternalPlayback = false
            playback.actionAtItemEnd = .pause
            revealObserver = playback.addBoundaryTimeObserver(
                forTimes: [NSValue(time: Self.closedFrameTime)], queue: .main, using: onReveal
            )
            player = playback
        }
        .task(id: front != nil && player != nil) {
            guard let front, player != nil else { return }
            guard let face = front.movieFace else { onFailure(); return }
            do {
                let prepared = try await GardenOverlay.load(face: face)
                try Task.checkCancellation()
                overlay = prepared
            } catch {
                if !Task.isCancelled { onFailure() }
            }
        }
        .task(id: playback) {
            guard !Task.isCancelled, playback.surfaceReady, let player, let item = player.currentItem else { return }
            guard playback.active else { player.pause(); return }
            switch playback.phase {
            case .introduction:
                player.play()
            case .opening:
                // Change the end bound only at the sealed card, never during
                // the opening shot. Skip uses this same handoff.
                let release = playback.canOpen && item.forwardPlaybackEndTime.isNumeric
                if release || item.currentTime() < Self.closedFrameTime {
                    player.pause()
                    if release { item.forwardPlaybackEndTime = .invalid }
                    let positioned = await player.seek(to: Self.closedFrameTime, toleranceBefore: .zero,
                                                       toleranceAfter: .zero)
                    guard !Task.isCancelled else { return }
                    guard positioned else { onFailure(); return }
                }
                if playback.canOpen { player.play() } else { player.pause() }
            case .finished:
                player.pause()
            }
        }
        .onDisappear {
            if let revealObserver { player?.removeTimeObserver(revealObserver) }
            revealObserver = nil
            player?.pause()
            player?.replaceCurrentItem(with: nil)
            player = nil
            overlay = nil
            surfaceReady = false
            overlayInstalled = false
        }
    }
}
#endif
