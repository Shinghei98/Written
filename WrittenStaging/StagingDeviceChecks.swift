#if WRITTEN_STAGING && DEBUG
import SwiftUI
import UserNotifications

/// No authentication, push token, real import, order or automatic external handoff.
struct StagingDeviceChecks: View {
    @EnvironmentObject private var probe: StagingGrowProbe
    @Environment(\.dynamicTypeSize) private var type
    @State private var story: UIImage?
    @State private var stickerPage = true
    @State private var handoff = ""
    private var check: StagingGrowCheck { probe.check }

    var body: some View {
        List {
            Section("Offline sample") {
                NavigationLink("Preview ambiguity cards") { StagingAnchorPreview() }
                    .disabled(check != .idle)
            }
            Section("Grow progress") {
                NavigationLink("Preview Grow subtitles") { StagingGrowSubtitlePreview() }
                    .disabled(check != .idle)
            }
            Section("Grow alerts") {
                Text("Finish a sample Apple Music connection here, or arm it and swipe Home. Only the background check should say “Media connected”.")
                Button("Finish while open") { probe.finish(background: false) }
                    .disabled(check != .idle)
                Toggle("Simulate 2 seconds of work after leaving", isOn: $probe.simulateWork)
                    .disabled(check != .idle)
                Text(probe.simulateWork ? "Finish after two seconds in the background and alert immediately."
                                  : "Finish as you swipe Home. Expect one alert about a second later.")
                    .font(.footnote).foregroundStyle(.secondary)
                Button(check == .armed ? "Cancel background check" : "Arm background check") {
                    probe.toggleArm()
                }
                .disabled(check != .idle && check != .armed)
                if check == .armed {
                    Text("Swipe Home now. Wait for the alert before returning.").bold()
                }
                Button("Recheck delivery") { Task { await probe.inspect() } }
                    .disabled(check != .idle)
                Text(probe.result.isEmpty ? "No test result yet." : probe.result).font(.callout)
                if let observedAway = probe.observedAway {
                    Text(observedAway ? "Confirmed in Notification Center while away."
                                      : "Not observed in Notification Center while away.")
                        .font(.callout)
                }
                if let inCenter = probe.inCenter {
                    Text(inCenter ? "This alert is in Notification Center."
                                  : "This alert is absent from Notification Center. It may already have been opened or cleared.")
                        .font(.callout)
                }
                if let settings = probe.settings {
                    Text(probe.summary(settings)).font(.footnote).foregroundStyle(.secondary)
                }
            }
            Section("Instagram Story") {
                Text("Preview the Nomad card above either page. Discard the draft in Instagram without sharing it.")
                Picker("Notebook page", selection: $stickerPage) {
                    Text("Note").tag(false)
                    Text("Stickers").tag(true)
                }
                .pickerStyle(.segmented)
                .disabled(check != .idle)
                .onChange(of: stickerPage) { _ in if story != nil { preview() } }
                Button("Preview sample") { preview() }.disabled(check != .idle)
                if let story {
                    Image(uiImage: story).resizable().scaledToFit().frame(maxHeight: 240)
                        .accessibilityLabel(stickerPage
                            ? "Nomad card above the stickers, including Tokyo and the corgi"
                            : "Nomad card above the handwritten note")
                    Button("Open draft in Instagram") {
                        Task {
                            let opened = await GardenStickerExport.openInstagram(story)
                            handoff = opened ? "Instagram opened. No order was created." : "Couldn’t open Instagram Stories."
                        }
                    }
                    .disabled(check != .idle)
                }
                if !handoff.isEmpty { Text(handoff).font(.callout) }
            }
            Section("Sticker labels") {
                NavigationLink("Check Music and Hobby") { StagingStickerLabels() }
                    .disabled(check != .idle)
            }
        }
        .navigationTitle("Device checks")
        .navigationBarTitleDisplayMode(.inline)
        .task { await probe.inspect() }
    }

    @MainActor private func preview() {
        // Keep the fictional pet local to this sample. A signed-in notebook
        // must only show the watercolor authorized for that import.
        story = nil
        guard let url = Bundle.main.url(forResource: "sample-corgi", withExtension: "bin"),
              let png = try? Data(contentsOf: url) else {
            handoff = "The sample corgi is missing from this build."
            return
        }
        let book = GardenReading(identity: .nomad, highlights: [],
                                 originStamp: GardenOriginStamp(rawValue: "Tokyo"), petWatercolor: png)
        let stickers = GardenSticker.collection(book)
        guard stickers.map(\.layout) == [.toon, .origin, .pet] else {
            handoff = "Couldn’t load all three sample stickers."
            return
        }
        let image = GardenStickerExport.image(reading: book, stickers: stickers,
            positions: [:], stickerPage: stickerPage, bookSize: CGSize(width: 350, height: 450), typeSize: type)
        guard let image, image.cgImage?.width == 1080, image.cgImage?.height == 1920 else {
            handoff = "Unexpected Story size."
            return
        }
        story = image
        handoff = stickerPage ? "Nomad and 3 stickers · 1080 × 1920 px" : "Nomad and note · 1080 × 1920 px"
    }
}

/// Display the actual Grow header without starting an import or signing in.
struct StagingGrowSubtitlePreview: View {
    @State private var phase: StoryPhase? = .gathering
    @State private var source: Modality = .media
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    var body: some View {
        ScrollView {
            VStack(spacing: 16) {
                Group {
                    if let phase {
                        GardenProgressHeader(phase: phase, isVisible: true, pulse: !reduceMotion)
                    } else {
                        GardenProgressHeader(modality: source, isVisible: true, progress: 1.0 / 3)
                    }
                }
                .frame(height: 180, alignment: .top)
                .padding(.horizontal, 24)
                .padding(.top, 8)

                RoseGarden(skeleton: TreeSkeleton(branches: [], leaves: [], maxDepth: 1, illustrated: .sapling),
                           growth: 1, stage: phase == nil ? .sapling : .bud, topGap: 12)
                    .aspectRatio(1, contentMode: .fit)
                    .frame(maxWidth: 350)
                    .scaleEffect(phase == nil ? 0.78 : 1, anchor: .bottom)
                    .accessibilityHidden(true)

                Menu {
                    Section("Connections") {
                        ForEach(Modality.allCases.filter { $0 != .personality }) { modality in
                            Button(modality.label) {
                                source = modality
                                phase = nil
                            }
                        }
                    }
                    Section("Personality") {
                        ForEach(1...StepProgressBar.stops, id: \.self) { step in
                            if let story = StoryPhase(rawValue: step) {
                                Button(story.title) { phase = story }
                            }
                        }
                    }
                } label: {
                    Label("Change stage", systemImage: "chevron.up.chevron.down")
                }
                .buttonStyle(.borderedProminent)
                .accessibilityIdentifier("stage.grow.subtitles")
                Text("Offline preview · Changes every 4 seconds")
                    .font(.footnote).foregroundStyle(GardenPalette.muted)
                    .padding(.bottom)
            }
            .frame(maxWidth: .infinity)
        }
        .background(GardenPalette.parchment.ignoresSafeArea())
        .tint(GardenPalette.ink)
        .navigationTitle("Grow subtitles")
        .navigationBarTitleDisplayMode(.inline)
        .preferredColorScheme(.light)
    }
}

/// The app owns this one-shot check. Navigating away or a SwiftUI view
/// replacement must not discard the armed event before UIKit backgrounds.
@MainActor final class StagingGrowProbe: NSObject, ObservableObject {
    private let alerts = GrowNotifications()
    private let owner = "staging-device-check"
    private var latestID: String?
    private var sampleID = UUID()
    @Published private(set) var check = StagingGrowCheck.idle
    @Published private(set) var settings: UNNotificationSettings?
    @Published private(set) var inCenter: Bool?
    @Published private(set) var observedAway: Bool?
    @Published private(set) var result = ""
    @Published var simulateWork = false

    override init() {
        super.init()
        let lifecycle = NotificationCenter.default
        lifecycle.addObserver(self, selector: #selector(leaving(_:)),
                              name: UIApplication.didEnterBackgroundNotification, object: nil)
        lifecycle.addObserver(self, selector: #selector(returning(_:)),
                              name: UIApplication.willEnterForegroundNotification, object: nil)
        lifecycle.addObserver(self, selector: #selector(resumed(_:)),
                              name: UIApplication.didBecomeActiveNotification, object: nil)
    }

    func toggleArm() {
        if check == .armed {
            check = .idle
            result = "Cancelled."
            print("[GrowCheck] cancelled by button")
            return
        }
        guard check == .idle else { return }
        check = .requesting
        result = ""
        latestID = nil
        inCenter = nil
        observedAway = nil
        sampleID = UUID()
        Task { await arm() }
    }

    @objc private func returning(_ notification: Notification) {
        alerts.returned()
    }

    private func arm() async {
        do {
            let granted = try await UNUserNotificationCenter.current()
                .requestAuthorization(options: [.alert, .sound])
            guard check == .requesting else { return }
            check.permission(granted: granted, active: UIApplication.shared.applicationState == .active)
            print("[GrowCheck] permission=\(granted) check=\(check) simulatedWork=\(simulateWork)")
            result = granted ? "Waiting for the Home screen."
                             : "Permission denied. Check Written Staging in Settings → Notifications."
        } catch {
            check = .idle
            result = "Couldn’t check notification permission."
        }
        await inspect()
    }

    @objc private func resumed(_ notification: Notification) {
        print("[GrowCheck] active check=\(check)")
        alerts.returned()
        if check == .simulating { result = "Returned before the sample finished. No alert sent." }
        check.becameActive()
        if latestID != nil { Task { await inspect() } }
    }

    @objc private func leaving(_ notification: Notification) {
        print("[GrowCheck] leaving background=\(UIApplication.shared.applicationState == .background) check=\(check)")
        guard UIApplication.shared.applicationState == .background,
              check.takeBackgroundEvent(simulateWork: simulateWork) else { return }
        _ = alerts.enteredBackground(owner: owner)
        guard simulateWork else { finish(background: true); return }
        // The optional work runs long enough to be outside the Home transition.
        let sample = sampleID
        let work = StagingAlertDelivery()
        Task { @MainActor in
            defer { work.end() }
            try? await Task.sleep(for: .seconds(2))
            guard sampleID == sample, check.finishSample(stillAway:
                !Task.isCancelled && work.active && UIApplication.shared.applicationState == .background)
            else { return }
            finish(background: true)
        }
    }

    func finish(background: Bool) {
        latestID = nil
        inCenter = nil
        observedAway = nil
        alerts.enable(for: owner)
        guard let event = StagingGrowCheck.musicSample() else {
            check = .idle
            result = "Missing sample connection."
            return
        }
        guard let request = alerts.request(event, owner: owner, visibility: background ? .background : .active) else {
            check = .idle
            result = background ? "No request was generated." : "No banner requested while open."
            return
        }
        guard background else {
            result = "Unexpected request while open. Nothing was sent."
            return
        }
        result = "Sending a local alert…"
        let delivery = StagingAlertDelivery()
        let id = request.identifier
        let crossing = request.trigger != nil
        print("[GrowCheck] submitting transition=\(crossing) runtime=\(delivery.active)")
        Task { @MainActor in
            defer { delivery.end(); check = .idle }
            let center = UNUserNotificationCenter.current()
            guard UIApplication.shared.applicationState == .background else {
                alerts.returned()
                result = "Returned before submission. No alert sent."
                return
            }
            do {
                try await center.add(request)
            } catch {
                alerts.submissionFinished(id: id, accepted: false)
                result = "iOS rejected the alert (\((error as NSError).code))."
                print("[GrowCheck] rejected code=\((error as NSError).code)")
                return
            }
            guard alerts.submissionFinished(id: id, accepted: true) else {
                result = "Returned before iOS confirmed the request. Cancelled any pending alert."
                print("[GrowCheck] returned during submission")
                return
            }
            latestID = id
            result = crossing ? "iOS accepted the one-second Home transition alert."
                              : "iOS accepted the immediate alert."
            let pending = await center.pendingNotificationRequests()
            print("[GrowCheck] accepted pending=\(pending.contains { $0.identifier == id })")
            for _ in 0..<(crossing ? 12 : 6) {
                guard delivery.active, UIApplication.shared.applicationState == .background else { break }
                try? await Task.sleep(for: .milliseconds(250))
                let delivered = await center.deliveredNotifications()
                guard UIApplication.shared.applicationState == .background else { break }
                observedAway = delivered.contains { $0.request.identifier == id }
                if observedAway == true { break }
            }
            print("[GrowCheck] deliveredWhileAway=\(String(describing: observedAway))")
            if UIApplication.shared.applicationState == .active { await inspect() }
        }
    }

    func inspect() async {
        let center = UNUserNotificationCenter.current()
        settings = await center.notificationSettings()
        if let id = latestID {
            let delivered = await center.deliveredNotifications()
            if id == latestID { inCenter = delivered.contains { $0.request.identifier == id } }
        }
        if let settings {
            print("[GrowCheck] \(summary(settings)) currentCheck=\(check) inCenter=\(String(describing: inCenter))")
        }
    }

    func summary(_ settings: UNNotificationSettings) -> String {
        let permission: String
        switch settings.authorizationStatus {
        case .notDetermined: permission = "Permission not requested"
        case .denied: permission = "Permission denied"
        case .authorized: permission = "Permission granted"
        case .provisional: permission = "Quiet delivery"
        case .ephemeral: permission = "Temporary permission"
        @unknown default: permission = "Unknown permission"
        }
        var lines = [permission]
        if settings.authorizationStatus != .notDetermined {
            lines.append(settings.alertSetting == .enabled && settings.alertStyle != .none ? "Banners on" : "Banners off")
            lines.append(settings.notificationCenterSetting == .enabled ? "Notification Center on" : "Notification Center off")
            if settings.scheduledDeliverySetting == .enabled { lines.append("Scheduled Summary on") }
        }
        return lines.joined(separator: " · ")
    }
}

private struct StagingStickerLabels: View {
    @State private var labels: StagingStickerCheck?
    @State private var failed = false

    var body: some View {
        List {
            Text("This sample uses six jazz tracks, two folk tracks and an interest in making henna designs. Your own library and answers stay private.")
            if let labels {
                Section("Music") {
                    LabeledContent("Genre", value: labels.music ?? "No selection")
                    if let music = labels.music {
                        GardenSticker.music(music).printedArtwork
                            .frame(width: 120, height: 120).accessibilityLabel(music)
                    }
                }
                Section("Hobby") {
                    LabeledContent("Apple Intelligence", value: labels.modelAvailable ? "Available" : "Unavailable")
                    LabeledContent("Device result", value: labels.hobby ?? "No selection")
                    LabeledContent("Forced fallback", value: labels.fallback ?? "No selection")
                    if let hobby = labels.hobby {
                        GardenSticker.hobby(hobby).printedArtwork
                            .frame(width: 146, height: 120).accessibilityLabel(hobby)
                    }
                }
            } else if failed {
                Text("The sample could not be read.")
            } else {
                ProgressView("Checking sample labels…")
            }
        }
        .navigationTitle("Music and Hobby")
        .task {
            do { labels = try await StagingStickerCheck.run() }
            catch is CancellationError { return }
            catch { failed = true }
        }
    }
}

/// Bound the diagnostic to the sample work and brief delivery observation.
@MainActor private final class StagingAlertDelivery {
    private var id: UIBackgroundTaskIdentifier = .invalid
    var active: Bool { id != .invalid }

    init() {
        id = UIApplication.shared.beginBackgroundTask(withName: "staging-grow-alert") { [weak self] in
            Task { @MainActor in self?.end() }
        }
    }

    func end() {
        guard id != .invalid else { return }
        UIApplication.shared.endBackgroundTask(id)
        id = .invalid
    }
}
#endif
