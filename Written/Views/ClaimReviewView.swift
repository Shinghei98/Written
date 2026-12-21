#if WRITTEN_INTERNAL_RECALL
import SwiftUI

/// Memories owns the header, scroll position and bottom clearance. Its other
/// tabs stay mounted, so keep the private rows alive only during this visit.
struct ClaimReviewView: View {
    let owner: String
    let importID: UUID
    let isVisible: Bool
    @ObservedObject private var auth = SupabaseAuth.shared

    var body: some View {
        if isVisible, auth.userID == owner, AccountScope.current == owner {
            ClaimCards(owner: owner, importID: importID).privacySensitive()
        }
    }
}

private struct ClaimSelection: Identifiable {
    let kind: String
    let claim: ReviewClaim?
    var id: String { claim?.id ?? "add-\(kind)" }
}

private extension ReviewClaim {
    var reviewStatus: String {
        if correction != nil { return "Corrected" }
        if added { return "You added" }
        switch answer {
        case "yes": return "True"
        case "no": return "False"
        case "neutral": return "I don’t care"
        default: return "Tentative"
        }
    }
}

private struct ClaimCards: View {
    let owner: String
    let importID: UUID

    @Environment(\.scenePhase) private var scenePhase
    @State private var page: ClaimReviewPage?
    @State private var failed = false
    @State private var generation = 0
    @State private var updating = false
    @State private var selection: ClaimSelection?
    @State private var showHidden = false
    @State private var query = ""
    @FocusState private var searching: Bool

    var body: some View {
        VStack(spacing: 14) {
            if failed {
                Text(updating ? "Saved, but the list couldn’t refresh." : "Couldn’t load your claims.")
                Button("Try again") {
                    failed = false
                    generation += 1
                }
                .frame(minHeight: 44)
            } else if let page {
                if page.unavailable {
                    Text("This earlier analysis only has your saved answers.")
                        .font(.system(size: 13))
                        .foregroundStyle(GardenPalette.muted)
                } else if !page.ready {
                    ProgressView("Written is still checking your sources.")
                }
                cards(page)
                    .disabled(updating)
                    .redacted(reason: updating ? .placeholder : [])
            } else {
                ProgressView("Loading your claims…")
            }
        }
        .font(.system(size: 14))
        .foregroundStyle(GardenPalette.ink)
        .tint(GardenPalette.gold)
        .task(id: scenePhase == .active ? generation : nil) {
            guard scenePhase == .active else { return }
            do {
                while !Task.isCancelled {
                    let result = try await InternalImport.shared.claimReview(owner: owner, importID: importID)
                    try Task.checkCancellation()
                    page = result
                    failed = false
                    updating = false
                    if result.ready || result.unavailable { return }
                    try await Task.sleep(for: .seconds(12))
                }
            } catch {
                guard !Task.isCancelled else { return }
                page = nil
                failed = true
            }
        }
        .onChange(of: scenePhase) { phase in
            if phase == .background {
                showHidden = false
                if selection?.claim?.hidden == true { selection = nil }
            }
        }
        .sheet(item: $selection) { item in
            ClaimSheet(owner: owner, importID: importID, item: item) { operation in
                // The receipt, answer and position all come from the fresh read.
                if operation == "hide" { showHidden = false }
                if operation == "add" { query = "" }
                if operation == "changed" { page = nil }
                updating = operation != "changed"
                failed = false
                generation += 1
            }
        }
    }

    @ViewBuilder
    private func cards(_ page: ClaimReviewPage) -> some View {
        let term = query.trimmingCharacters(in: .whitespacesAndNewlines)
        let hidden = page.items.filter(\.hidden)
        let visible = page.items.filter {
            !$0.hidden && (term.isEmpty || $0.displayLabel.localizedStandardContains(term))
        }
        let groups = Dictionary(grouping: visible, by: \.kind)
        if page.items.count > hidden.count || !query.isEmpty {
            search
            Text(visible.isEmpty ? "No matches in visible claims." : "Tap a claim to see why or make a correction.")
                .font(.system(size: 13))
                .foregroundStyle(GardenPalette.muted)
        } else if page.ready, hidden.isEmpty {
            Text("No claims yet. Add something Written missed.")
        }
        section("Interests", icon: "heart", rows: groups["interest"] ?? [], add: term.isEmpty ? "interest" : nil)
        section("Experiences", icon: "calendar", rows: groups["experience"] ?? [], add: term.isEmpty ? "experience" : nil)
        section("Other", icon: "tag", rows: groups["other"] ?? [])
        section("Your answers", icon: "bubble.left", rows: groups["question"] ?? [])
        if term.isEmpty, !hidden.isEmpty {
            VStack(alignment: .leading, spacing: 0) {
                Button { showHidden.toggle() } label: {
                    HStack {
                        heading("Hidden", icon: "eye.slash", count: hidden.count)
                        Image(systemName: showHidden ? "chevron.up" : "chevron.down")
                    }
                    .frame(minHeight: 44)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityValue(showHidden ? "Expanded" : "Collapsed")
                if showHidden { entries(hidden) }
            }
            .memoryCard()
        }
    }

    private var search: some View {
        HStack(spacing: 8) {
            Image(systemName: "magnifyingglass").foregroundStyle(GardenPalette.muted)
            TextField("Search claims and answers", text: $query)
                .focused($searching)
                .submitLabel(.search)
                .onSubmit { searching = false }
                .autocorrectionDisabled()
                .onChange(of: query) { _ in showHidden = false }
            if !query.isEmpty {
                Button { query = "" } label: {
                    Image(systemName: "xmark.circle.fill")
                        .foregroundStyle(GardenPalette.muted)
                        .frame(width: 44, height: 44)
                }
                .accessibilityLabel("Clear search")
            }
        }
        .font(.system(size: 16))
        .frame(minHeight: 44)
        .padding(.leading, DashboardView.cardInset)
        .background(GardenPalette.card, in: Capsule())
    }

    @ViewBuilder
    private func section(_ title: String, icon: String, rows: [ReviewClaim], add: String? = nil) -> some View {
        if !rows.isEmpty || add != nil {
            VStack(alignment: .leading, spacing: 0) {
                heading(title, icon: icon, count: rows.count)
                    .padding(.bottom, 12)
                    .accessibilityAddTraits(.isHeader)
                if !rows.isEmpty { entries(rows) }
                if let add {
                    Divider().overlay(GardenPalette.ink.opacity(0.08))
                    Button {
                        searching = false
                        selection = ClaimSelection(kind: add, claim: nil)
                    } label: {
                        Image(systemName: "plus.circle")
                            .font(.system(size: 26, weight: .light))
                            .foregroundStyle(GardenPalette.muted)
                            .frame(maxWidth: .infinity, minHeight: 48)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel(add == "interest" ? "Add interest" : "Add experience")
                    .accessibilityIdentifier("claims.add.\(add)")
                }
            }
            .memoryCard()
        }
    }

    private func heading(_ title: String, icon: String, count: Int) -> some View {
        HStack(spacing: 6) {
            Image(systemName: icon).font(.system(size: 12, weight: .medium))
            Text(title.uppercased()).font(.system(size: 13, weight: .semibold)).kerning(0.8)
            Spacer(minLength: 6)
            Text("\(count)").font(.system(size: 13).monospacedDigit())
        }
        .foregroundStyle(GardenPalette.muted)
    }

    @ViewBuilder
    private func entries(_ rows: [ReviewClaim]) -> some View {
        Divider().overlay(GardenPalette.ink.opacity(0.08))
        ScrollView {
            LazyVStack(spacing: 0) {
                ForEach(rows) { row in
                    Button {
                        searching = false
                        selection = ClaimSelection(kind: row.kind, claim: row)
                    } label: {
                        HStack(spacing: 8) {
                            Text(verbatim: row.displayLabel)
                                .font(.system(size: 16))
                                .multilineTextAlignment(.leading)
                                .lineLimit(2)
                            Spacer(minLength: 0)
                            Text(row.reviewStatus)
                                .font(.system(size: 12, weight: .medium))
                                .foregroundStyle(GardenPalette.muted)
                                .layoutPriority(1)
                            Image(systemName: "chevron.right")
                                .font(.system(size: 11, weight: .semibold))
                                .foregroundStyle(GardenPalette.muted)
                        }
                        .padding(.vertical, 9)
                        .frame(minHeight: 44)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .overlay(alignment: .bottom) {
                        if row.id != rows.last?.id {
                            Divider().overlay(GardenPalette.ink.opacity(0.06))
                        }
                    }
                }
            }
        }
        .frame(maxHeight: DashboardView.stackHeight)
        .modifier(NoIdleBounce())
        .scrollDismissesKeyboard(.interactively)
        .id("claims-\(rows.first?.id ?? "")-\(query)")
    }
}

private struct ClaimSheet: View {
    let owner: String
    let importID: UUID
    let item: ClaimSelection
    let refresh: (String) -> Void

    private enum Phase { case idle, saving, saved, failed, changed }
    private struct Edit {
        let id = UUID()
        let operation: String
        let value: String
    }

    @Environment(\.dismiss) private var dismiss
    @State private var phase = Phase.idle
    @State private var edit: Edit?
    @State private var editing = false
    @State private var draft = ""
    @FocusState private var focused: Bool

    private var busy: Bool { phase == .saving || phase == .saved }
    private var value: String { draft.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var title: String {
        switch item.kind {
        case "question": return "Your answer"
        case "interest": return "Interest"
        case "experience": return "Experience"
        default: return "Claim"
        }
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                switch phase {
                case .saving: ProgressView("Saving…")
                case .saved: Label("Saved", systemImage: "checkmark")
                case .failed: Text("Couldn’t confirm the save. Try again.")
                case .idle, .changed:
                    Text(title.uppercased())
                        .font(.system(size: 13, weight: .semibold)).kerning(0.8)
                        .foregroundStyle(GardenPalette.muted)
                }
                Spacer()
                Button { dismiss() } label: {
                    Image(systemName: "xmark")
                        .frame(width: 44, height: 44)
                        .background(GardenPalette.card, in: Circle())
                }
                .accessibilityLabel("Close")
                .disabled(busy)
            }
            .padding(.horizontal, 20)
            .padding(.top, 16)
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    if phase == .changed, item.claim != nil {
                        Text("This claim changed. Reopen it to see the latest version.")
                        Button("Back to claims") { dismiss() }.frame(minHeight: 44)
                    } else if let claim = item.claim, !editing {
                        detail(claim)
                    } else {
                        editor
                    }
                }
                .padding(20)
                .frame(maxWidth: .infinity, alignment: .leading)
                .disabled(busy)
            }
            .scrollDismissesKeyboard(.interactively)
        }
        .buttonStyle(.plain)
        .foregroundStyle(GardenPalette.ink)
        .tint(GardenPalette.gold)
        .background(GardenPalette.parchment.ignoresSafeArea())
        .presentationDetents(item.claim == nil ? [.medium, .large] : [.large])
        .interactiveDismissDisabled(busy)
        .privacySensitive()
        .task(id: busy) {
            if phase == .saving, let edit { await send(edit) }
        }
    }

    @ViewBuilder
    private func detail(_ claim: ReviewClaim) -> some View {
        Text(verbatim: claim.displayLabel)
            .font(BrandFont.title(24).bold())
            .accessibilityAddTraits(.isHeader)
        if !claim.added, claim.correction == nil {
            HStack(spacing: 12) {
                answer("False", operation: "no", selected: claim.answer)
                answer("True", operation: "yes", selected: claim.answer)
            }
            if claim.isQuestion {
                answer("I don’t care", operation: "neutral", selected: claim.answer)
            }
        }
        VStack(alignment: .leading, spacing: 0) {
            if !claim.isQuestion {
                action("Edit wording", icon: "pencil") {
                    draft = claim.displayLabel
                    editing = true
                    phase = .idle
                }
            }
            if claim.edited {
                action(claim.correction == nil ? "Reset answer" : "Undo correction", icon: "arrow.uturn.backward") {
                    submit("reset")
                }
            }
            action(claim.hidden ? "Restore" : "Hide", icon: claim.hidden ? "eye" : "eye.slash") {
                submit(claim.hidden ? "restore" : "hide")
            }
            Text("Hidden claims stay out of learning until restored. Your answers and edits are kept.")
                .font(.system(size: 13))
                .foregroundStyle(GardenPalette.muted)
        }
        .memoryCard()

        if claim.correction != nil {
            Text("Original wording").font(.subheadline.bold())
            Text(verbatim: claim.label)
        }
        if claim.added {
            Text("You added this \(claim.kind).").foregroundStyle(GardenPalette.muted)
        } else {
            ClaimSources(owner: owner, importID: importID, claim: claim) {
                guard !busy else { return }
                phase = .changed
                refresh("changed")
            }
        }
    }

    private func answer(_ title: String, operation: String, selected: String?) -> some View {
        let active = operation == selected
        return Button { submit(operation) } label: {
            HStack {
                if active { Image(systemName: "checkmark") }
                Text(title)
            }
            .font(BrandFont.body(17).bold())
            .foregroundStyle(active ? GardenPalette.card : GardenPalette.ink)
            .frame(maxWidth: .infinity, minHeight: 48)
            .background(active ? GardenPalette.ink : GardenPalette.card, in: Capsule())
        }
        .disabled(active)
        .accessibilityAddTraits(active ? .isSelected : [])
        .accessibilityIdentifier("claims.\(operation)")
    }

    private func action(_ label: String, icon: String, perform: @escaping () -> Void) -> some View {
        Button(action: perform) {
            Label(label, systemImage: icon)
                .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                .contentShape(Rectangle())
        }
    }

    @ViewBuilder
    private var editor: some View {
        let adding = item.claim == nil
        let tooLong = value.unicodeScalars.count > 320
        let invalid = value.unicodeScalars.contains { $0.properties.generalCategory == .control }
        let additionTitle = item.kind == "interest" ? "Add an interest" : "Add an experience"
        Text(adding ? additionTitle : "Edit wording")
            .font(BrandFont.title(23).bold())
        TextField("In your own words", text: $draft, axis: .vertical)
            .lineLimit(2...5)
            .font(BrandFont.body(17))
            .focused($focused)
            .submitLabel(.done)
            .onSubmit { focused = false }
            .padding(14)
            .background(GardenPalette.card, in: RoundedRectangle(cornerRadius: 12))
            .onAppear { focused = true }
        if phase == .changed, value == edit?.value {
            Text("Couldn’t add this. It may already be in your list.").font(.footnote)
        } else if tooLong || invalid {
            Text(tooLong ? "Use up to 320 characters." : "Use a single line without tabs.")
                .font(.footnote)
        } else if item.claim?.answer != nil {
            Text("Your wording will replace your answer to the original claim.")
                .font(.footnote)
        }
        let disabled = value.isEmpty || tooLong || invalid || value == item.claim?.displayLabel
        Button("Save") { submit(adding ? "add" : "correct", value: value) }
            .buttonStyle(PressShrinkButtonStyle(fill: GardenPalette.ink, foreground: GardenPalette.card))
            .disabled(disabled)
            .opacity(disabled ? 0.45 : 1)
    }

    private func submit(_ operation: String, value: String = "") {
        guard !busy else { return }
        // A lost acknowledgement may follow a committed addition. Retrying
        // the exact edit must send the same key, even for a new claim.
        if edit?.operation != operation || edit?.value != value {
            edit = Edit(operation: operation, value: value)
        }
        focused = false
        phase = .saving
    }

    private func send(_ edit: Edit) async {
        do {
            if let claim = item.claim {
                try await InternalImport.shared.editClaim(
                    owner: owner, importID: importID, claim: claim, operation: edit.operation,
                    value: edit.value, editID: edit.id)
            } else {
                try await InternalImport.shared.addClaim(
                    owner: owner, importID: importID, kind: item.kind, label: edit.value, editID: edit.id)
            }
        } catch ClaimReviewError.changed {
            phase = .changed
            refresh("changed")
            return
        } catch {
            phase = .failed
            return
        }
        phase = .saved
        refresh(edit.operation)
        try? await Task.sleep(for: .milliseconds(500))
        dismiss()
    }
}

/// Fetch the cited rows only when requested, using this exact claim receipt.
private struct ClaimSources: View {
    let owner: String
    let importID: UUID
    let claim: ReviewClaim
    let changed: () -> Void
    @State private var rows: [ClaimEvidence]?
    @State private var failed = false
    @State private var generation = 0

    var body: some View {
        LazyVStack(alignment: .leading, spacing: 12) {
            Text(claim.isQuestion ? "Why Written asked" : "Why Written suggested this")
                .font(.subheadline.bold())
                .accessibilityAddTraits(.isHeader)
            if claim.evidenceCount > 0 {
                let unit = claim.evidenceCount == 1 ? "record" : "records"
                Text("\(claim.evidenceCount) \(unit)")
                    .font(.caption.bold())
                    .foregroundStyle(GardenPalette.muted)
            }
            if !claim.reason.isEmpty {
                Text(verbatim: claim.reason).font(.system(size: 15))
            }
            if claim.evidenceCount == 0 || rows?.isEmpty == true {
                Text("No source records are available.").font(.footnote)
            } else if failed {
                Button("Couldn’t load sources. Try again") { generation += 1 }
                    .frame(minHeight: 44)
            } else if let rows {
                ForEach(rows) { entry in
                    let details = [Modality.displayName(forSource: entry.source),
                                   entry.action.replacingOccurrences(of: "_", with: " "),
                                   entry.date.isEmpty ? "Date unknown" : entry.date]
                    VStack(alignment: .leading, spacing: 6) {
                        Divider().overlay(GardenPalette.ink.opacity(0.06))
                        Text(verbatim: details.joined(separator: " · "))
                            .font(.system(size: 13, weight: .semibold))
                            .foregroundStyle(GardenPalette.softInk)
                        if !entry.context.isEmpty { Text(verbatim: entry.context).font(.system(size: 15)) }
                        DisclosureGroup {
                            Text(verbatim: entry.id)
                                .font(.system(size: 11, design: .monospaced))
                                .textSelection(.enabled)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        } label: {
                            Text("Evidence ID").font(.caption)
                        }
                        .foregroundStyle(GardenPalette.muted)
                    }
                }
            } else {
                ProgressView("Loading sources…")
            }
        }
        .memoryCard()
        .task(id: generation) {
            guard claim.evidenceCount > 0 else { return }
            failed = false
            do {
                let result = try await InternalImport.shared.claimEvidence(
                    owner: owner, importID: importID, claim: claim)
                try Task.checkCancellation()
                rows = result
            } catch ClaimReviewError.changed {
                if !Task.isCancelled { changed() }
            } catch {
                if !Task.isCancelled { failed = true }
            }
        }
    }
}

private extension View {
    func memoryCard() -> some View {
        padding(.horizontal, DashboardView.cardInset)
            .padding(.vertical, 14)
            .background(GardenPalette.card, in: RoundedRectangle(cornerRadius: 24))
            .overlay {
                RoundedRectangle(cornerRadius: 24)
                    .strokeBorder(GardenPalette.ink.opacity(0.06), lineWidth: 1)
            }
    }
}
#endif
