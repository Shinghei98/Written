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
    @State private var uploadForProfile = false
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
                Text("Shuffle photos from all dates you allow, or choose up to \(CampusPhotos.limit) yourself. Hidden photos are excluded.")
                Text("If you approve questions, your iPhone checks as many photos as it can in 30 seconds. Written then uses counts of image labels to suggest questions. This may take a little longer.")
                Text("Connecting saves the photo count to your Supabase account in the United States. You’ll approve AI separately. Use Disconnect all to start removing imports, including earlier selections.")
                    .font(.subheadline)
                randomSelection
                #else
                Text("Photos are optional. Select up to \(CampusPhotos.limit) still images. Only the photos you choose here will be uploaded, even if you give Written full access.")
                Text("Tap Upload to save smaller JPEG copies in your Supabase account storage in the United States, up to 1 MB each. These may include dates, favorite status, image size and type.")
                Text("For photos with location data, Written can use Apple’s map and location services to save a neighborhood, nearby places and distances.")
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

    #if WRITTEN_CAMPUS_ANCHORS
    private var uploadDetails: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Tap Upload to save smaller JPEG copies (up to 400 KB each) in your US Supabase storage. Copies may include dates, favorite status, size and type.")
            Text("For photos with location data, Written can use Apple’s map and location services to save a neighborhood, nearby places and distances.")
            Text("Only photos uploaded by the time you approve your full profile can be included.")
        }
        .font(.subheadline)
    }
    #endif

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
                #if WRITTEN_CAMPUS_ANCHORS
                uploadDetails
                #endif
                Button(picks.count == 1 ? "Upload 1 photo" : "Upload \(picks.count) photos") {
                    guard AccountScope.current == owner else { return }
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
            let count = min(draw.available, CampusPhotos.backgroundLimit)
            let photos = count == 1 ? "1 photo" : "\(count.formatted()) photos"
            Text(draw.available == 1 ? "1 accessible photo" : "\(draw.available.formatted()) accessible photos in random order")
                .font(.headline)
            DisclosureGroup("Preview the start of the shuffle") {
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 64))], spacing: 6) {
                    ForEach(draw.selection.identifiers.prefix(6), id: \.self) { id in
                        SampleThumbnail(identifier: id, owner: owner)
                    }
                }
            }
            Toggle("Also upload \(photos) for my full profile", isOn: $uploadForProfile)
                .accessibilityIdentifier("campus.photos.uploadForProfile")
            if uploadForProfile {
                if count < draw.available {
                    Text("The full profile can use the first \(photos) in this shuffle. This limit applies only to uploads.")
                        .font(.footnote)
                }
                uploadDetails
                Text("Background uploads can use significant data and may pause until you reopen Written.")
                    .font(.footnote)
            } else {
                Text("You can get questions without uploading any photos.").font(.footnote)
            }
            Button(uploadForProfile ? "Upload \(photos)" : "Connect Photos") {
                guard AccountScope.current == owner else { return }
                let approved = uploadForProfile ? draw.selection.withUploads() : draw.selection
                viewModel.connectCampusPhotos(approved, owner: owner)
                dismiss()
            }
            .buttonStyle(PressShrinkButtonStyle(fill: GardenPalette.ink, foreground: GardenPalette.card))
            .accessibilityIdentifier("campus.photos.confirmShuffle")
            Button("Choose photos myself") { self.draw = nil; uploadForProfile = false }
                .frame(minHeight: 44)
        } else if drawing {
            ProgressView("Shuffling photos…").task { await prepareDraw() }
        } else {
            if let drawError { Text(drawError).font(.subheadline) }
            Button("Shuffle my photos") { uploadForProfile = false; drawError = nil; drawing = true }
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
