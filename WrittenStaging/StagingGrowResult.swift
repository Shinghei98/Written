#if WRITTEN_STAGING && DEBUG
import Foundation

/// One in-memory rehearsal. Keep this report and all edits out of signed-in snapshots.
struct StagingGrowReport {
    private let receipt: String
    private let confirmations: Set<String>
    private let samplePet: Bool
    private let isPersonal: Bool
    private(set) var page: ClaimReviewPage
    private(set) var painting: Data?

    init(confirmed: [String], facts: [String], hasPet: Bool, isPersonal: Bool) throws {
        let receipt = (UUID().uuidString + UUID().uuidString).replacingOccurrences(of: "-", with: "").lowercased()
        self.receipt = receipt
        self.isPersonal = isPersonal
        samplePet = !isPersonal && hasPet
        confirmations = Set(confirmed)
        var seen = Set<String>()
        let lines = (confirmed + facts).filter { !$0.isEmpty && seen.insert($0).inserted }
        let rows = lines.enumerated().map { index, label -> [String: Any] in
            let accepted = confirmed.contains(label)
            var row: [String: Any] = [
                "id": "K" + String(format: "%032d", index), "receipt": receipt, "label": label,
                "reason": accepted ? "You confirmed this during Grow." :
                    (isPersonal ? "From the Data 1 replay." : "From a fictional sample record."),
                "confidence": "supported", "evidence_count": 1, "kind": "experience",
                "question": false, "hidden": false, "added": false, "edited": false
            ]
            if accepted { row["answer"] = "yes" }
            return row
        }
        page = try ClaimReviewPage.decode([["payload": ["ready": true, "unavailable": false, "items": rows]]])
        setCity(true)
    }

    var visible: [ReviewClaim] {
        page.items.filter { !$0.hidden && $0.answer != "no" && $0.answer != "neutral" }
    }

    // A mention, visit or inferred interest alone cannot unlock a stamp. Only
    // use bundled artwork for a single explicit, unambiguous declaration.
    var city: GardenOriginStamp.Edition? {
        let cities = GardenOriginStamp.Edition.bundled.filter { edition in
            visible.contains { item in
                ["I grew up in ", "My hometown is ", "I am from "].contains { prefix in
                    item.label.trimmingCharacters(in: .punctuationCharacters)
                        .caseInsensitiveCompare(prefix + edition.city) == .orderedSame
                }
            }
        }
        return cities.count == 1 ? cities.first : nil
    }

    private var hasPet: Bool {
        samplePet && visible.contains { $0.label == "I have a corgi." && $0.answer == "yes" }
    }

    mutating func setCity(_ enabled: Bool) {
        let selected = enabled ? city : nil
        page.originCity = selected?.city
        page.originCountry = selected?.country
        page.originSource = selected == nil ? .cleared : .user
    }

    func evidence(for item: ReviewClaim) throws -> [ClaimEvidence] {
        guard page.items.contains(item) else { throw ClaimReviewError.changed }
        let answer = confirmations.contains(item.label)
        return [ClaimEvidence(id: item.id, source: isPersonal ? "Data 1" : "Grow demo", action: answer ? "Confirmed card" : "Replay record",
                              date: "", context: item.label)]
    }

    mutating func save(_ edit: ClaimReviewEdit) throws {
        guard edit.receipt == receipt, let index = page.items.firstIndex(where: { $0.id == edit.id }),
              edit.value.isEmpty else { throw ClaimReviewError.changed }
        let item = page.items[index]
        var answer = item.answer
        var hidden = item.hidden
        switch edit.operation {
        case "yes", "no", "neutral": answer = edit.operation
        case "reset": answer = confirmations.contains(item.label) ? "yes" : nil
        case "hide": hidden = true
        case "restore": hidden = false
        default: throw ClaimReviewError.invalidResponse
        }
        var row: [String: Any] = [
            "id": item.id, "label": item.label, "receipt": receipt, "reason": item.reason,
            "confidence": item.confidence, "evidence_count": item.evidenceCount, "kind": item.kind,
            "question": false, "hidden": hidden, "added": false,
            "edited": answer != (confirmations.contains(item.label) ? "yes" : nil)
        ]
        row["answer"] = answer
        let replacement = try JSONDecoder().decode(ReviewClaim.self, from: JSONSerialization.data(withJSONObject: row))
        var items = page.items
        items[index] = replacement
        let previousCity = page.originCity
        page = ClaimReviewPage(ready: true, unavailable: false, items: items)
        setCity(previousCity != nil && city?.city == previousCity)
        if !hasPet { removePainting() }
    }

    mutating func paint(_ png: Data) throws {
        guard hasPet, GardenStickerPNG.decode(png.base64EncodedString(), width: 512, height: 512) != nil
        else { throw StageError.fixture }
        painting = png
    }

    mutating func removePainting() { painting = nil }

    var snapshot: StagingClient.Snapshot {
        let art = GardenOriginStamp.confirmed(on: page).flatMap { GardenOriginArtwork(stamp: $0, page: page) }
        let pet = hasPet ? GardenPetSticker(scope: receipt, state: painting == nil ? .available : .ready,
                                           basis: painting == nil ? nil : .description, png: painting) : nil
        return StagingClient.Snapshot(page: page, receipt: receipt, pet: pet, origin: art)
    }
}

#if os(iOS)
import SwiftUI

struct StagingGrowResult: View {
    let confirmed: [String]
    let facts: [String]
    let hasPet: Bool
    let isPersonal: Bool
    let onFinish: () -> Void
    @State private var report: StagingGrowReport?
    @State private var film: GardenFilmPhase = .introduction
    @State private var stickersOpen = false
    @State private var lid: [String: CGPoint] = [:]
    @State private var paper: [String: CGPoint] = [:]
    @State private var memories = false
    @State private var confirmPet = false
    @State private var confirmRemoval = false
    @State private var missingArt = false
    @State private var failed = false

    var body: some View {
        Group {
            if let current = report {
                if memories {
                    memoryList(current)
                } else if isPersonal {
                    personalCard(current)
                } else {
                    StagingNotebook(snapshot: current.snapshot, canEditCity: true, film: $film,
                        stickersOpen: $stickersOpen, lid: $lid, paper: $paper, memories: { memories = true },
                        paint: { confirmPet = true }, removePet: { confirmRemoval = true },
                        refresh: { report = current })
                }
            } else if failed {
                VStack {
                    Text("Couldn’t open the sample notebook.")
                    Button("Finish demo", action: onFinish)
                }
            } else {
                ProgressView("Opening your notebook…")
            }
        }
        .background(GardenPalette.parchment.ignoresSafeArea())
        .tint(GardenPalette.ink)
        .preferredColorScheme(.light)
        .task {
            guard report == nil else { return }
            do { report = try StagingGrowReport(confirmed: confirmed, facts: facts, hasPet: hasPet,
                                                isPersonal: isPersonal) }
            catch { failed = true }
        }
        .confirmationDialog("Paint this pet?", isPresented: $confirmPet, titleVisibility: .visible) {
            Button("Use the sample corgi") { paint() }
        } message: {
            Text("Written will use a watercolor stored on this phone. No photo or description is sent.")
        }
        .confirmationDialog("Remove this painting?", isPresented: $confirmRemoval, titleVisibility: .visible) {
            Button("Remove painting", role: .destructive) { report?.removePainting() }
        }
        .alert("The sample painting couldn’t be opened.", isPresented: $missingArt) { Button("OK") {} }
    }

    // The normal sample notebook supplies a travel story even if nothing in
    // the answers supports it. A personal replay must never inherit it.
    private func personalCard(_ current: StagingGrowReport) -> some View {
        let answers = current.visible.filter { $0.answer == "yes" }
        return ScrollView {
            VStack(spacing: 20) {
                Text("Data 1 · Offline replay").font(.subheadline).foregroundStyle(GardenPalette.muted)
                VStack(spacing: 18) {
                    if let art = current.snapshot.origin {
                        GardenPostageStamp(stamp: art.stamp, artwork: art)
                            .frame(width: 90, height: 135).rotationEffect(.degrees(-5))
                    } else {
                        Image(systemName: "leaf").font(.largeTitle).accessibilityHidden(true)
                    }
                    Text("Your profile").font(BrandFont.title(32).bold())
                    if answers.isEmpty {
                        Text("No cards confirmed yet. See your saved records in Memories.")
                    } else {
                        ForEach(answers.prefix(4)) { item in
                            Text(verbatim: item.displayLabel).font(BrandFont.body(18))
                        }
                    }
                    Text("With love,\nWritten").font(BrandFont.title(20)).padding(.top, 6)
                }
                .multilineTextAlignment(.center).padding(24).frame(maxWidth: .infinity)
                .background(GardenPalette.card, in: RoundedRectangle(cornerRadius: 24))
                Button("Go to Memories") { memories = true }
                    .buttonStyle(.borderedProminent).controlSize(.large)
                Button("Finish replay", action: onFinish).frame(minHeight: 44)
            }
            .padding(24).frame(maxWidth: 480).frame(maxWidth: .infinity)
        }
        .foregroundStyle(GardenPalette.ink)
        .privacySensitive()
    }

    private func paint() {
        do {
            guard let url = Bundle.main.url(forResource: "sample-corgi", withExtension: "bin")
            else { throw StageError.fixture }
            try report?.paint(Data(contentsOf: url))
        } catch { missingArt = true }
    }

    private func memoryList(_ current: StagingGrowReport) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                HStack {
                    Text("Memories").font(BrandFont.title(32)).bold()
                    Spacer()
                    Button("Finish demo", action: onFinish).frame(minHeight: 44)
                }
                Text(isPersonal ? "Data 1 records and your confirmations. Edits stay on this screen until you finish the replay."
                                : "Your sample connections and confirmed cards appear here. Edits last until you finish the demo.")
                    .font(.subheadline).foregroundStyle(GardenPalette.muted)
                Button(isPersonal ? "View profile card" : "Open sticker notebook") {
                    stickersOpen = true
                    memories = false
                }
                .buttonStyle(.borderedProminent).controlSize(.large)
                if let edition = current.city {
                    Toggle(isOn: Binding(get: { report?.page.originCity != nil }, set: { report?.setCity($0) })) {
                        Label(edition.city, systemImage: "house.fill").font(.headline)
                        Text("Show hometown stamp").font(.caption)
                    }
                    .memoryCard()
                }
                ClaimCards(page: current.page, evidence: { try current.evidence(for: $0) }, save: { edit in
                    guard report != nil else { throw ClaimReviewError.changed }
                    try report?.save(edit)
                }, refresh: {})
            }
            .padding(20).frame(maxWidth: 580, alignment: .leading)
        }
        .foregroundStyle(GardenPalette.ink)
        .scrollDismissesKeyboard(.interactively)
    }
}
#endif
#endif
