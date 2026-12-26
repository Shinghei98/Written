#if WRITTEN_STAGING
import SwiftUI

/// The only editable Biographics field in the synthetic run is its sample city.
/// Display changes from the refreshed report, never from an optimistic local edit.
struct StagingMemories: View {
    let page: ClaimReviewPage
    let artLive: Bool
    let canEditCity: Bool
    let evidence: (ReviewClaim) async throws -> [ClaimEvidence]
    let save: (ClaimReviewEdit) async throws -> Void
    let refresh: () -> Void
    let hometown: (Bool) -> Void

    @State private var editingCity = false

    private var hasCity: Bool {
        page.originSource == .user && page.originCity == "St. Louis" && page.originCountry == "US"
    }

    var body: some View {
        VStack(spacing: 14) {
            VStack(alignment: .leading, spacing: 12) {
                Label("BIOGRAPHICS", systemImage: "person")
                    .font(.system(size: 13, weight: .semibold)).kerning(0.8)
                    .foregroundStyle(GardenPalette.muted)
                    .accessibilityAddTraits(.isHeader)
                Divider().overlay(GardenPalette.ink.opacity(0.08))
                Button { editingCity = true } label: {
                    HStack(spacing: 12) {
                        Image(systemName: "house.fill")
                            .foregroundStyle(GardenPalette.gold.opacity(hasCity ? 1 : 0.5))
                            .frame(width: 24)
                        ViewThatFits(in: .horizontal) {
                            HStack(spacing: 12) {
                                Text("Hometown")
                                Spacer(minLength: 0)
                                cityLabel.fixedSize()
                            }
                            VStack(alignment: .leading, spacing: 3) {
                                Text("Hometown")
                                cityLabel
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)
                        }
                        if canEditCity {
                            Image(systemName: "chevron.right")
                                .font(.system(size: 12, weight: .semibold))
                                .foregroundStyle(GardenPalette.muted.opacity(0.6))
                        }
                    }
                    .font(.system(size: 16))
                    .frame(minHeight: 44)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .disabled(!canEditCity)
                .accessibilityIdentifier("memories.hometown")
                .confirmationDialog("Sample hometown", isPresented: $editingCity, titleVisibility: .visible) {
                    if hasCity {
                        Button("Clear hometown", role: .destructive) { hometown(false) }
                    } else {
                        Button("Save St. Louis, United States") { hometown(true) }
                    }
                    Button("Cancel", role: .cancel) {}
                } message: {
                    if hasCity {
                        Text("Clearing the city also removes the Origin stamp from this notebook.")
                    } else {
                        Text(artLive
                             ? "Written will send St. Louis, United States to OpenAI to generate a real Origin stamp."
                             : "Saving St. Louis requests a simulated Origin stamp for this notebook.")
                    }
                }
            }
            .memoryCard()
            ClaimCards(page: page, evidence: evidence, save: save, refresh: refresh)
        }
        .foregroundStyle(GardenPalette.ink)
        .privacySensitive()
    }

    private var cityLabel: some View {
        Text(hasCity ? "St. Louis, United States" : (canEditCity ? "Add" : "Off for this test"))
            .foregroundStyle(hasCity ? GardenPalette.ink : GardenPalette.muted)
    }
}
#endif
