#if WRITTEN_CAMPUS_STUDENT
import Photos
import PhotosUI
import SwiftUI

struct CampusPhotoSheet: View {
    @Environment(\.dismiss) private var dismiss
    let owner: String
    @ObservedObject var viewModel: DistillViewModel
    @State private var picks = [PhotosPickerItem]()

    private var selection: CampusPhotos? {
        let ids = picks.compactMap(\.itemIdentifier)
        return ids.count == picks.count ? CampusPhotos(ids) : nil
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 18) {
                Text("Choose photos for Written").font(.title2.bold()).accessibilityAddTraits(.isHeader)
                Text("Photos are optional. Select up to \(CampusPhotos.limit) still images. Only the photos you choose here will be uploaded, even if you give Written full access.")
                Text("Tap Upload to save smaller JPEG copies in your Supabase account storage in the United States, up to 1 MB each. These may include dates, favorite status, image size and type.")
                Text("For photos with location data, Written can use Apple’s map and location services to save a neighborhood, nearby places and distances.")
                Text("You’ll review AI analysis separately. It leaves out unfinished uploads. Choosing new photos won’t remove earlier copies. Use Disconnect all to start removing your imports.")
                PhotosPicker(selection: $picks, maxSelectionCount: CampusPhotos.limit,
                             matching: .images, photoLibrary: .shared()) {
                    Label(picks.isEmpty ? "Choose photos" : "Edit selection", systemImage: "photo.on.rectangle")
                }
                .frame(minHeight: 44)
                if !picks.isEmpty {
                    if let selection {
                        Button(picks.count == 1 ? "Upload 1 photo" : "Upload \(picks.count) photos") {
                            viewModel.connectCampusPhotos(selection, owner: owner)
                            dismiss()
                        }
                        .buttonStyle(PressShrinkButtonStyle(fill: GardenPalette.ink, foreground: GardenPalette.card))
                        .accessibilityIdentifier("campus.photos.confirm")
                    } else {
                        Text("Some photos are unavailable. Choose again to continue.").font(.subheadline)
                    }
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
}
#endif
