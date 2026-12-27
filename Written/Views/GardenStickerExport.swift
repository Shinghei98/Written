#if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
#if !WRITTEN_STAGING
import Photos
#endif
import SwiftUI
import UIKit

/// The page is already printed, so scaling the composition cannot reflow
/// handwriting or change dragged sticker positions. The card sits in front.
private struct GardenNotebookStory: View {
    let identity: GardenIdentity
    let page: Image
    let pageSize: CGSize
    static let shadowInset: CGFloat = 8

    var body: some View {
        // Keep the notebook as wide as possible while leaving space for the
        // card and the Story chrome. Only overlap the unprinted top margin.
        let scale = min(344 / pageSize.width, 396 / pageSize.height)
        let width = pageSize.width * scale
        let height = pageSize.height * scale
        let coverWidth = (pageSize.width - 2 * Self.shadowInset) * scale
        let overlap = Self.shadowInset * scale + min(14, coverWidth * 0.04)
        let cardHeight = min(212, 516 - height + overlap)

        ZStack(alignment: .top) {
            page.resizable()
                .frame(width: width, height: height)
                .padding(.top, cardHeight - overlap)
            GardenFront(identity: identity).tilted(height: cardHeight)
        }
        .frame(width: 360, height: 640)
        .background(GardenPalette.parchment)
        .environment(\.colorScheme, .light)
        .environment(\.displayScale, 3)
    }
}

@MainActor
enum GardenStickerExport {
    static func image(reading: GardenReading, stickers: [GardenSticker], positions: [String: CGPoint],
                      stickerPage: Bool, bookSize: CGSize, typeSize: DynamicTypeSize) -> UIImage? {
        let page = ToonNotebook(reading: reading, showingStickers: .constant(stickerPage), reduceMotion: true,
                                bookSize: bookSize, stickers: stickers, positions: positions, printing: true)
            .padding(GardenNotebookStory.shadowInset)
            .environment(\.colorScheme, .light)
            .environment(\.dynamicTypeSize, typeSize)
            .environment(\.displayScale, 3)
        let renderer = ImageRenderer(content: page)
        renderer.scale = 3
        guard let image = renderer.uiImage else { return nil }

        let story = GardenNotebookStory(identity: reading.identity, page: Image(uiImage: image),
                                         pageSize: image.size)
        let storyRenderer = ImageRenderer(content: story)
        storyRenderer.scale = 3
        storyRenderer.isOpaque = true
        return storyRenderer.uiImage
    }

    static func openInstagram(_ image: UIImage) async -> Bool {
        guard let appID = Bundle.main.object(forInfoDictionaryKey: "FacebookAppID") as? String,
              !appID.isEmpty, appID.utf8.allSatisfy({ (48...57).contains($0) }),
              let url = URL(string: "instagram-stories://share?source_application=\(appID)"),
              UIApplication.shared.canOpenURL(url),
              let data = image.pngData() else {
            return false
        }
        UIPasteboard.general.setItems([["com.instagram.sharedSticker.backgroundImage": data]],
                                      options: [.localOnly: true, .expirationDate: Date().addingTimeInterval(300)])
        return await UIApplication.shared.open(url)
    }
}

#if !WRITTEN_STAGING
struct GardenInstagramStorySheet: View {
    let image: UIImage
    @State private var saving = false
    @State private var saved = false
    @State private var message: String?
    @State private var sharing = false

    var body: some View {
        VStack(spacing: 12) {
            Text("Instagram Story").font(.custom("Noteworthy-Bold", size: 26))
            Image(uiImage: image).resizable().scaledToFit()
                .accessibilityLabel("Your tilted character card above the selected notebook page")
            Text(message ?? "Save the image, then choose it when you create a Story in Instagram.")
                .font(.subheadline).multilineTextAlignment(.center)
            Button(saved ? "Saved to Photos" : "Save Story image") {
                Task { await save() }
            }
            .buttonStyle(PressShrinkButtonStyle(fill: GardenPalette.ink, foreground: GardenPalette.card))
            .disabled(saving || saved)
            Button("More sharing options") { sharing = true }
                .frame(minHeight: 44)
        }
        .padding(20)
        .foregroundStyle(GardenPalette.ink)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(GardenPalette.parchment)
        .presentationDragIndicator(.visible)
        .sheet(isPresented: $sharing) { GardenStickerShare(image: image) }
    }

    @MainActor private func save() async {
        guard !saving, !saved else { return }
        saving = true
        defer { saving = false }
        let status = await PHPhotoLibrary.requestAuthorization(for: .addOnly)
        guard status == .authorized || status == .limited else {
            message = "Written couldn’t save to Photos. You can still share the image using More sharing options."
            return
        }
        do {
            try await PHPhotoLibrary.shared().performChanges {
                PHAssetChangeRequest.creationRequestForAsset(from: image)
            }
            saved = true
            message = "Open Instagram and choose this image for your Story."
        } catch {
            message = "Couldn’t save this image. Try again or use More sharing options."
        }
    }
}
#endif
#endif
