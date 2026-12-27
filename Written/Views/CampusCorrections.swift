#if WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS
import SwiftUI

/// Opening the sheet is the only way to load this private list.
struct CampusCorrectionsButton: View {
    let owner: String
    @State private var presented = false

    var body: some View {
        Button { presented = true } label: {
            Label("Corrections", systemImage: "checklist")
                .font(.subheadline.weight(.medium))
                .foregroundStyle(GardenPalette.ink)
                .frame(minHeight: 44)
        }
        .accessibilityIdentifier("campus.corrections")
        .sheet(isPresented: $presented) { CampusCorrectionsSheet(owner: owner) }
    }
}

private struct CampusCorrectionsSheet: View {
    let owner: String
    @ObservedObject private var auth = SupabaseAuth.shared
    @Environment(\.dismiss) private var dismiss
    @State private var items = [CampusCorrection]()
    @State private var selection: CampusCorrection?
    @State private var removing: CampusCorrection?
    @State private var revision = UUID()
    @State private var busy = true
    @State private var failed = false

    private var current: Bool { auth.userID == owner && AccountScope.current == owner }

    var body: some View {
        NavigationStack {
            List {
                if current {
                    Text("Statements you marked False are private. Written uses these corrections when building future profiles.")
                        .foregroundStyle(GardenPalette.softInk)
                    if busy {
                        ProgressView("Checking corrections…")
                    } else if failed {
                        Text("Couldn’t confirm your corrections. Check your connection and try again.")
                    } else if items.isEmpty {
                        Text("No saved corrections.")
                    } else {
                        ForEach(items) { item in
                            VStack(alignment: .leading, spacing: 6) {
                                Text(item.sourceLabel).font(.caption.bold()).foregroundStyle(GardenPalette.softInk)
                                Text(verbatim: item.question).privacySensitive()
                                Button("Remove correction", role: .destructive) { selection = item }
                                    .buttonStyle(.borderless)
                                    .frame(minHeight: 44)
                                    .accessibilityIdentifier("campus.corrections.remove")
                            }
                        }
                    }
                }
            }
            .scrollContentBackground(.hidden)
            .background(GardenPalette.parchment)
            .navigationTitle("Corrections")
            .toolbar {
                ToolbarItem(placement: .navigationBarLeading) {
                    Button("Refresh") { revision = UUID() }.disabled(busy)
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                }
            }
            .confirmationDialog("Remove this correction?", isPresented: Binding(
                get: { current && selection != nil }, set: { if !$0 { selection = nil } }),
                titleVisibility: .visible, presenting: selection) { item in
                Button("Remove", role: .destructive) {
                    guard current, !busy, items.contains(item) else { return }
                    removing = item
                    revision = UUID()
                }
                Button("Cancel", role: .cancel) {}
            } message: { _ in
                Text("This lets Written reconsider the statement in future profiles. Your current profile won’t change.")
            }
        }
        .preferredColorScheme(.light)
        .onChange(of: current) { if !$0 { dismiss() } }
        .task(id: revision) {
            guard current else { dismiss(); return }
            busy = true
            failed = false
            let item = removing
            removing = nil
            do {
                if let item { try await item.retract() }
                let saved = try await CampusCorrection.list(owner: owner)
                guard current, !Task.isCancelled else { return }
                items = saved
            } catch {
                guard current, !Task.isCancelled else { return }
                failed = true
            }
            busy = false
        }
    }
}
#endif
