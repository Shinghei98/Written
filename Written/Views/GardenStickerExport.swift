#if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
#if !WRITTEN_STAGING
import Photos
#endif
import SwiftUI
import UIKit

@MainActor
enum GardenStickerExport {
    static func image(reading: GardenReading, stickers: [GardenSticker], positions: [String: CGPoint],
                      stickerPage: Bool, bookSize: CGSize, typeSize: DynamicTypeSize) -> UIImage? {
        let page = ToonNotebook(reading: reading, showingStickers: .constant(stickerPage), reduceMotion: true,
                                bookSize: bookSize, stickers: stickers, positions: positions, printing: true)
            .padding(8) // Preserve the soft shadow outside the back cover.
            .environment(\.colorScheme, .light)
            .environment(\.dynamicTypeSize, typeSize)
            .environment(\.displayScale, 3)
        let renderer = ImageRenderer(content: page)
        renderer.scale = 3
        guard let image = renderer.uiImage else { return nil }

        let story = Image(uiImage: image).resizable().scaledToFit()
            .frame(width: 344, height: 516)
            .frame(width: 360, height: 640, alignment: .center)
            .background(GardenPalette.parchment)
            .environment(\.colorScheme, .light)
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
                .accessibilityLabel("Your notebook page in a vertical Story")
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
