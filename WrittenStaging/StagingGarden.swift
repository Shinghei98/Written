#if WRITTEN_STAGING
import SwiftUI

/// Keep one plant mounted while the server moves from accepted to published.
/// The synthetic source set has no connectable personal accounts.
struct StagingGarden: View {
    let submitted: Bool
    let progress: StagingClient.Progress?
    let ready: Bool
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private var phase: StoryPhase? {
        progress.flatMap { StoryPhase(rawValue: $0.phase) }
    }

    private var caption: String {
        switch phase {
        case .gathering: return "Gathering stories"
        case .reading: return "Reading stories"
        case .understanding: return "Understanding stories"
        case .consolidating: return "Consolidating stories"
        case nil: return "Waiting for your sample"
        }
    }

    var body: some View {
        VStack(spacing: 12) {
            RoseGarden(skeleton: TreeSkeleton(branches: [], leaves: [], maxDepth: 1, illustrated: .sapling),
                       growth: 1, stage: ready ? .bloom : (submitted ? .bud : .sapling), topGap: 12)
                .aspectRatio(1, contentMode: .fit)
                .frame(maxWidth: 390)
                // The production sapling grows above its square into Grow's
                // title area. Reserve the staging header for session details.
                .scaleEffect(submitted ? 1 : 0.78, anchor: .bottom)
                .animation(reduceMotion ? nil : .easeInOut(duration: RoseGarden.approach), value: submitted)
                .padding(.top, 14)
                .accessibilityHidden(!submitted)
            if ready {
                Text("Your rose has bloomed").font(BrandFont.title(26)).bold()
            } else if submitted {
                HStack(spacing: 12) {
                    ProgressView()
                    Text(caption).font(BrandFont.title(22)).bold()
                }
                if let phase, progress?.completed == false {
                    GrowProgressSubtitle(subtitle: phase.subtitle)
                        .font(.subheadline)
                        .foregroundStyle(.secondary)
                }
            } else {
                Text("Grow a sample garden").font(BrandFont.title(26)).bold()
                Text("Meet a chess player with a red corgi. Only a sample manifest and a checkerboard image leave this phone.")
                    .foregroundStyle(.secondary).font(.subheadline)
            }
        }
        .multilineTextAlignment(.center)
        .frame(maxWidth: .infinity)
    }
}

/// The same movie, card, page turn, artwork collection and drag surfaces as Written.
/// Layouts last for this admission only. No export, checkout or shared defaults.
struct StagingNotebook: View {
    let snapshot: StagingClient.Snapshot
    let canEditCity: Bool
    @Binding var film: GardenFilmPhase
    @Binding var stickersOpen: Bool
    @Binding var lid: [String: CGPoint]
    @Binding var paper: [String: CGPoint]
    let memories: () -> Void
    let paint: () -> Void
    let removePet: () -> Void
    let refresh: () -> Void
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var scene
    @Environment(\.dynamicTypeSize) private var type

    @ScaledMetric(relativeTo: .subheadline) private var statusHeight: CGFloat = 88

    var body: some View {
        let book = snapshot.notebook(stickersVisible: stickersOpen && scene == .active)
        if film != .finished && !reduceMotion {
            ZStack(alignment: .bottomTrailing) {
                Color.black.ignoresSafeArea()
                GardenFilm(phase: film, front: GardenFront(identity: book.identity),
                           onReveal: reveal, onFinish: finish, onFailure: finish)
                    .ignoresSafeArea()
                if film == .introduction {
                    Button("Skip", action: reveal)
                        .padding(.horizontal, 20).frame(minHeight: 44)
                        .foregroundStyle(.white).background(.black.opacity(0.5), in: Capsule())
                        .padding().accessibilityIdentifier("garden.card.skip")
                }
            }
        } else {
            VStack(spacing: 8) {
                HStack {
                    Button(action: memories) { Label("Memories", systemImage: "book.closed") }
                    Spacer()
                    Button { stickersOpen.toggle() } label: {
                        // Keep the header the same height even when one label wraps.
                        ZStack(alignment: .trailing) {
                            Text("Your stickers").opacity(stickersOpen ? 0 : 1)
                            Text("Read note").opacity(stickersOpen ? 1 : 0)
                        }
                    }
                    .accessibilityLabel(stickersOpen ? "Read note" : "Your stickers")
                    .accessibilityIdentifier("stage.turn")
                }
                .font(.subheadline.weight(.semibold)).frame(minHeight: 44)
                notebook(book)
                Text("STAGING  ·  Synthetic profile").font(.caption2).foregroundStyle(.secondary)
            }
            .padding(.horizontal, 14).padding(.bottom, 4)
            .onAppear { finish() }
        }
    }

    private func reveal() {
        if film == .introduction { film = .opening }
    }

    private func finish() {
        if film != .finished { film = .finished }
    }

    private func notebook(_ reading: GardenReading) -> some View {
        let stickers = GardenSticker.collection(reading)
        return GeometryReader { proxy in
            let geometry = NotebookGeometry(available: proxy.size, accessibility: type.isAccessibilitySize,
                                            controls: .staging(statusHeight: statusHeight))
            let bookSize = geometry.bookSize
            let width = bookSize.width
            let heroHeight = geometry.heroHeight
            VStack(spacing: geometry.gap) {
                ZStack {
                    if stickersOpen {
                        GardenStickerCover(stickers: stickers, positions: lid) { lid = $0 }
                            .id(stickers.map(\.displayID))
                            .frame(width: min(width, heroHeight * 1.5), height: heroHeight)
                    } else {
                        GardenFront(identity: reading.identity)
                            .tilted(height: max(1, heroHeight - 8))
                    }
                }
                .frame(width: width, height: heroHeight)
                .offset(y: stickersOpen ? 0 : 22).zIndex(stickersOpen ? 0 : 1)
                .allowsHitTesting(stickersOpen)
                ToonNotebook(reading: reading, showingStickers: $stickersOpen, reduceMotion: reduceMotion,
                             bookSize: bookSize, stickers: stickers, positions: paper,
                             onStickerMove: { id, point in paper[id] = point })
                    .frame(width: bookSize.width, height: bookSize.height)
                NotebookControlArea(height: geometry.controlHeight) {
                    if stickersOpen {
                        controls
                    } else {
                        Button("View your stickers") { stickersOpen = true }
                            .buttonStyle(.borderedProminent).controlSize(.large)
                    }
                }
            }
        }
    }

    private var controls: some View {
        VStack(spacing: 4) {
            if snapshot.origin?.awaitingPrint == true { Text("Preparing your stamp…") }
            if snapshot.pet?.state == .pending { Text("Painting your sticker…") }
            HStack(spacing: 10) {
                if canEditCity {
                    Button(snapshot.origin == nil ? "Set hometown" : "Edit hometown", action: memories)
                }
                if let pet = snapshot.pet {
                    if pet.state == .available {
                        Button("Paint this pet", action: paint).buttonStyle(.borderedProminent)
                    } else if snapshot.petFailed {
                        Button("Clear request", action: removePet)
                    } else if pet.state != .unavailable {
                        Button(pet.state == .pending ? "Cancel painting" : "Remove painting", action: removePet)
                    }
                }
                Button(action: refresh) { Image(systemName: "arrow.clockwise") }
                    .accessibilityLabel("Refresh")
            }
            .buttonStyle(.bordered).frame(minHeight: 44)
        }
        .font(.subheadline)
    }
}
#endif
