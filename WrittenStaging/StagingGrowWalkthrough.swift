#if WRITTEN_STAGING && DEBUG && os(iOS)
import SwiftUI
import UserNotifications

/// Fixed Data 1 / fictional replies. Only the explicit scan reads PhotoKit.
/// The replay has no account, upload, model or pilot calls.
struct StagingGrowWalkthrough: View {
    @State private var run: StagingGrowRun
    @State private var departing: PersonalityAnswer?
    @State private var reset = false
    @State private var leaving = false
    @State private var scanError: String?
    @StateObject private var alerts = GrowNotifications()
    @Environment(\.dismiss) private var dismiss
    @Environment(\.accessibilityReduceMotion) private var reduced
    @Environment(\.scenePhase) private var scene

    private let alertOwner = "staging.grow.demo"
    private var ink: Color { GardenPalette.ink }
    private var personal: Bool { run.samples.isPersonal }

    init(run: StagingGrowRun) {
        _run = State(initialValue: run)
    }

    var body: some View {
        ZStack {
            GardenPalette.parchment.ignoresSafeArea()
            if run.step == .result {
                StagingGrowResult(confirmed: run.confirmed.map(\.text), facts: run.facts,
                                  hasPet: run.hasPet, isPersonal: personal, onFinish: { run.restart() })
            } else if run.step == .cards, let card = run.question {
                swipe(card)
            } else {
                pages
            }
            if scene != .active {
                GardenPalette.parchment.ignoresSafeArea()
            }
        }
        .preferredColorScheme(.light)
        .tint(ink)
        .interactiveDismissDisabled()
        .task(id: run.step) { await simulate(run.step) }
        .onAppear { alerts.enable(for: alertOwner) }
        .onDisappear { alerts.reset(owner: alertOwner) }
        .onChange(of: scene) { phase in
            if phase == .active { alerts.returned() }
            if phase == .background {
                if case let .scanning(token) = run.step {
                    run.cancelScan(token)
                    scanError = "The scan stopped when you left Written. Keep the app open to try again."
                }
                for request in alerts.enteredBackground(owner: alertOwner) { send(request) }
            }
        }
    }

    private var pages: some View {
        VStack(spacing: 0) {
            HStack {
                Button("Close") {
                    if run.saved.isEmpty && run.step == .garden { dismiss() } else { leaving = true }
                }.frame(minHeight: 44)
                Spacer()
                Label(personal ? "Data 1 · Offline" : "Sample · Offline", systemImage: "airplane")
                    .font(.caption.weight(.semibold))
                Spacer()
                Menu {
                    Button("Start over") { run.restart() }
                    Button("Clear answers and corrections", role: .destructive) { reset = true }
                } label: {
                    Image(systemName: "ellipsis.circle").font(.title3)
                        .frame(width: 48, height: 44, alignment: .trailing)
                }
                .accessibilityLabel("Replay options")
            }
            .padding(.horizontal, 20).frame(minHeight: 48)

            ScrollView {
                VStack(spacing: 16) {
                    switch run.step {
                    case .garden: garden
                    case .connection(let id): connection(id)
                    case .saving(let id): saving(id)
                    case .scanning(let token): scanning(token)
                    case .offer(let id): offer(id)
                    case .extracting(let id), .inferring(let id): preparing(id)
                    case .reply: personality
                    case .consent: consent
                    case .analysis(let phase): analysis(phase)
                    case .bloom: ready
                    case .cards, .result: EmptyView()
                    }
                }
                .padding(.horizontal, 20).padding(.bottom, 30)
                .frame(maxWidth: 560).frame(maxWidth: .infinity)
            }
            .id(pageID)
        }
        .foregroundStyle(ink)
        .confirmationDialog("Clear all answers and corrections for this replay?", isPresented: $reset, titleVisibility: .visible) {
            Button("Clear answers", role: .destructive) { run.restart(clearCorrections: true) }
        }
        .confirmationDialog("End this replay? Only corrections from the saved replay will be kept.", isPresented: $leaving, titleVisibility: .visible) {
            Button("End replay") { dismiss() }
        }
    }

    /// Each page opens at its heading, even after selecting the last connection.
    private var pageID: String {
        switch run.step {
        case .analysis: return "analysis"
        case .extracting, .inferring: return "source"
        default: return String(describing: run.step)
        }
    }

    private func title(_ value: String) -> some View {
        Text(value).font(BrandFont.title(29)).bold()
            .multilineTextAlignment(.center).padding(.top, 5)
            .accessibilityAddTraits(.isHeader)
    }

    private func note(_ value: String) -> some View {
        Text(value).font(.subheadline).multilineTextAlignment(.center)
            .foregroundStyle(GardenPalette.muted).fixedSize(horizontal: false, vertical: true)
    }

    private func primary(_ label: String, _ action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(label).font(.headline).multilineTextAlignment(.center).foregroundStyle(.white)
                .padding(.horizontal, 10).frame(maxWidth: .infinity, minHeight: 50)
                .background(ink, in: RoundedRectangle(cornerRadius: 16))
        }.buttonStyle(.plain)
    }

    private func panel<Content: View>(@ViewBuilder _ body: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 10, content: body).padding(16)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(GardenPalette.card, in: RoundedRectangle(cornerRadius: 20))
    }

    private func plant(width: CGFloat) -> some View {
        TreeView(skeleton: TreeSkeleton.make(from: run.tree, seed: 1209))
            .aspectRatio(1, contentMode: .fit).frame(maxWidth: width)
            .scaleEffect(0.82, anchor: .bottom).accessibilityHidden(true)
    }

    @ViewBuilder private var garden: some View {
        title("Grow your profile")
        plant(width: 174)
        if let last = run.lastConnection {
            Label(run.name(last) + " connected", systemImage: "checkmark.circle.fill").font(.headline)
            note("\(run.saved.count) connected · \(run.confirmed.count) confirmed · \(run.corrections.count) marked false")
            primary("Continue to Personality") { run.openPersonality() }
            ForEach(run.pending, id: \.self) { id in
                Button("Review \(run.name(id)) questions") { run.select(id) }
                    .frame(minHeight: 44)
            }
        } else {
            note(personal ? "Choose an app from Data 1 or try Photos with your library. Luna and Sol replies are simulated. Nothing is uploaded."
                          : "Try an app with fictional records and simulated Luna and Sol replies. No sign-in or uploads.")
            primary("Try Photos") { scanError = nil; run.select("photos") }
            Button("Start with Personality only") { run.openPersonality() }.frame(minHeight: 44)
        }
        if !run.markedFalse.isEmpty || !run.confirmed.isEmpty {
            panel {
                DisclosureGroup("Answers and corrections") {
                    ForEach(run.confirmed) { card in
                        Label(card.text, systemImage: "checkmark.circle").padding(.vertical, 5)
                    }
                    ForEach(run.markedFalse) { card in
                        HStack {
                            Label(card.text, systemImage: "xmark.circle")
                            Spacer()
                            Button("Undo") { run.undo(card.id) }.frame(minHeight: 44)
                        }
                    }
                    Text("False answers from saved records carry over. Live photo answers stay in this run only.")
                        .font(.footnote).foregroundStyle(.secondary)
                }
            }
        }
        photoInsights
        if !run.saved.isEmpty { title("Your connections") }
        ForEach(Modality.allCases.filter { $0 != .personality }) { group in
            let sources = run.samples.sources.filter { Modality.owning(source: $0.id) == group }
            let photos = group == .lifestyle
            if !sources.isEmpty || photos {
                panel {
                    Label(group.label, systemImage: group.systemImage).font(.headline)
                    ForEach(sources) { source in appRow(source.id) }
                    if photos { appRow("photos") }
                }
            }
        }
        primary("Continue to Personality") { run.openPersonality() }
    }

    @ViewBuilder private var photoInsights: some View {
        let effects = run.photoEffects
        if !effects.isEmpty {
            panel {
                DisclosureGroup("What your photo answers changed") {
                    VStack(alignment: .leading, spacing: 8) {
                        Text("Simulated Sol estimates. These ideas stay tentative and won’t be saved as facts.")
                            .font(.footnote).foregroundStyle(.secondary)
                        ForEach(effects, id: \.self) { effect in
                            Text(verbatim: effect).font(.subheadline)
                        }
                    }.padding(.top, 8)
                }
            }
        }
    }

    private func appRow(_ id: String) -> some View {
        let pending = run.pending.contains(id)
        let saved = run.saved.contains(id)
        return Button { scanError = nil; run.select(id) } label: {
            HStack {
                Text(run.name(id))
                Spacer()
                if pending { Text("Questions").font(.caption.weight(.semibold)) }
                Image(systemName: saved && !pending ? "checkmark.circle.fill" : "chevron.right")
                    .accessibilityLabel(saved && !pending ? "Connected" : "Open")
            }.frame(minHeight: 44).contentShape(Rectangle())
        }.buttonStyle(.plain).disabled(saved && !pending)
    }

    @ViewBuilder private func connection(_ id: String) -> some View {
        title("Connect " + run.name(id))
        if id == "photos" {
            panel {
                Label("Scan on this iPhone", systemImage: "photo.on.rectangle.angled").font(.headline)
                Text("Written will check the photos you allow in random order for up to 30 seconds. Hidden photos are excluded.")
                Text("Photos and labels stay on this iPhone. Apple Photos may download thumbnails from iCloud. Keep Written open during the scan.")
                Text("The scan is real. This test uses prewritten questions and simulated Sol estimates to find answers that could clarify several interests.")
                    .font(.footnote).foregroundStyle(.secondary)
            }
            if let scanError { note(scanError) }
            primary("Scan my photos") { scanError = nil; run.beginScan() }
                .accessibilityIdentifier("stage.grow.scan")
            if run.samples.hasSavedPhotos {
                Button("Use saved descriptions instead") { scanError = nil; run.connect() }
                    .frame(minHeight: 44)
            }
        } else if let source = run.source(id) {
            note(personal ? "Use saved extracts from Data 1." : "Use fictional records for the replay.")
            panel {
                Label(run.name(id), systemImage: "tray.and.arrow.down").font(.headline)
                Text(source.evidence)
            }
            primary("Connect and save") { run.connect() }
        }
        back
    }

    @ViewBuilder private func scanning(_ token: UUID) -> some View {
        title("Checking photos")
        plant(width: 186)
        ProgressView("Looking for details on this iPhone…")
        note("Up to 30 seconds after permission. Your photos stay private.")
        Button("Cancel scan") { run.cancelScan(token) }.frame(minHeight: 44)
    }

    private var back: some View {
        Button("Back to Grow") { run.backToGarden() }.frame(minHeight: 44)
    }

    @ViewBuilder private func saving(_ id: String) -> some View {
        if let modality = Modality.owning(source: id) {
            GardenProgressHeader(modality: modality, isVisible: true, progress: 0.65)
                .frame(minHeight: 150, alignment: .top)
        }
        plant(width: 222)
        ProgressView("Saving \(run.name(id))…")
        Button("Cancel") { run.backToGarden() }.frame(minHeight: 44)
    }

    @ViewBuilder private func offer(_ id: String) -> some View {
        title(run.name(id) + " connected")
        if id == "photos", let scan = run.scan {
            let elapsed = Double(scan.elapsed.components.seconds) + Double(scan.elapsed.components.attoseconds) / 1e18
            panel {
                Label("On this iPhone", systemImage: "checkmark.circle").font(.headline)
                Text("\(scan.completed.formatted()) photos with labels · \(scan.eligible.formatted()) available")
                Text(String(format: "Scan time %.1f seconds", elapsed)).font(.subheadline)
                if let context = run.photoPass?.firstObservation {
                    Text("The first question connects these clues.").font(.subheadline)
                    Text(verbatim: context).font(.headline)
                }
            }
        } else { plant(width: 172) }
        if id == "photos", run.scan != nil, run.photoPass?.completed.isEmpty == true {
            note("No question could clarify several interests from this scan. You can keep growing.")
            primary("Continue to Grow") { run.skip() }
            Button("Scan again") { run.retryScan() }.frame(minHeight: 44)
        } else {
            panel {
                Text("A few optional questions").font(.headline)
                Text("Your answers help clarify related interests later. Choose False to save a correction or “I don’t care” to skip.")
                if id == "photos" {
                    Text(run.scan == nil ? "The first review uses descriptions ready within 30 seconds. The full review can use the whole selection."
                         : "Each answer changes which question comes next. Photo answers stay in this run.")
                        .font(.footnote).foregroundStyle(.secondary)
                } else {
                    Text("This review only uses the \(run.name(id)) extract.").font(.footnote).foregroundStyle(.secondary)
                }
            }
            primary("Allow and continue") { run.allowSource() }
            Button("Skip questions") { run.skip() }.frame(minHeight: 44)
        }
        back
    }

    @ViewBuilder private func preparing(_ id: String) -> some View {
        title(run.name(id))
        plant(width: 202)
        if run.step == .extracting(id) {
            if id == "photos", run.scan != nil {
                ProgressView("Finding related clues in your photos…")
            } else {
                ProgressView(id == "photos" ? "Luna is reviewing a random sample…" : "Luna is reading the extract…")
            }
        } else {
            panel {
                Text(id == "photos" && run.scan != nil ? "Photo clues" : "Luna · simulated").font(.caption.bold())
                Text(run.source(id)?.claim ?? run.photoPass?.firstObservation ?? "").font(.headline)
            }
            ProgressView(id == "photos" && run.scan != nil ? "Choosing what to ask first…" : "Sol is choosing questions…")
        }
        back
    }

    @ViewBuilder private var personality: some View {
        title("Personality")
        note(personal ? "Use the reply from Data 1." : "Use this fictional reply to finish the replay.")
        panel {
            Label(personal ? "Data 1 reply" : "Sample reply", systemImage: "quote.opening").font(.headline)
            Text(run.samples.personality.evidence)
        }
        primary("Save reply") { run.saveReply() }
        back
    }

    @ViewBuilder private var consent: some View {
        title("Review your connections")
        panel {
            Text((run.names + ["Personality"]).joined(separator: " · ")).font(.headline)
            Text("Luna will pull details from these records. Sol will combine them with your answers to choose up to eight questions.")
            Text("Both replies are simulated on this device.").font(.footnote).foregroundStyle(.secondary)
            if !run.pending.isEmpty {
                Text("Continuing closes the unanswered questions from " + run.pending.map { run.name($0) }.joined(separator: ", ") + ".")
                    .font(.footnote)
            }
        }
        primary("Allow this analysis") { run.approve() }
        Button("Not now") { run.backToGarden() }.frame(minHeight: 44)
        if !run.confirmed.isEmpty || !run.corrections.isEmpty {
            panel {
                Text("Your answers").font(.headline)
                ForEach(run.confirmed) { card in Label(card.text, systemImage: "checkmark.circle") }
                ForEach(run.markedFalse) { card in Label("False · " + card.text, systemImage: "xmark.circle") }
            }
        }
    }

    @ViewBuilder private func analysis(_ phase: StoryPhase) -> some View {
        GardenProgressHeader(phase: phase, isVisible: true, pulse: !reduced)
            .frame(minHeight: 164, alignment: .top)
        ReplayRose(open: false)
        switch phase {
        case .gathering: note("Collecting your records and answers.")
        case .reading: note("Luna found “\(run.samples.personality.claim)”")
        case .understanding: note("Sol is combining details with your answers.")
        case .consolidating: note("Sol is choosing your full-profile questions.")
        }
        Button("Stop analysis") { run.backToGarden() }.frame(minHeight: 44)
    }

    @ViewBuilder private var ready: some View {
        title("Your rose has bloomed")
        ReplayRose(open: true)
        note("\(run.confirmed.count) confirmed · \(run.corrections.count) marked false")
        photoInsights
        primary("Reveal my card") { run.reveal() }
        Button("Start over") { run.restart() }.frame(minHeight: 44)
    }

    private func swipe(_ card: PersonalityQuestion) -> some View {
        let label = run.fullReview ? "Full profile · \(card.position) of \(run.globalCount)" : run.cardsTitle
        return PersonalitySwipeView(review: PersonalityReview(
            importID: run.session, number: card.position, total: max(card.position, run.globalCount),
            question: card, nextIfNo: run.next(.no), nextIfYes: run.next(.yes), nextIfNeutral: run.next(.neutral),
            failed: false, departing: departing, answer: { departing = $0 }, close: { run.skip() },
            sourceName: label
        ))
        .id(card.id)
        .task(id: departing) {
            guard let value = departing else { return }
            do { try await Task.sleep(for: .seconds(PersonalityReview.duration)) } catch { return }
            run.answer(card, value)
            departing = nil
        }
    }

    /// Deterministic progress for the replay. Only an existing notification
    /// permission can result in a local banner while the user is away.
    @MainActor private func simulate(_ step: StagingGrowRun.Step) async {
        let duration: Duration
        switch step {
        case .saving: duration = .milliseconds(2200)
        case .scanning(let token):
            do {
                let result = try await StagingPhotoScanner.scan()
                guard !Task.isCancelled, run.step == step else { return }
                run.finishScan(result, token: token)
            } catch {
                guard !Task.isCancelled, run.step == step else { return }
                run.cancelScan(token)
                scanError = error is CancellationError ? "Scan stopped. You can try again." : error.localizedDescription
            }
            return
        case .extracting("photos"): duration = run.scan == nil ? (run.photoPass?.elapsed ?? .zero) : .milliseconds(450)
        case .extracting: duration = .milliseconds(700)
        case .inferring: duration = .milliseconds(1600)
        case .analysis: duration = .milliseconds(1800)
        default: return
        }
        let lease = StagingAlertDelivery()
        defer { lease.end() }
        do { try await Task.sleep(for: duration) } catch { return }
        guard !Task.isCancelled, run.step == step else { return }
        switch step {
        case .saving(let id):
            run.finishSave()
            if let event = GrowCompletion.connection(source: id, status: .done(count: 1), tree: run.tree) {
                notify(event)
            }
        case .extracting: run.showClaim()
        case .inferring: run.startSourceCards()
        case .analysis(let phase):
            run.progress()
            if phase == .consolidating { notify(.archiveSaved) }
        default: break
        }
    }

    private func notify(_ event: GrowCompletion) {
        let visibility: GrowNotifications.Visibility
        switch UIApplication.shared.applicationState {
        case .inactive: visibility = .inactive
        case .background: visibility = .background
        default: visibility = .active
        }
        if let request = alerts.request(event, owner: alertOwner, visibility: visibility) { send(request) }
    }

    private func send(_ request: UNNotificationRequest) {
        Task { @MainActor in
            guard UIApplication.shared.applicationState == .background else {
                alerts.returned()
                return
            }
            let lease = StagingAlertDelivery()
            defer { lease.end() }
            do {
                try await UNUserNotificationCenter.current().add(request)
                alerts.submissionFinished(id: request.identifier, accepted: true)
            } catch {
                alerts.submissionFinished(id: request.identifier, accepted: false)
            }
        }
    }
}

private struct ReplayRose: View {
    let open: Bool
    @State private var blooming = false
    @Environment(\.accessibilityReduceMotion) private var reduced

    var body: some View {
        RoseGarden(skeleton: TreeSkeleton(branches: [], leaves: [], maxDepth: 1, illustrated: .sapling),
                   growth: 1, stage: blooming ? .bloom : .bud, topGap: 12)
            .aspectRatio(1, contentMode: .fit)
            .frame(maxWidth: 278)
            .task {
                guard open else { return }
                if !reduced {
                    do { try await Task.sleep(for: .milliseconds(80)) } catch { return }
                }
                blooming = true
            }
    }
}
#endif
