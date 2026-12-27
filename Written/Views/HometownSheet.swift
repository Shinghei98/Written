import SwiftUI

/// A hometown needs a city and region for the stamp, never a map pin or GPS fix.
struct HometownSheet: View {
    @ObservedObject var store: HometownStore
    let owner: String
    let onClose: () -> Void

    @State private var city: String
    @State private var country: String
    @State private var selectingCountry = false
    @State private var saveFailure: String?
    @FocusState private var focused: Bool

    init(store: HometownStore, owner: String, onClose: @escaping () -> Void) {
        self.store = store
        self.owner = owner
        self.onClose = onClose
        _city = State(initialValue: store.value?.place?.city ?? "")
        _country = State(initialValue: store.value?.place?.country ?? "")
    }

    private var place: MemoryHometown.Place? {
        MemoryHometown.Place(city: city, country: country)
    }

    private var blank: Bool { city.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
    private var clearing: Bool { blank && store.value?.place != nil }

    private var subtitle: String {
        if clearing { return "This will stay blank until you add a hometown." }
        #if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
        return "Your hometown sets the city on your Origin stamp."
        #else
        return "Choose the city or town you call home."
        #endif
    }

    var body: some View {
        BiographicsSheet(
            title: "Where’s your hometown?",
            subtitle: subtitle,
            confirmEnabled: !store.saving && (place != nil || clearing),
            confirmTitle: store.saving ? "Saving…" : (clearing ? "Clear hometown" : "Confirm"),
            onConfirm: save,
            onCancel: { if !store.saving { onClose() } }
        ) {
            VStack(spacing: 10) {
                HStack {
                    TextField("City or town", text: $city)
                        .textContentType(.addressCity)
                        .textInputAutocapitalization(.words)
                        .autocorrectionDisabled()
                        .focused($focused)
                        .submitLabel(.done)
                        .accessibilityIdentifier("memories.hometown.city")
                    if !city.isEmpty {
                        Button { city = "" } label: {
                            Image(systemName: "xmark.circle.fill").foregroundStyle(GardenPalette.muted)
                                .frame(width: 32, height: 40)
                        }
                        .accessibilityLabel("Clear city")
                    }
                }
                .padding(.leading, 14).padding(.trailing, 6)
                .frame(minHeight: 46)
                .background(GardenPalette.parchment, in: RoundedRectangle(cornerRadius: 12))

                Button {
                    focused = false
                    selectingCountry = true
                } label: {
                    HStack {
                        Text(country.isEmpty ? "Country or region" : (Locale.current.localizedString(forRegionCode: country) ?? country))
                            .foregroundStyle(country.isEmpty ? GardenPalette.muted : GardenPalette.ink)
                            .multilineTextAlignment(.leading)
                        Spacer()
                        Image(systemName: "chevron.down").font(.caption).foregroundStyle(GardenPalette.gold)
                    }
                    .padding(.horizontal, 14).frame(minHeight: 46)
                    .background(GardenPalette.parchment, in: RoundedRectangle(cornerRadius: 12))
                }
                .accessibilityIdentifier("memories.hometown.country")

                if !blank && MemoryHometown.Place.cityName(city) == nil {
                    Text("Enter just the city name, up to 64 characters.")
                        .font(BrandFont.body(13)).foregroundStyle(BirthdayFields.errorRed)
                } else if let saveFailure {
                    Text(saveFailure).font(BrandFont.body(13)).foregroundStyle(BirthdayFields.errorRed)
                }
            }
            .buttonStyle(.plain)
            .font(BrandFont.body(16))
            .foregroundStyle(GardenPalette.ink)
            .multilineTextAlignment(.center)
            .disabled(store.saving)
            .onChange(of: city) { _ in saveFailure = nil }
            .onChange(of: country) { _ in saveFailure = nil }
        }
        .privacySensitive()
        .sheet(isPresented: $selectingCountry) {
            HometownCountries(codes: store.countries, selection: $country)
        }
    }

    private func save() {
        let draft = place
        guard draft != nil || clearing, !store.saving else { return }
        focused = false
        saveFailure = nil
        Task { @MainActor in
            do {
                try await store.save(draft, owner: owner)
                onClose()
            } catch MemoryHometown.ValidationError.invalidCountry, PostgREST.Failure.server(_, "22023", _) {
                saveFailure = "Check the city and country or region."
            } catch {
                saveFailure = "Couldn’t confirm the save. Check your connection and try again."
            }
        }
    }
}

private struct HometownCountries: View {
    @Environment(\.dismiss) private var dismiss
    @Binding var selection: String
    @State private var query = ""
    private let countries: [(code: String, name: String)]

    init(codes: [String], selection: Binding<String>) {
        _selection = selection
        countries = codes.map { (code: $0, name: Locale.current.localizedString(forRegionCode: $0) ?? $0) }
            .sorted { $0.name.localizedStandardCompare($1.name) == .orderedAscending }
    }

    var body: some View {
        NavigationStack {
            List(countries.filter {
                query.isEmpty || $0.name.localizedStandardContains(query) || $0.code.localizedCaseInsensitiveCompare(query) == .orderedSame
            }, id: \.code) { item in
                Button {
                    selection = item.code
                    dismiss()
                } label: {
                    HStack {
                        Text(item.name).foregroundStyle(GardenPalette.ink)
                        Spacer()
                        if selection == item.code { Image(systemName: "checkmark") }
                    }
                    .contentShape(Rectangle())
                }
                .listRowBackground(GardenPalette.card)
            }
            .navigationTitle("Country or region")
            .navigationBarTitleDisplayMode(.inline)
            .searchable(text: $query, placement: .navigationBarDrawer(displayMode: .always))
            .scrollContentBackground(.hidden)
            .background(GardenPalette.parchment)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } } }
        }
        .tint(GardenPalette.gold)
        .privacySensitive()
    }
}
