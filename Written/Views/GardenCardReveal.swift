#if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
import CoreText
import SwiftUI
import UIKit

#if !WRITTEN_STAGING
struct GardenCardReveal: View {
    let draw: GardenDraw
    let load: () async throws -> GardenReading
    let onContinue: () -> Void
    @AppStorage private var lidLayoutData: Data
    @AppStorage private var paperLayoutData: Data

    init(draw: GardenDraw, load: @escaping () async throws -> GardenReading, onContinue: @escaping () -> Void) {
        self.draw = draw
        self.load = load
        self.onContinue = onContinue
        _phase = State(initialValue: draw.entry == .notebook ? .finished : .introduction)
#if !WRITTEN_CAMPUS_PROFILE
        _stickerPayment = StateObject(wrappedValue: StickerPayment(draw: draw))
#endif
        _paperLayoutData = AppStorage(wrappedValue: Data(), draw.paperLayoutKey)
        _lidLayoutData = AppStorage(wrappedValue: Data(), draw.lidLayoutKey)
    }

    private var lidPositions: [String: CGPoint] {
        (try? JSONDecoder().decode([String: CGPoint].self, from: lidLayoutData)) ?? [:]
    }

    private var paperPositions: [String: CGPoint] {
        (try? JSONDecoder().decode([String: CGPoint].self, from: paperLayoutData)) ?? [:]
    }

    @Environment(\.dynamicTypeSize) private var typeSize
    @ScaledMetric(relativeTo: .footnote) private var petRowHeight: CGFloat = 44
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var scenePhase
    @State private var reading: GardenReading?
    @State private var pet: GardenPetSticker?

    private var stickerReading: GardenReading? {
        guard var page = reading else { return nil }
        if !showingStickers || scenePhase != .active {
            page.petWatercolor = nil
        } else if let png = pet?.png {
            page.petWatercolor = png
        }
        return page
    }
    @State private var phase: GardenFilmPhase
    @State private var filmFailed = false
    @State private var loadFailed = false
    @State private var attempt = 0
    @State private var stickerPanel: GardenStickerPanel?
    @State private var shareFailed = false
    @State private var showingStickers = false
    @State private var openingStory = false
#if !WRITTEN_CAMPUS_PROFILE
    @StateObject private var stickerPayment: StickerPayment
#endif
    @AccessibilityFocusState private var titleFocused: Bool

    private var useFilm: Bool { !reduceMotion && !filmFailed && phase != .finished }

    private var pendingArtwork: GardenOriginArtwork? {
        guard showingStickers, scenePhase == .active,
              let art = reading?.originArtwork, art.awaitingPrint else { return nil }
        return art
    }

    var body: some View {
        ZStack {
            if useFilm {
                GardenFilm(phase: phase, front: reading.map(front), onReveal: reveal,
                           onFinish: finish, onFailure: { filmFailed = true })
            } else {
                still
            }
            controls
        }
        .accessibilityAddTraits(.isModal)
        .task(id: attempt) {
            loadFailed = false
            do {
                let resolved = try await load()
                try Task.checkCancellation()
                reading = resolved
            } catch {
                if !Task.isCancelled { loadFailed = true }
            }
        }
        .task(id: !useFilm && scenePhase == .active && reading != nil) {
            if !useFilm && scenePhase == .active && reading != nil { finish() }
        }
        .task(id: pendingArtwork) {
            guard let pending = pendingArtwork else { return }
            let update = try? await pending.follow(fetch: {
                guard pendingArtwork == pending else { throw CancellationError() }
                return try await InternalImport.shared.originArt(owner: draw.owner, importID: draw.importID)
            })
            guard let update, !Task.isCancelled, pendingArtwork == pending else { return }
            switch update {
            case .cleared: reading?.clearOrigin()
            case .replaced:
                reading?.clearOrigin()
                attempt += 1
            case let .printed(art): reading?.originArtwork = art
            }
        }
        .onChange(of: phase) { next in
            if next == .finished { titleFocused = true }
        }
    }

    private func reveal() {
        if phase == .introduction { phase = .opening }
    }

    private func finish() {
        guard phase != .finished, reading != nil else { return }
        withAnimation(reduceMotion ? nil : .easeOut(duration: 0.22)) { phase = .finished }
        if !reduceMotion && scenePhase == .active { UIImpactFeedbackGenerator(style: .soft).impactOccurred() }
    }

    private func front(_ reading: GardenReading) -> GardenFront {
        GardenFront(identity: reading.identity)
    }

    @ViewBuilder private var controls: some View {
        if useFilm && phase == .introduction {
            VStack {
                Spacer()
                HStack {
                    Spacer()
                    Button("Skip", action: reveal)
                        .font(.system(size: 15, weight: .medium))
                        .padding(.horizontal, 20).frame(minHeight: 44)
                        .background(.black.opacity(0.5), in: Capsule())
                        .accessibilityLabel("Skip to the card reveal")
                        .accessibilityIdentifier("garden.card.skip")
                }
            }
            .foregroundStyle(.white).padding(16)
        } else if phase != .finished || reading == nil {
            if loadFailed {
                VStack(spacing: 12) {
                    Text("Your answers couldn’t load.")
                    Button("Try again") { loadFailed = false; attempt += 1 }
                    Button("Continue to Memories", action: onContinue)
                }
                .padding(20)
                .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 16))
            } else if reading == nil {
                ProgressView("Finding your card…")
                    .padding(16).background(.regularMaterial, in: Capsule())
            }
        }
    }

    private func stickerAction(_ title: String, icon: String) -> some View {
        Label(title, systemImage: icon)
            .font(.system(size: 14, weight: .semibold))
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(GardenPalette.card, in: Capsule())
            .overlay { Capsule().strokeBorder(GardenPalette.ink.opacity(0.18)) }
    }

    @MainActor private func share(_ content: some View) {
        let renderer = ImageRenderer(content: content.environment(\.displayScale, 4))
        renderer.scale = 4
        if let image = renderer.uiImage { stickerPanel = .sharing(image) } else { shareFailed = true }
    }

    @MainActor private func openStory(_ reading: GardenReading, stickers: [GardenSticker], bookSize: CGSize,
                                      stickerPage: Bool, fromCheckout: Bool = false) async -> Bool {
        guard !openingStory else { return false }
        openingStory = true
        defer { openingStory = false }
        guard let image = GardenStickerExport.image(reading: reading, stickers: stickers,
                                                     positions: paperPositions, stickerPage: stickerPage,
                                                     bookSize: bookSize, typeSize: typeSize) else {
            if !fromCheckout { shareFailed = true }
            return false
        }
        guard await GardenStickerExport.openInstagram(image) else {
            if !fromCheckout { stickerPanel = .story(image) }
            return false
        }
#if !WRITTEN_CAMPUS_PROFILE
        if stickerPage { stickerPayment.storyOpened() }
#endif
        return true
    }

    private func notebookButtons(sharePage: @escaping () -> Void) -> some View {
        HStack(spacing: 10) {
            Button(action: sharePage) { stickerAction("Instagram Story", icon: "camera") }
                .buttonStyle(.plain)
                .disabled(openingStory)
#if !WRITTEN_CAMPUS_PROFILE
            if showingStickers {
                Button { stickerPanel = .purchase } label: {
                    stickerAction("Get sticker pack", icon: "bag")
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("stickers.purchase")
            }
#endif
            if !showingStickers {
                Button { showingStickers = true } label: {
                    stickerAction("View stickers", icon: "rectangle.on.rectangle")
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("stickers.open")
            }
        }
        .frame(height: NotebookGeometry.buttonHeight)
    }

    private func notebookActions(height: CGFloat, headerGap: CGFloat, sharePage: @escaping () -> Void) -> some View {
        VStack(spacing: 5) {
#if !WRITTEN_CAMPUS_PROFILE
            // A restored discount can arrive mid-turn. Keep measuring the same
            // hidden offer, just as on the note, without starting its timer.
            let offerVisible = showingStickers && !stickerPayment.hasShareDiscount
            StickerShareOffer(openingStory: openingStory, isPresented: offerVisible,
                              accessibilityID: "stickers.notebookOffer", action: sharePage)
                .fixedSize(horizontal: false, vertical: true)
                .shadow(color: GardenPalette.ink.opacity(0.12), radius: 3, y: 2)
                .padding(.horizontal, 8)
                .padding(.top, -(headerGap + 24))
                .allowsHitTesting(offerVisible && !openingStory)
                .accessibilityHidden(!offerVisible || stickerPanel != nil)
#endif
            NotebookControlArea(height: height) {
                VStack(spacing: NotebookGeometry.controlGap) {
                    notebookButtons(sharePage: sharePage)
                    // Only the visible sticker page may start a pet status request.
                    if showingStickers && self.reading?.petWatercolor == nil {
                        GardenPetControl(draw: draw, sticker: $pet)
                    }
                }
            }
        }
    }

    private var still: some View {
        VStack(spacing: 12) {
            if phase == .finished, let reading = stickerReading {
                let stickers = GardenSticker.collection(reading)
                GeometryReader { proxy in
                    let width = max(1, proxy.size.width)
                    // The original reading is stable across turns. The displayed
                    // copy adds or removes the private watercolor on each page.
                    let geometry = NotebookGeometry(available: proxy.size, accessibility: typeSize.isAccessibilitySize,
                                                    controls: .app(petRow: self.reading?.petWatercolor == nil ? petRowHeight : nil))
                    let headerGap = geometry.gap
                    let bookSize = geometry.bookSize
                    VStack(spacing: headerGap) {
                        GeometryReader { hero in
                            let heroHeight = hero.size.height
                            let cardHeight = max(1, min(heroHeight - 8, width * 1.25))
                            ZStack {
                                if showingStickers {
                                    GardenStickerCover(stickers: stickers, positions: lidPositions) { updated in
                                        if let data = try? JSONEncoder().encode(updated) { lidLayoutData = data }
                                    }
                                    .id(stickers.map(\.displayID))
                                    .frame(width: min(width, heroHeight * 1.5), height: heroHeight)
                                } else {
                                    front(reading).tilted(height: cardHeight)
                                }
                            }
                            .frame(width: width, height: heroHeight, alignment: showingStickers ? .center : .bottom)
                        }
                        // Move the illustration without moving the notebook during a page turn.
                        .offset(y: showingStickers ? 0 : headerGap + 18)
                        .zIndex(showingStickers ? 0 : 1)
                        .allowsHitTesting(showingStickers)
                        ToonNotebook(reading: reading, showingStickers: $showingStickers, reduceMotion: reduceMotion,
                                     bookSize: bookSize, stickers: stickers, positions: paperPositions,
                                     onStickerMove: { id, center in
                            var updated = paperPositions
                            updated[id] = center
                            if let data = try? JSONEncoder().encode(updated) { paperLayoutData = data }
                        }, onStickerTap: { sticker in
                            share(sticker.printedArtwork.frame(width: 280, height: 280).padding(10))
                        })
                        .accessibilityFocused($titleFocused)
                        notebookActions(height: geometry.controlHeight, headerGap: headerGap) {
                            let stickerPage = showingStickers
                            Task {
                                _ = await openStory(reading, stickers: stickers, bookSize: bookSize, stickerPage: stickerPage)
                            }
                        }
                        .zIndex(2)
                    }
#if !WRITTEN_CAMPUS_PROFILE
                    .task(id: showingStickers && scenePhase == .active) {
                        if showingStickers && scenePhase == .active { await stickerPayment.restoreShareCart() }
                    }
#endif
                    .onAppear {
                        // A tap or an interrupted film does not award a notebook.
                        draw.remember(.page(reading))
                        if draw.entry == .notebook { titleFocused = true }
                    }
                    .sheet(item: $stickerPanel) { panel in
                        switch panel {
                        case .sharing(let image): GardenStickerShare(image: image)
                        case .story(let image): GardenInstagramStorySheet(image: image)
#if !WRITTEN_CAMPUS_PROFILE
                        case .purchase:
                            GardenStickerCheckout(draw: draw, checkout: stickerPayment) {
                                await openStory(reading, stickers: stickers, bookSize: bookSize, stickerPage: true, fromCheckout: true)
                            }
#endif
                        }
                    }
                    .alert("Couldn’t prepare the image", isPresented: $shareFailed) {
                        Button("OK", role: .cancel) {}
                    }
                }
                Button("Continue to Memories", action: onContinue)
                    .buttonStyle(PressShrinkButtonStyle(fill: GardenPalette.ink, foreground: GardenPalette.card))
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("garden.card.continue")
            }
        }
        .padding(.horizontal, 16)
        .padding(.top, 8).padding(.bottom, 12)
        .frame(maxWidth: 632)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(GardenPalette.parchment.ignoresSafeArea())
    }
}
#endif

/// A page turn never changes the space reserved for controls. Long messages
/// can scroll at larger type sizes without squeezing the binding or the paper.
struct NotebookControlArea<Content: View>: View {
    let height: CGFloat
    @ViewBuilder let content: Content

    var body: some View {
        let area = ScrollView(.vertical) {
            content
                .frame(maxWidth: .infinity, minHeight: height)
        }
        .frame(height: height)
        if #available(iOS 16.4, *) {
            area.scrollBounceBehavior(.basedOnSize, axes: .vertical)
        } else {
            area
        }
    }
}

private struct NotebookTurnCorner: View {
    let animated: Bool
    @State private var lifted = false

    var body: some View {
        Canvas { context, size in
            let bottom = CGPoint(x: 0, y: size.height)
            let right = CGPoint(x: size.width, y: 0)
            var underneath = Path()
            underneath.move(to: bottom)
            underneath.addLine(to: right)
            underneath.addArc(tangent1End: CGPoint(x: size.width, y: size.height),
                              tangent2End: bottom, radius: 4)
            underneath.closeSubpath()
            context.fill(underneath, with: .color(Color(red: 0.97, green: 0.83, blue: 0.87)))

            var fold = Path()
            fold.move(to: bottom)
            fold.addLine(to: right)
            fold.addQuadCurve(to: CGPoint(x: 11, y: 11), control: CGPoint(x: 29, y: 12))
            fold.addQuadCurve(to: bottom, control: CGPoint(x: 13, y: 29))
            fold.closeSubpath()
            var shadow = context
            shadow.addFilter(.shadow(color: GardenPalette.ink.opacity(0.23), radius: 2, x: -1, y: -1))
            shadow.fill(fold, with: .color(.white))
            context.fill(fold, with: .linearGradient(
                Gradient(colors: [.white, GardenPalette.card, Color(white: 0.74)]),
                startPoint: CGPoint(x: 11, y: 11), endPoint: CGPoint(x: 24, y: 24)))

            var arrow = Path()
            arrow.move(to: CGPoint(x: 41, y: 24))
            arrow.addQuadCurve(to: CGPoint(x: 25, y: 38), control: CGPoint(x: 40, y: 38))
            arrow.addLine(to: CGPoint(x: 30, y: 33))
            arrow.move(to: CGPoint(x: 25, y: 38))
            arrow.addLine(to: CGPoint(x: 31, y: 42))
            context.stroke(arrow, with: .color(GardenPalette.ink.opacity(0.76)),
                           style: StrokeStyle(lineWidth: 1.7, lineCap: .round, lineJoin: .round))
        }
        .frame(width: 48, height: 48)
        .scaleEffect(animated && lifted ? 1 : 0.76, anchor: .bottomTrailing)
        .frame(width: 56, height: 56, alignment: .bottomTrailing)
        .allowsHitTesting(false)
        .accessibilityHidden(true)
        .task(id: animated) {
            lifted = false
            guard animated else { return }
            do {
                try await Task.sleep(for: .seconds(0.45))
                while !Task.isCancelled {
                    withAnimation(.easeOut(duration: 0.38)) { lifted = true }
                    try await Task.sleep(for: .seconds(0.65))
                    withAnimation(.easeInOut(duration: 0.5)) { lifted = false }
                    try await Task.sleep(for: .seconds(2.35))
                }
            } catch { /* SwiftUI cancels this pulse when the page leaves the screen. */ }
        }
    }
}

/// Print a white paper margin and a fine cut line from the finished artwork.
struct StickerCutLine: ViewModifier {
    func body(content: Content) -> some View {
        content.background {
            GeometryReader { bounds in
                Canvas { context, size in
                    guard let art = context.resolveSymbol(id: 0) else { return }
                    let center = CGPoint(x: size.width / 2, y: size.height / 2)
                    func printSilhouette(radius: CGFloat, ink: Color) {
                        var layer = context
                        layer.addFilter(.alphaThreshold(min: 0.09, color: ink))
                        layer.addFilter(.blur(radius: radius))
                        layer.draw(art, at: center)
                    }
                    printSilhouette(radius: 3.5, ink: Color(white: 0.55))
                    printSilhouette(radius: 2.55, ink: .white)
                } symbols: {
                    content.frame(width: bounds.size.width, height: bounds.size.height)
                    .tag(0)
                }
                .padding(-8)
            }
            .allowsHitTesting(false)
            .accessibilityHidden(true)
        }
    }
}

struct ToonNotebook: View {
    let reading: GardenReading
    @Binding var showingStickers: Bool
    let reduceMotion: Bool
    let bookSize: CGSize
    let stickers: [GardenSticker]
    var positions: [String: CGPoint] = [:]
    var printing = false
    var onStickerMove: ((String, CGPoint) -> Void)?
    var onStickerTap: ((GardenSticker) -> Void)?
    @Environment(\.scenePhase) private var scenePhase

    private var paperSize: CGSize {
        let margins = NotebookBinding.paperInsets(width: bookSize.width)
        return CGSize(width: max(1, bookSize.width - margins.leading - margins.trailing),
                      height: max(1, bookSize.height - margins.top - margins.bottom))
    }

    private var note: some View {
        GardenRuledNote(title: reading.identity.title, paragraphs: reading.notebookParagraphs, paperSize: paperSize)
    }

    private var stickerSheet: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Your stickers").font(.custom("Noteworthy-Light", size: 28, relativeTo: .title))
                .lineLimit(1).minimumScaleFactor(0.35)
                .frame(maxHeight: paperSize.height * 0.18, alignment: .topLeading)
                .fixedSize(horizontal: false, vertical: true)
            GeometryReader { paper in
                let slots = GardenStickerLayout.paper(in: paper.size, bookWidth: bookSize.width, items: stickers.map(\.layout))
                ZStack {
                    ForEach(Array(zip(stickers, slots)), id: \.0.id) { sticker, slot in
                        NotebookSticker(sticker: sticker, slot: slot, field: paper.size,
                                        saved: sticker.savedPosition(in: positions, stickers: stickers),
                                        onMove: onStickerMove, onTap: onStickerTap)
                    }
                }
                .frame(width: paper.size.width, height: paper.size.height, alignment: .topLeading)
            }
        }
        .foregroundStyle(GardenPalette.ink)
        .padding(.leading, 38).padding(.trailing, 22).padding(.vertical, 28)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background {
            // A swipe on blank paper turns back. A swipe starting on ink moves only that sticker.
            Color.clear.contentShape(Rectangle())
                .simultaneousGesture(DragGesture(minimumDistance: 18).onEnded { drag in
                    if drag.translation.width >= 40, drag.translation.width > abs(drag.translation.height) {
                        returnToNote()
                    }
                })
        }
    }

    private func returnToNote() {
        withAnimation(reduceMotion ? nil : .easeOut(duration: 0.24)) { showingStickers = false }
    }

    private func sheet(stickerPage: Bool) -> some View {
        ZStack(alignment: .bottomTrailing) {
            Group {
                if stickerPage { stickerSheet } else { note }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            .background(NotebookBinding.paper)
            .accessibilityElement(children: stickerPage ? .contain : .combine)
            .accessibilityAction(named: Text(stickerPage ? "Return to your note" : "Turn to your sticker collection")) {
                if stickerPage { returnToNote() } else { showingStickers = true }
            }

            if !stickerPage && !printing {
                let corner = NotebookTurnCorner(animated: !reduceMotion && scenePhase == .active)
                if reduceMotion {
                    Button { showingStickers = true } label: {
                        corner.contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("Turn to your sticker collection")
                } else {
                    corner
                }
            }
        }
    }

    var body: some View {
        ZStack {
            if printing {
                sheet(stickerPage: showingStickers)
            } else if showingStickers {
                sheet(stickerPage: true)
                    .transition(.asymmetric(insertion: .identity, removal: .move(edge: .trailing)))
                    .zIndex(1)
            } else if reduceMotion {
                sheet(stickerPage: false)
            } else {
                NotebookPageCurl(first: sheet(stickerPage: false), second: sheet(stickerPage: true)) {
                    showingStickers = true
                }
                .transition(.identity)
            }
        }
        .frame(width: paperSize.width, height: paperSize.height)
        .accessibilityIdentifier("garden.notebook.paper")
        .modifier(NotebookBinding(width: bookSize.width))
    }
}

private struct NotebookSticker: View {
    let sticker: GardenSticker
    let slot: GardenStickerLayout.Slot
    let field: CGSize
    let saved: CGPoint?
    let onMove: ((String, CGPoint) -> Void)?
    let onTap: ((GardenSticker) -> Void)?
    @GestureState private var translation = CGSize.zero

    var body: some View {
        let center = slot.paperPosition(in: field, saved: saved, offset: translation)
        sticker.decal(in: slot)
            .frame(minWidth: 44, minHeight: 44)
            .contentShape(Rectangle())
            .highPriorityGesture(
                DragGesture(minimumDistance: 5, coordinateSpace: .global)
                    .updating($translation) { drag, offset, _ in offset = drag.translation }
                    .onEnded { drag in
                        guard field.width > 0, field.height > 0 else { return }
                        let end = slot.paperPosition(in: field, saved: saved, offset: drag.translation)
                        onMove?(sticker.id, CGPoint(x: end.x / field.width, y: end.y / field.height))
                    }
                    .exclusively(before: TapGesture().onEnded { onTap?(sticker) })
            )
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(sticker.spokenLabel)
            .accessibilityAddTraits(.isButton)
            .accessibilityAction { onTap?(sticker) }
            .position(center)
    }
}

struct HeadphoneSticker: View {
    let word: String

    // The approved RGB master has a near-white matte. Key it out once so the
    // notebook can outline the headphones and the genre as a single sticker.
    private static let cutout: Image = {
        guard let original = UIImage(named: "GardenMusicSticker")?.cgImage,
              let context = CGContext(data:nil,width:original.width,height:original.height,
                                      bitsPerComponent:8,bytesPerRow:original.width*4,
                                      space:CGColorSpaceCreateDeviceRGB(),
                                      bitmapInfo:CGImageAlphaInfo.premultipliedLast.rawValue),
              let data = context.data else { return Image("GardenMusicSticker") }
        context.draw(original,in:CGRect(x:0,y:0,width:original.width,height:original.height))
        let pixels = data.assumingMemoryBound(to:UInt8.self)
        for i in stride(from:0,to:original.width*original.height*4,by:4)
        where min(pixels[i],pixels[i+1],pixels[i+2]) >= 244 {
            pixels[i]=0; pixels[i+1]=0; pixels[i+2]=0; pixels[i+3]=0
        }
        guard let image = context.makeImage() else { return Image("GardenMusicSticker") }
        return Image(decorative: image, scale: 1)
    }()

    var body: some View {
        Self.cutout
            .resizable()
            .aspectRatio(1, contentMode: .fit)
            .background {
                // Join the lettering to the cups on one paper backing.
                GeometryReader { bounds in
                    Capsule()
                        .fill(.white)
                        .frame(width: bounds.size.width * 0.77, height: bounds.size.height * 0.31)
                        .position(x: bounds.size.width * 0.5, y: bounds.size.height * 0.765)
                }
            }
            .overlay {
                Canvas { context, size in
                    let artScale = min(size.width, size.height) / 512
                    // On the 512 px master the pad faces sit at x=117 and x=393.
                    let opening = CGRect(x: 123, y: 304, width: 265, height: 168)
                    let font = UIFont(name: "DINCondensed-Bold", size: 100) ?? .boldSystemFont(ofSize: 100)
                    let rows = GardenMusicSticker.lines(for: word).map { text in
                        let line = CTLineCreateWithAttributedString(NSAttributedString(
                            string: text, attributes: [.font: font, .foregroundColor: UIColor(white: 0.12, alpha: 1)]
                        ))
                        return (line: line, ink: CTLineGetBoundsWithOptions(line, .useGlyphPathBounds))
                    }
                    let widest = rows.map { $0.ink.width }.max() ?? 0
                    let inkHeight = rows.reduce(CGFloat.zero) { $0 + $1.ink.height }
                    guard widest > 0, inkHeight > 0 else { return }
                    // Both rows share the same type size and side margins. Center the ink as one block.
                    let stacked = rows.count == 2
                    let gap: CGFloat = stacked ? 12 : 0
                    let height = stacked ? 196 : opening.height
                    // Long genres use more of the cushion gap. Keep the lettering tall
                    // at notebook size, allowing up to 35% extra height.
                    let fit = opening.width / widest
                    let preferredScale = max(fit, min(1, fit * 1.35))
                    let heightScale = min(preferredScale, (height - gap) / inkHeight)
                    let sideMargin = 15 * min(1, fit)
                    let widthScale = min(heightScale, (opening.width - 2 * sideMargin) / widest)
                    var top = opening.midY - (inkHeight * heightScale + gap) / 2
                    for row in rows {
                        let rowHeight = row.ink.height * heightScale
                        context.withCGContext { canvas in
                            canvas.translateBy(x: size.width / 2 + (opening.midX - 256) * artScale,
                                               y: size.height / 2 + (top + rowHeight / 2 - 256) * artScale)
                            canvas.scaleBy(x: widthScale * artScale, y: -heightScale * artScale)
                            canvas.textMatrix = .identity
                            canvas.textPosition = CGPoint(x: -row.ink.midX, y: -row.ink.midY)
                            CTLineDraw(row.line, canvas)
                        }
                        top += rowHeight + gap
                    }
                }
            }
    }
}
#endif
