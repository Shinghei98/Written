import SwiftUI

@main
struct WrittenStagingApp: App {
    @StateObject private var growProbe = StagingGrowProbe()
    @State private var previewSubtitles = ProcessInfo.processInfo.arguments.contains("-preview-grow-subtitles")

    init() {
        precondition(Bundle.main.bundleIdentifier == "com.written.datingapp.staging")
        BrandFont.register()
    }
    var body: some Scene {
        WindowGroup {
            Group {
                if previewSubtitles {
                    NavigationStack {
                        StagingGrowSubtitlePreview()
                            .toolbar { Button("Done") { previewSubtitles = false } }
                    }
                } else {
                    StagingHome()
                }
            }
            .environmentObject(growProbe)
            .dynamicTypeSize(...DynamicTypeSize.accessibility1)
        }
    }
}

@MainActor private final class StagingModel: ObservableObject {
    enum Screen { case grow, notebook, memories }
    @Published var screen: Screen = .grow
    @Published var film: GardenFilmPhase = .introduction
    @Published var stickersOpen = false
    @Published var paper: [String: CGPoint] = [:]
    @Published var lid: [String: CGPoint] = [:]
    @Published var progress: StagingClient.Progress?
    @Published var reconcilingEdit = false
    @Published var confirmRemove = false
    @Published var tag = ""
    @Published var email = ""
    @Published var password = ""
    @Published var authOnline = false
    @Published var run: StagingClient.Run?
    @Published var submitted = false
    @Published var result: StagingClient.Snapshot?
    @Published var busy = false
    @Published var message: String?
    @Published var needsRead = false
    @Published var cityDenied = false
    var canEditCity: Bool { run?.hometownEnabled == true && !cityDenied }
    @Published var confirmEnd = false
    @Published var confirmPet = false
    @Published var pollID = 0
}

private struct StagingHome: View {
    private let client = StagingClient()
    @State private var personal = StagingGrowSamples.privateSample()
    @State private var fictional = StagingGrowSamples.fictional()
    @State private var review: StagingGrowSamples?
    @State private var removeSample = false
    @StateObject private var model = StagingModel()
    @Environment(\.scenePhase) private var phase
    private let ink = Color(red: 0.14, green: 0.31, blue: 0.25)
    private let paper = GardenPalette.parchment

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                if let message = model.message {
                    Label(message, systemImage: "exclamationmark.triangle")
                        .foregroundStyle(.red).font(.callout).padding(12)
                        .accessibilityIdentifier("stage.error")
                }
                // A completed job can fail even when the read succeeded. Keep
                // following any pending stamp independently of this notice.
                if !model.needsRead, model.result?.petFailed == true {
                    Label("The pet sticker couldn’t be published.", systemImage: "exclamationmark.circle")
                        .foregroundStyle(ink).font(.callout.weight(.semibold)).padding(12)
                        .accessibilityIdentifier("stage.pet.failed")
                }
                if let run = model.run, let result = model.result,
                   model.screen == .notebook, !model.needsRead {
                    StagingNotebook(snapshot: result, canEditCity: model.canEditCity, film: $model.film,
                                    stickersOpen: $model.stickersOpen, lid: $model.lid, paper: $model.paper,
                                    memories: { model.screen = .memories },
                                    paint: { model.confirmPet = true },
                                    removePet: { model.confirmRemove = true },
                                    refresh: { act { try await refresh(run) } })
                } else {
                    ScrollView {
                        VStack(alignment: .leading, spacing: 18) {
                            header
                            if let run = model.run {
                                if model.needsRead {
                                    panel("Check your last change") {
                                        Text("Refresh to see what the server saved. Written won’t repeat your choice.")
                                        Button("Refresh") { act { try await refresh(run) } }
                                    }
                                } else if model.screen == .memories, let result = model.result {
                                    memories(run, result)
                                } else {
                                    grow(run)
                                }
                                sessionFooter(run)
                            } else {
                                login
                            }
                        }
                        .padding(20).frame(maxWidth: 580, alignment: .leading)
                    }
                    .scrollDismissesKeyboard(.interactively)
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .disabled(model.busy)
            .background(paper.ignoresSafeArea()).tint(ink)
            .overlay(alignment: .topTrailing) { if model.busy { ProgressView().padding() } }
            // Offline reviews must work without even probing staging Auth.
            .fullScreenCover(isPresented: Binding(get: { review != nil }, set: { if !$0 { review = nil } })) {
                if let review { StagingGrowWalkthrough(run: StagingGrowRun(review)) }
            }
            .confirmationDialog("Remove Data 1 and its saved corrections from this app?", isPresented: $removeSample, titleVisibility: .visible) {
                Button("Remove Data 1", role: .destructive) {
                    do {
                        try StagingGrowSamples.removePrivateSample()
                        personal = nil
                    } catch { model.message = "Couldn’t remove the sample. Please try again." }
                }
            }
            .task(id: model.pollID) { await follow() }
            .onChange(of: phase) { newPhase in
                model.pollID += 1
                if newPhase == .active, let run = model.run, !model.busy, model.submitted {
                    act { try await refresh(run) }
                }
            }
            .confirmationDialog("Paint the sample corgi?", isPresented: $model.confirmPet, titleVisibility: .visible) {
                Button("Use the sample description") {
                    if let run = model.run, let pet = model.result?.pet, pet.state == .available {
                        edit(run) { try await client.petAction(run, .request, scope: pet.scope) }
                    }
                }
            } message: {
                Text(model.run?.artLive == true
                     ? "OpenAI will paint and review a fictional red corgi from the sample description. No pet photo is sent."
                     : "The fictional red corgi uses simulated artwork.")
            }
            .confirmationDialog(model.result?.petFailed == true ? "Clear this failed request?" : "Remove this pet painting?",
                                isPresented: $model.confirmRemove, titleVisibility: .visible) {
                Button(model.result?.petFailed == true ? "Clear request" : "Remove painting", role: .destructive) {
                    if let run = model.run, let pet = model.result?.pet {
                        edit(run) { try await client.petAction(run, .remove, scope: pet.scope) }
                    }
                }
            }
            .confirmationDialog("Finish this sample?", isPresented: $model.confirmEnd, titleVisibility: .visible) {
                Button("Remove samples and sign out", role: .destructive) {
                    if let run = model.run { finish(run) }
                }
            } message: {
                Text("Removes the pet, clears the test hometown and deletes both uploads. The staging receipt stays on the server.")
            }
        }
        .preferredColorScheme(.light)
    }

    private var header: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Label("Written", systemImage: "leaf.fill").font(.system(.title2, design: .serif).bold())
                Spacer()
                Text("STAGING").tracking(1.4).font(.caption.bold())
                    .padding(.horizontal, 12).padding(.vertical, 6).background(ink, in: Capsule()).foregroundStyle(.white)
            }
            .foregroundStyle(ink)
            if model.screen == .memories {
                Text("Memories").font(BrandFont.title(32)).bold()
            }
            Text("Staging · Simulated profile analysis").font(.subheadline).foregroundStyle(.secondary)
            if let run = model.run {
                Text(run.artLive
                     ? (model.canEditCity ? "OpenAI generates and reviews the stamp and pet sticker."
                                          : "Pet-only test. OpenAI paints and reviews the sample corgi. Hometown is off.")
                     : "Sticker artwork is simulated.")
                    .font(.footnote.weight(.medium)).foregroundStyle(ink)
            }
        }
    }

    private var login: some View {
        VStack(alignment: .leading, spacing: 18) {
            panel("Grow offline") {
                Text("Try a real 30-second photo scan with simulated Luna and Sol replies. No sign-in or uploads.")
                    .font(.subheadline).foregroundStyle(.secondary)
                if let personal {
                    primary("Grow with Data 1") { review = personal }
                        .accessibilityIdentifier("stage.grow.personal")
                    Button("Remove Data 1 from this iPhone", role: .destructive) { removeSample = true }
                        .font(.footnote)
                }
                if let fictional {
                    Button("Try fictional apps") { review = fictional }
                        .frame(minHeight: 44).accessibilityIdentifier("stage.grow.demo")
                }
            }
            NavigationLink {
                StagingDeviceChecks()
            } label: {
                Label("Device checks", systemImage: "iphone")
            }
            .accessibilityIdentifier("stage.device")
            panel("Staging sign-in") {
                Label(model.authOnline ? "Connected to written-replay Auth" :
                        (model.busy ? "Checking written-replay Auth" : "Hosted test · Check connection to begin"),
                      systemImage: model.authOnline ? "checkmark.circle.fill" : "network")
                    .font(.footnote.weight(.medium)).foregroundStyle(ink)
                    .accessibilityIdentifier("stage.connection")
                if !model.authOnline {
                    Button("Check connection") { Task { await checkAuth() } }
                }
                HStack(spacing: 12) {
                    PasteButton(payloadType: String.self) { values in
                        do {
                            guard values.count == 1, model.run == nil, !model.busy else { throw StageError.login }
                            let invite = try StagingClient.invitation(values[0])
                            model.tag = invite.tag
                            model.email = invite.email
                            model.password = invite.password
                            model.message = nil
                        } catch {
                            model.password = ""
                            model.message = "Copy all three lines of the current invitation, then tap Paste."
                        }
                    }
                    Text("Paste all three lines from the test invitation or enter them below.")
                        .font(.footnote).foregroundStyle(.secondary)
                }
                TextField("Run code", text: $model.tag).textContentType(.oneTimeCode).accessibilityIdentifier("stage.code")
                TextField("Temporary test email", text: $model.email).keyboardType(.emailAddress)
                    .accessibilityIdentifier("stage.email")
                SecureField("Temporary password", text: $model.password).accessibilityIdentifier("stage.password")
                primary("Sign in") {
                    act {
                        let secret = model.password
                        model.password = ""
                        let session = try await client.login(tag: model.tag, email: model.email, password: secret)
                        model.run = session
                        model.submitted = session.requested
                        model.email = ""
                        model.tag = ""
                        if model.submitted { try await refresh(session) }
                    }
                }
                .disabled(!StagingClient.validLogin(tag: model.tag, email: model.email) || model.password.isEmpty)
            }
            .textFieldStyle(.roundedBorder).textInputAutocapitalization(.never).autocorrectionDisabled()
            Text("Use the temporary account issued for this two-hour run. Your usual Written sign-in won’t work here.")
                .font(.footnote).foregroundStyle(.secondary)
        }
    }

    @ViewBuilder private func grow(_ run: StagingClient.Run) -> some View {
        StagingGarden(submitted: model.submitted, progress: model.progress, ready: model.result != nil)
        if model.result != nil {
            primary("Reveal my card") { model.screen = .notebook }
            Button("Go to Memories") {
                model.film = .finished
                model.screen = .memories
            }.frame(maxWidth: .infinity)
        } else if model.submitted {
            Button("Check now") { act { try await refresh(run) } }.frame(maxWidth: .infinity)
        } else {
            primary("Grow my sample profile") {
                act {
                    try await client.submit(run)
                    model.submitted = true
                    try await refresh(run)
                }
            }
        }
    }

    @ViewBuilder private func memories(_ run: StagingClient.Run, _ snapshot: StagingClient.Snapshot) -> some View {
        primary("Open sticker notebook") {
            model.stickersOpen = true
            model.screen = .notebook
        }
        if snapshot.pending {
            Label("Preparing your stickers", systemImage: "clock")
        }
        StagingMemories(page: snapshot.page, artLive: run.artLive, canEditCity: model.canEditCity, evidence: { claim in
            try await client.evidence(run, claim: claim)
        }, save: { change in
            guard !model.busy, model.run?.id == run.id else { throw ClaimReviewError.changed }
            model.busy = true
            model.pollID += 1
            // Even a lost response can have changed the receipt. Only a new read
            // may re-enable the notebook, evidence and finish controls.
            model.reconcilingEdit = true
            defer { model.busy = false; model.pollID += 1 }
            do { try await client.save(run, edit: change, matching: snapshot) }
            catch {
                model.needsRead = true
                throw error
            }
        }, refresh: {
            guard model.run?.id == run.id else { return }
            model.reconcilingEdit = true
            act {
                model.needsRead = true
                try await refresh(run)
            }
        }, hometown: { save in
            guard model.canEditCity else { return }
            edit(run) {
                do { try await client.hometown(run, save: save) }
                catch StageError.hometownDisabled {
                    // A grant can be withdrawn after login. Re-read immediately
                    // without retrying the edit or pausing a pending painting.
                    model.cityDenied = true
                }
            }
        })
    }

    private func sessionFooter(_ run: StagingClient.Run) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Test window closes at \(run.deadline.formatted(date: .omitted, time: .shortened))")
                .font(.footnote).foregroundStyle(.secondary)
            HStack {
                if model.result != nil && !model.needsRead { Button("Refresh") { act { try await refresh(run) } } }
                Spacer()
                Button("Sign out") { act { try await signOut(run) } }
            }
            if model.result != nil && !model.needsRead {
                Button("Finish and remove sample files", role: .destructive) { model.confirmEnd = true }
            }
        }.font(.subheadline)
    }

    private func panel<Content: View>(_ title: String, @ViewBuilder content: () -> Content) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(title).font(.system(.title3, design: .serif).bold()).foregroundStyle(ink)
            content()
        }
        .frame(maxWidth: .infinity, alignment: .leading).padding(20)
        .background(.white, in: RoundedRectangle(cornerRadius: 20))
    }

    private func primary(_ label: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(label).fontWeight(.semibold).frame(maxWidth: .infinity).padding(.vertical, 6)
        }.buttonStyle(.borderedProminent)
    }

    @MainActor private func checkAuth() async {
        guard !model.busy else { return }
        model.busy = true
        defer { model.busy = false }
        do { try await client.checkConnection(); model.authOnline = true; model.message = nil }
        catch { model.authOnline = false; model.message = "Staging Auth couldn’t be reached. Check your connection." }
    }

    @MainActor private func act(_ operation: @escaping @MainActor () async throws -> Void) {
        guard !model.busy else { return }
        model.pollID += 1
        model.busy = true
        model.message = nil
        Task {
            defer { model.busy = false; model.pollID += 1 }
            do { try await operation() }
            catch { model.message = (error as? StageError)?.errorDescription ?? "The request couldn’t be verified. Please try again." }
        }
    }

    @MainActor private func refresh(_ run: StagingClient.Run) async throws {
        guard model.run?.id == run.id else { throw CancellationError() }
        if model.result == nil || model.reconcilingEdit {
            let progress = try await client.progress(run, after: model.progress)
            try Task.checkCancellation()
            guard model.run?.id == run.id else { throw CancellationError() }
            model.progress = progress
            guard progress.completed else { return }
        }
        let old = model.result
        let snapshot = try await client.read(run, matching: model.reconcilingEdit ? nil : old?.receipt)
        try Task.checkCancellation()
        guard model.run?.id == run.id, let snapshot else { throw StageError.changed }
        if let old, old.page.items.first?.id != snapshot.page.items.first?.id { throw StageError.changed }
        model.result = snapshot
        model.reconcilingEdit = false
        model.needsRead = false
    }

    @MainActor private func edit(_ run: StagingClient.Run, change: @escaping @MainActor () async throws -> Void) {
        act {
            model.needsRead = true
            try await change()
            try await refresh(run)
        }
    }

    @MainActor private func follow() async {
        guard phase == .active, !model.busy, let run = model.run else { return }
        do {
            while !Task.isCancelled {
                let left = run.deadline.timeIntervalSinceNow
                if left <= 0 {
                    clearSession()
                    model.message = StageError.closed.errorDescription
                    try? await client.logout(run)
                    break
                }
                let waiting = model.submitted && (model.result?.pending ?? true) && !model.needsRead && model.message == nil
                try await Task.sleep(for: .seconds(min(left, waiting ? 8 : 60)))
                if waiting, run.deadline > Date() {
                    do { try await refresh(run) }
                    catch {
                        if !Task.isCancelled {
                            model.message = (error as? StageError)?.errorDescription ?? "Updates paused. Refresh to check this run."
                        }
                    }
                }
            }
        } catch {
            if !Task.isCancelled { model.message = "Updates paused. Refresh to check this run." }
        }
    }

    @MainActor private func finish(_ run: StagingClient.Run) {
        act {
            model.needsRead = true
            let current = try await client.read(run, matching: model.result?.receipt)
            guard let current else { throw StageError.changed }
            if let pet = current.pet, pet.state != .available && pet.state != .unavailable {
                try await client.petAction(run, .remove, scope: pet.scope)
            }
            if current.origin != nil { try await client.hometown(run, save: false) }
            guard let checked = try await client.read(run, matching: current.receipt),
                  checked.origin == nil, checked.pet == nil || checked.pet?.state == .available
                    || checked.pet?.state == .unavailable
            else { throw StageError.response }
            try await client.cleanup(run)
            try await signOut(run)
        }
    }

    private func clearSession() {
        model.screen = .grow
        model.film = .introduction
        model.stickersOpen = false
        model.lid = [:]
        model.paper = [:]
        model.progress = nil
        model.reconcilingEdit = false
        model.confirmPet = false
        model.confirmRemove = false
        model.confirmEnd = false
        model.run = nil
        model.cityDenied = false
        model.submitted = false
        model.result = nil
        model.needsRead = false
        model.password = ""
    }

    @MainActor private func signOut(_ run: StagingClient.Run) async throws {
        clearSession()
        do { try await client.logout(run) }
        catch { model.message = "Signed out on this phone. Server sign-out couldn’t be confirmed." }
    }
}
