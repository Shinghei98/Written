#if WRITTEN_CAMPUS_STUDENT
import Photos
import PhotosUI
import SwiftUI
import UIKit

struct CampusPhotoSheet: View {
    @Environment(\.dismiss) private var dismiss
    let owner: String
    @ObservedObject var viewModel: DistillViewModel
    @State private var picks = [PhotosPickerItem]()
    #if WRITTEN_CAMPUS_ANCHORS
    @State private var draw: CampusPhotos.Draw?
    @State private var drawing = false
    @State private var includeMore = false
    @State private var drawError: String?
    #endif

    private var selection: CampusPhotos? {
        let ids = picks.compactMap(\.itemIdentifier)
        return ids.count == picks.count ? CampusPhotos(ids) : nil
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                Text("Choose photos for Written").font(.title2.bold()).accessibilityAddTraits(.isHeader)
                #if WRITTEN_CAMPUS_ANCHORS
                Text("Get a random sample of up to \(CampusPhotoPass.limit) photos from all dates, or choose up to \(CampusPhotos.limit) yourself. Written can only see photos you allow. Hidden photos are excluded.")
                #else
                Text("Photos are optional. Select up to \(CampusPhotos.limit) still images. Only the photos you choose here will be uploaded, even if you give Written full access.")
                #endif
                #if WRITTEN_CAMPUS_ANCHORS
                Text("Tap Upload to save smaller JPEG copies in your Supabase account storage in the United States, up to 400 KB each. These may include dates, favorite status, image size and type.")
                #else
                Text("Tap Upload to save smaller JPEG copies in your Supabase account storage in the United States, up to 1 MB each. These may include dates, favorite status, image size and type.")
                #endif
                Text("For photos with location data, Written can use Apple’s map and location services to save a neighborhood, nearby places and distances.")
                #if WRITTEN_CAMPUS_ANCHORS
                Text("You’ll approve AI separately. Quick questions can use image labels during upload. Your full profile uses photos uploaded by the time you approve it. Use Disconnect all to start removing imports, including earlier selections.")
                randomSelection
                #else
                Text("You’ll review AI analysis separately. It leaves out unfinished uploads. Choosing new photos won’t remove earlier copies. Use Disconnect all to start removing your imports.")
                #endif
                if manualSelectionVisible {
                    manualPicker
                }
                Button("Not now") { dismiss() }
                    .frame(maxWidth: .infinity, minHeight: 44)
            }
            .padding(24)
            .foregroundStyle(GardenPalette.ink)
        }
        .background(GardenPalette.card.ignoresSafeArea())
        .presentationDragIndicator(.visible)
    }

    private var manualSelectionVisible: Bool {
        #if WRITTEN_CAMPUS_ANCHORS
        draw == nil && !drawing
        #else
        true
        #endif
    }

    @ViewBuilder private var manualPicker: some View {
        PhotosPicker(selection: $picks, maxSelectionCount: CampusPhotos.limit,
                     matching: .images, photoLibrary: .shared()) {
            Label(picks.isEmpty ? "Choose photos" : "Edit selection", systemImage: "photo.on.rectangle")
        }
        .frame(minHeight: 44)
        if !picks.isEmpty {
            if let selection {
                Button(picks.count == 1 ? "Upload 1 photo" : "Upload \(picks.count) photos") {
                    #if WRITTEN_CAMPUS_ANCHORS
                    guard let selection = CampusPhotos(selection.identifiers.shuffled()) else { return }
                    #endif
                    viewModel.connectCampusPhotos(selection, owner: owner)
                    dismiss()
                }
                .buttonStyle(PressShrinkButtonStyle(fill: GardenPalette.ink, foreground: GardenPalette.card))
                .accessibilityIdentifier("campus.photos.confirm")
            } else {
                Text("Some photos are unavailable. Choose again to continue.").font(.subheadline)
            }
        }
    }

    #if WRITTEN_CAMPUS_ANCHORS
    @ViewBuilder private var randomSelection: some View {
        if let draw {
            let n = draw.sample.identifiers.count
            let approved = includeMore ? (draw.extended ?? draw.sample) : draw.sample
            Text("\(n) chosen at random from \(draw.available) accessible photos").font(.headline)
            DisclosureGroup("Preview sample") {
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 64))], spacing: 6) {
                    ForEach(draw.sample.identifiers, id: \.self) { id in
                        SampleThumbnail(identifier: id, owner: owner)
                    }
                }
            }
            if let extended = draw.extended {
                if extended.identifiers.count < draw.available {
                    Text("The full review can include up to \(CampusPhotos.backgroundLimit) photos. They’re chosen at random across all dates.")
                        .font(.footnote)
                }
                Toggle("Also upload \(extended.identifiers.count - n) more photos in the background", isOn: $includeMore)
                    .accessibilityIdentifier("campus.photos.includeMore")
                if includeMore {
                    Text("The sample uploads first. Large uploads can use significant data and may pause until you reopen Written.")
                        .font(.footnote)
                }
            }
            let count = approved.identifiers.count
            Button(count == 1 ? "Upload 1 photo" : "Upload \(count) photos") {
                guard AccountScope.current == owner else { return }
                viewModel.connectCampusPhotos(approved, owner: owner)
                dismiss()
            }
            .buttonStyle(PressShrinkButtonStyle(fill: GardenPalette.ink, foreground: GardenPalette.card))
            .accessibilityIdentifier("campus.photos.uploadSample")
            Button("Choose photos myself") { self.draw = nil; includeMore = false }
                .frame(minHeight: 44)
        } else if drawing {
            ProgressView("Choosing your sample…").task { await prepareDraw() }
        } else {
            if let drawError { Text(drawError).font(.subheadline) }
            Button("Find a random sample") { includeMore = false; drawError = nil; drawing = true }
                .buttonStyle(PressShrinkButtonStyle(fill: GardenPalette.ink, foreground: GardenPalette.card))
                .accessibilityIdentifier("campus.photos.random")
        }
    }

    @MainActor private func prepareDraw() async {
        defer { drawing = false }
        do {
            guard AccountScope.current == owner else { return }
            try await CampusEnrollment.requireActiveRoute(owner: owner)
            guard !Task.isCancelled, AccountScope.current == owner else { return }
            let selection = try await Self.randomDraw()
            guard !Task.isCancelled, AccountScope.current == owner else { return }
            draw = selection
        } catch {
            if !Task.isCancelled { drawError = error.localizedDescription }
        }
    }

    /// This reads identifiers only. Never truncate a date-ordered fetch
    /// before shuffling, even for libraries above the full-review limit.
    nonisolated private static func randomDraw() async throws -> CampusPhotos.Draw {
        let permission = await PHPhotoLibrary.requestAuthorization(for: .readWrite)
        guard permission == .authorized || permission == .limited else { throw PhotosDistiller.PhotosError.denied }
        let options = PhotosDistiller.visibleOptions()
        options.includeAllBurstAssets = true
        let images = PHAsset.fetchAssets(with: .image, options: options)
        var ids = [String]()
        ids.reserveCapacity(images.count)
        for index in 0..<images.count {
            try Task.checkCancellation()
            let asset = images.object(at: index)
            if !asset.isHidden { ids.append(asset.localIdentifier) }
        }
        var rng = SystemRandomNumberGenerator()
        guard let draw = CampusPhotos.Draw(ids, using: &rng) else { throw PhotosDistiller.PhotosError.empty }
        return draw
    }

    private struct SampleThumbnail: View {
        let identifier: String
        let owner: String
        @State private var thumbnail: UIImage?

        var body: some View {
            Color.secondary.opacity(0.08).aspectRatio(1, contentMode: .fit)
                .overlay {
                    if let thumbnail {
                        Image(uiImage: thumbnail).resizable().scaledToFill()
                    } else {
                        Image(systemName: "photo")
                    }
                }
                .clipped()
                .task(id: identifier) {
                    guard AccountScope.current == owner,
                          let asset = PhotosDistiller.visibleAssets([identifier]).first else { return }
                    let image = await PhotoImageRequest.image(asset, edge: 160, mode: .aspectFill)
                    guard !Task.isCancelled, AccountScope.current == owner, PhotosDistiller.stillVisible(asset) else { return }
                    thumbnail = image
                }
                .onDisappear { thumbnail = nil }
        }
    }
    #endif
}
#endif
