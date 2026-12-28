#if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
import SwiftUI

#if WRITTEN_STAGING
// The staging target has no dashboard, account store, or production transport.
// The caller owns the current page and refreshes it only through the admitted run.
private enum ClaimLayout {
    static let cardInset: CGFloat = 18
    static let stackHeight: CGFloat = 232
}
#else
private typealias ClaimLayout = DashboardView

/// The dashboard keys this view to one owner, import and source revision.
/// Keep its last successful read in memory across visits and connection loss.
struct ClaimReviewView: View {
    let owner: String
    let importID: UUID
    let canReview: Bool
    let isVisible: Bool
    @ObservedObject private var auth = SupabaseAuth.shared

    var body: some View {
        if auth.userID == owner, AccountScope.current == owner {
            ClaimCards(owner: owner, importID: importID, canReview: canReview, isVisible: isVisible)
                .privacySensitive()
        }
    }
}

#endif

private struct ClaimSelection: Identifiable {
    let kind: String
    let claim: ReviewClaim?
    var id: String { claim?.id ?? "add-\(kind)" }
}

struct ClaimCards: View {
    #if WRITTEN_STAGING
    let page: ClaimReviewPage
    let evidence: (ReviewClaim) async throws -> [ClaimEvidence]
    let save: (ClaimReviewEdit) async throws -> Void
    let refresh: () -> Void
    #else
    let owner: String
    let importID: UUID

    let canReview: Bool
    let isVisible: Bool
    @ObservedObject private var network = Reachability.shared
    @State private var page: ClaimReviewPage?
    @State private var failed = false
    @State private var generation = 0
    @State private var updating = false
    #endif
    @Environment(\.scenePhase) private var scenePhase
    // Identifies completed server reads for on-device accessibility checks.
    // No account identifiers or claim data are exposed by the counter.
    @State private var successfulReads = 0
    @State private var selection: ClaimSelection?
    @State private var showHidden = false
    @State private var query = ""
    @FocusState private var searching: Bool

    #if WRITTEN_STAGING
    var body: some View {
        VStack(spacing: 14) {
            if page.ready && !page.unavailable { cards(page) }
        }
        .font(.system(size: 14))
        .foregroundStyle(GardenPalette.ink)
        .tint(GardenPalette.gold)
        .privacySensitive()
        .onChange(of: scenePhase) { phase in
            if phase == .background {
                showHidden = false
                if selection?.claim?.hidden == true { selection = nil }
            }
        }
        .sheet(item: $selection) { item in
            ClaimSheet(evidence: evidence, save: save, item: item) { operation in
                if operation == "hide" { showHidden = false }
                refresh()
            }
        }
    }
    #else
    private var shouldRefresh: Bool { isVisible && scenePhase == .active && canReview && network.isOnline }

    var body: some View {
        VStack(spacing: 14) {
            if !network.isOnline {
                Text(page?.ready == true ? "Showing your last loaded Memories." : "Reconnect to load your Memories.")
            } else if failed {
                Text(updating ? "Saved, but your Memories couldn’t refresh." : "Couldn’t refresh your Memories.")
                Button("Try again") { generation += 1 }
                    .frame(minHeight: 44)
            }
            if let page, page.ready {
                cards(page)
            } else if page?.unavailable == true {
                Text("Memories aren’t available for this analysis.")
            } else if network.isOnline && !failed {
                if !canReview || page != nil {
                    ProgressView("Written is still checking your sources.")
                } else {
                    ProgressView("Loading your Memories…")
                }
            }
        }
        .font(.system(size: 14))
        .foregroundStyle(GardenPalette.ink)
        .tint(GardenPalette.gold)
        .task(id: shouldRefresh ? generation : nil) {
            guard shouldRefresh else { return }
            failed = false
            while !Task.isCancelled {
                do {
                    let result = try await InternalImport.shared.claimReview(owner: owner, importID: importID)
                    try Task.checkCancellation()
                    page = result
                    successfulReads += 1
                    if !result.ready { selection = nil }
                    failed = false
                    updating = false
                    if result.ready || result.unavailable { return }
                } catch {
                    guard !Task.isCancelled else { return }
                    failed = true
                    // An interrupted request can recover without a new network path.
                    // Leave this page on screen and retry while this tab is visible.
                    let retry: Bool
                    if case let PostgREST.Failure.server(status, _, _) = error {
                        retry = status == 408 || status == 429 || (500...599).contains(status)
                    } else {
                        retry = error is URLError || SupabaseAuth.shared.lastTokenFailure == .unreachable
                    }
                    guard retry else {
                        selection = nil
                        page = nil
                        return
                    }
                }
                do { try await Task.sleep(for: .seconds(12)) } catch { return }
            }
        }
        .onChange(of: isVisible) { visible in
            if !visible { selection = nil; showHidden = false }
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
                page = nil
                updating = operation != "changed"
                failed = false
                generation += 1
            }
        }
    }

    #endif

    @ViewBuilder
    private func cards(_ page: ClaimReviewPage) -> some View {
        let term = query.trimmingCharacters(in: .whitespacesAndNewlines)
        let hidden = page.items.filter(\.hidden)
        let lists = page.memoryLists(matching: term)
        if page.items.count > hidden.count || !query.isEmpty {
            search
            let ranked = lists.contains { $0.rows.contains { $0.rank != nil } }
            Text(lists.isEmpty ? "No matches in visible claims." : ranked
                 ? "Ranked by confidence. Open a term to review its claims and evidence."
                 : "Open a claim to see its evidence or edit it.")
                .font(.system(size: 13))
                .foregroundStyle(GardenPalette.muted)
                .accessibilityIdentifier("claims.summary.read.\(successfulReads)")
        } else if page.ready, hidden.isEmpty {
            #if WRITTEN_STAGING
            Text("No claims in this sample.")
            #else
            Text("No claims yet. Add something Written missed.")
            #endif
        }
        ForEach(lists) { list in
            VStack(alignment: .leading, spacing: 0) {
                MemorySectionHeading(title: list.title, count: list.rows.count)
                    .padding(.bottom, 12)
                    .accessibilityAddTraits(.isHeader)
                entries(list.rows)
            }
            .memoryCard()
        }
        #if !WRITTEN_STAGING
        if term.isEmpty {
            HStack {
                addButton("interest", title: "Add interest")
                addButton("experience", title: "Add experience")
            }
            .memoryCard()
        }
        #endif
        if term.isEmpty, !hidden.isEmpty {
            VStack(alignment: .leading, spacing: 0) {
                MemoryDisclosureButton(title: "Hidden", icon: "eye.slash",
                                       count: hidden.count, expanded: showHidden) {
                    showHidden.toggle()
                }
                if showHidden { entries(hidden.map { MemoryRow(lead: $0, claims: [$0]) }) }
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
        .padding(.leading, ClaimLayout.cardInset)
        .background(GardenPalette.card, in: Capsule())
    }

    #if !WRITTEN_STAGING
    private func addButton(_ kind: String, title: String) -> some View {
        Button {
            searching = false
            selection = ClaimSelection(kind: kind, claim: nil)
        } label: {
            Label(title, systemImage: "plus.circle")
                .frame(maxWidth: .infinity, minHeight: 44)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("claims.add.\(kind)")
    }

    #endif

    @ViewBuilder
    private func entries(_ rows: [MemoryRow]) -> some View {
        Divider().overlay(GardenPalette.ink.opacity(0.08))
        ScrollView {
            LazyVStack(spacing: 0) {
                ForEach(rows) { entry in
                    VStack(alignment: .leading, spacing: 0) {
                        if entry.claims.count > 1 {
                            DisclosureGroup {
                                ForEach(entry.claims) { claim in
                                    claimButton(claim, title: claim.relationshipLabel, detail: claim.displayLabel)
                                }
                            } label: {
                                HStack(spacing: 8) {
                                    rankLabel(entry.rank)
                                    VStack(alignment: .leading, spacing: 3) {
                                        Text(verbatim: entry.label)
                                            .font(.system(size: 16))
                                        if !entry.otherSections.isEmpty {
                                            Text(verbatim: entry.otherSections.joined(separator: " · "))
                                                .font(.caption)
                                                .foregroundStyle(GardenPalette.muted)
                                        }
                                    }
                                    Spacer(minLength: 0)
                                    Text("\(entry.claims.count) claims").font(.caption)
                                        .foregroundStyle(GardenPalette.muted)
                                }
                                .frame(minHeight: 44)
                                .contentShape(Rectangle())
                            }
                        } else {
                            let claim = entry.lead
                            let detail = entry.label == claim.displayLabel ? claim.relationshipLabel
                                : "\(claim.relationshipLabel) · \(claim.displayLabel)"
                            claimButton(claim, title: entry.label,
                                        detail: ([detail] + entry.otherSections).joined(separator: " · "),
                                        rank: entry.rank)
                        }
                        if entry.id != rows.last?.id {
                            Divider().overlay(GardenPalette.ink.opacity(0.06))
                        }
                    }
                }
            }
        }
        .frame(maxHeight: ClaimLayout.stackHeight)
        #if !WRITTEN_STAGING
        .modifier(NoIdleBounce())
        #endif
        .scrollDismissesKeyboard(.interactively)
        .id("claims-\(rows.first?.id ?? "")-\(query)")
    }

    @ViewBuilder
    private func rankLabel(_ rank: Int?) -> some View {
        if let rank {
            Text("\(rank).")
                .font(.subheadline.monospacedDigit())
                .foregroundStyle(GardenPalette.muted)
                .accessibilityLabel("Rank \(rank)")
        }
    }

    private func claimButton(_ claim: ReviewClaim, title: String, detail: String, rank: Int? = nil) -> some View {
        Button {
            searching = false
            selection = ClaimSelection(kind: claim.kind, claim: claim)
        } label: {
            HStack(spacing: 8) {
                rankLabel(rank)
                VStack(alignment: .leading, spacing: 3) {
                    Text(verbatim: title)
                        .font(.system(size: 16))
                        .multilineTextAlignment(.leading)
                        .lineLimit(2)
                    Text(verbatim: detail)
                        .font(.caption)
                        .multilineTextAlignment(.leading)
                        .foregroundStyle(GardenPalette.muted)
                }
                Spacer(minLength: 0)
                HStack(spacing: 4) {
                    if claim.isFavourite {
                        Image(systemName: "star.fill").foregroundStyle(GardenPalette.gold)
                            .accessibilityHidden(true)
                    }
                    Text(claim.reviewStatus)
                }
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
        .accessibilityIdentifier("claims.open.\(claim.id)")
    }
}

private struct ClaimSheet: View {
    #if WRITTEN_STAGING
    let evidence: (ReviewClaim) async throws -> [ClaimEvidence]
    let save: (ClaimReviewEdit) async throws -> Void
    #else
    let owner: String
    let importID: UUID
    private func evidence(_ claim: ReviewClaim) async throws -> [ClaimEvidence] {
        try await InternalImport.shared.claimEvidence(owner: owner, importID: importID, claim: claim)
    }
    #endif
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
        if let claim = item.claim { return claim.relationshipLabel }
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
                        #if !WRITTEN_STAGING
                        editor
                        #endif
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
        if claim.isFavourite {
            Label("Favourite · You strongly agreed", systemImage: "star.fill")
                .font(.subheadline)
        }
        if !claim.added, claim.correction == nil {
            HStack(spacing: 12) {
                answer("False", operation: "no", selected: claim.answer)
                answer("True", operation: "yes", selected: claim.isFavourite ? nil : claim.answer)
            }
            #if WRITTEN_STAGING
            answer("I don’t care", operation: "neutral", selected: claim.answer)
            #else
            if claim.isQuestion {
                answer("I don’t care", operation: "neutral", selected: claim.answer)
            }
            #endif
        }
        VStack(alignment: .leading, spacing: 0) {
            #if !WRITTEN_STAGING
            if !claim.isQuestion {
                action("Edit wording", icon: "pencil") {
                    draft = claim.displayLabel
                    editing = true
                    phase = .idle
                }
            }
            #endif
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
            ClaimSources(claim: claim, load: evidence) {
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

    #if !WRITTEN_STAGING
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

    #endif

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
            #if WRITTEN_STAGING
            guard let claim = item.claim, edit.value.isEmpty,
                  ["yes", "no", "neutral", "reset", "hide", "restore"].contains(edit.operation)
            else { throw ClaimReviewError.changed }
            try await save(ClaimReviewEdit(id: claim.id, receipt: claim.receipt,
                                           operation: edit.operation, value: "", editID: edit.id))
            #else
            if let claim = item.claim {
                try await InternalImport.shared.editClaim(
                    owner: owner, importID: importID, claim: claim, operation: edit.operation,
                    value: edit.value, editID: edit.id)
            } else {
                try await InternalImport.shared.addClaim(
                    owner: owner, importID: importID, kind: item.kind, label: edit.value, editID: edit.id)
            }
            #endif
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
    let claim: ReviewClaim
    let load: (ReviewClaim) async throws -> [ClaimEvidence]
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
                let result = try await load(claim)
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

private struct MemorySectionHeading: View {
    let title: String
    var icon: String?
    let count: Int?

    var body: some View {
        HStack(spacing: 6) {
            if let icon { Image(systemName: icon).font(.system(size: 12, weight: .medium)) }
            Text(title.uppercased()).font(.system(size: 13, weight: .semibold)).kerning(0.8)
            Spacer(minLength: 6)
            if let count { Text("\(count)").font(.system(size: 13).monospacedDigit()) }
        }
        .foregroundStyle(GardenPalette.muted)
    }
}

struct MemoryDisclosureButton: View {
    let title: String
    let icon: String
    let count: Int?
    let expanded: Bool
    let toggle: () -> Void

    var body: some View {
        Button(action: toggle) {
            HStack {
                MemorySectionHeading(title: title, icon: icon, count: count)
                Image(systemName: expanded ? "chevron.up" : "chevron.down")
                    .accessibilityHidden(true)
            }
            .frame(minHeight: 44)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityValue(expanded ? "Expanded" : "Collapsed")
    }
}

extension View {
    func memoryCard() -> some View {
        padding(.horizontal, ClaimLayout.cardInset)
            .padding(.vertical, 14)
            .background(GardenPalette.card, in: RoundedRectangle(cornerRadius: 24))
            .overlay {
                RoundedRectangle(cornerRadius: 24)
                    .strokeBorder(GardenPalette.ink.opacity(0.06), lineWidth: 1)
            }
    }
}
#endif
