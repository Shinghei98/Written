#if WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS
import SwiftUI

/// Corrections can predate a profile. Keep their text out of the claim lists
/// and discard it when the owner closes the card or leaves Memories.
struct CampusCorrectionsCard: View {
    let owner: String
    @ObservedObject private var auth = SupabaseAuth.shared
    @State private var expanded = false
    @State private var items: [CampusCorrection]?
    @State private var selection: CampusCorrection?
    @State private var removing: CampusCorrection?
    @State private var revision = UUID()
    @State private var failed = false

    private var current: Bool { auth.userID == owner && AccountScope.current == owner }

    var body: some View {
        if current {
            VStack(alignment: .leading, spacing: 0) {
                MemoryDisclosureButton(title: "Corrections", icon: "checklist",
                                       count: items?.count, expanded: expanded) {
                    expanded.toggle()
                    selection = nil
                    reload()
                }
                .accessibilityIdentifier("campus.corrections")

                if expanded {
                    Divider().overlay(GardenPalette.ink.opacity(0.08))
                    VStack(alignment: .leading, spacing: 0) {
                        content
                    }
                    .padding(.top, 10)
                    .task(id: revision) { [revision] in await refresh(revision) }
                }
            }
            .memoryCard()
            .font(.system(size: 14))
            .foregroundStyle(GardenPalette.ink)
            .tint(GardenPalette.gold)
            .privacySensitive()
            .confirmationDialog("Remove this correction?", isPresented: Binding(
                get: { current && selection != nil }, set: { if !$0 { selection = nil } }),
                titleVisibility: .visible, presenting: selection) { item in
                Button("Remove", role: .destructive) {
                    guard current, expanded, items?.contains(item) == true else { return }
                    reload(removing: item)
                }
                Button("Cancel", role: .cancel) {}
            } message: { _ in
                Text("Written can consider this statement again in future profiles. Your current profile won’t change.")
            }
        }
    }

    @ViewBuilder
    private var content: some View {
        if failed {
            VStack(alignment: .leading, spacing: 6) {
                Text("Couldn’t confirm your corrections. Check your connection and try again.")
                Button("Try again") { reload() }
                    .frame(minHeight: 44)
            }
        } else if let items {
            if items.isEmpty {
                Text("No saved corrections.")
                    .foregroundStyle(GardenPalette.muted)
            } else {
                VStack(alignment: .leading, spacing: 8) {
                    Text("Only you can see what you marked False. Written uses these corrections in future profiles.")
                        .font(.system(size: 13))
                        .foregroundStyle(GardenPalette.muted)
                    ScrollView {
                        LazyVStack(spacing: 0) {
                            ForEach(items) { item in
                                row(item)
                                if item.id != items.last?.id {
                                    Divider().overlay(GardenPalette.ink.opacity(0.06))
                                }
                            }
                        }
                    }
                    .frame(maxHeight: DashboardView.stackHeight)
                    .modifier(NoIdleBounce())
                }
            }
        } else {
            ProgressView("Checking corrections…")
        }
    }

    private func row(_ item: CampusCorrection) -> some View {
        HStack(spacing: 8) {
            VStack(alignment: .leading, spacing: 3) {
                Text(verbatim: item.question)
                    .font(.system(size: 16))
                    .fixedSize(horizontal: false, vertical: true)
                Text(item.sourceLabel)
                    .font(.caption)
                    .foregroundStyle(GardenPalette.muted)
            }
            Spacer(minLength: 0)
            Button { selection = item } label: {
                Text("Undo")
                    .frame(minWidth: 44, minHeight: 44)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Undo correction for \(item.question) from \(item.sourceLabel)")
            .accessibilityIdentifier("campus.corrections.remove")
        }
        .padding(.vertical, 9)
    }

    private func reload(removing item: CampusCorrection? = nil) {
        items = nil
        failed = false
        removing = item
        revision = UUID()
    }

    private func refresh(_ request: UUID) async {
        guard current, expanded, request == revision, !Task.isCancelled else { return }
        let item = removing
        removing = nil
        do {
            if let item { try await item.retract() }
            let saved = try await CampusCorrection.list(owner: owner)
            guard current, expanded, request == revision, !Task.isCancelled else { return }
            items = saved
        } catch {
            guard current, expanded, request == revision, !Task.isCancelled else { return }
            failed = true
        }
    }
}
#endif
