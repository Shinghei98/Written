#if WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS
import SwiftUI

/// Keep pending checks in Grow while the student connects another app.
struct CampusAnchorControl: View {
    @ObservedObject var viewModel: DistillViewModel
    let offer: CampusAnchor
    @ObservedObject private var auth = SupabaseAuth.shared
    @ObservedObject private var network = Reachability.shared
    @Environment(\.scenePhase) private var scenePhase
    @State private var presented = false
    @State private var result: CampusAnchor.Result?
    @State private var action: CampusAnchor.Action?
    @State private var generation = UUID()
    @State private var failed = false
    @State private var departure: PersonalityAnswer?

    private var name: String {
        offer.source == "music_library" ? "Music library" : Modality.displayName(forSource: offer.source)
    }

    private var current: Bool {
        auth.userID == offer.owner && AccountScope.current == offer.owner && !viewModel.isDisconnectingAll
            && viewModel.campusAnchors.offers.contains(offer)
    }

    private var work: UUID? {
        current && network.isOnline && scenePhase == .active && action != nil && !failed ? generation : nil
    }

    private var finished: Bool {
        result == .complete || result == .unavailable || result == .revoked
    }

    private var message: String {
        if finished {
            if result == .complete { return "You’re all set. No more questions for now." }
            if result == .revoked { return "Analysis stopped." }
            return "Questions are unavailable. You can keep going."
        }
        if !network.isOnline { return "You’re offline. Reconnect to continue." }
        if failed { return action == .stop ? "Couldn’t confirm the stop." : "Couldn’t confirm the last step." }
        if action == .stop { return "Stopping analysis…" }
        if action != nil { return "Preparing questions…" }
        if case .ready = result { return "Your questions are ready." }
        return "A few optional questions can help personalize your profile."
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("\(name) connected").font(.headline)
            Text(message).font(.subheadline).foregroundStyle(GardenPalette.softInk)
                .fixedSize(horizontal: false, vertical: true)
            HStack {
                if finished {
                    Button("Continue", action: dismiss)
                } else {
                    Button(result == nil && action == nil ? "Try questions" : "Open") { presented = true }
                        .bold().accessibilityIdentifier("campus.anchors.open")
                    Spacer()
                    if action == nil {
                        Button(result == nil ? "Skip" : "Finish", action: dismiss)
                            .accessibilityIdentifier("campus.anchors.skip")
                    } else {
                        stop
                    }
                }
            }
            .frame(minHeight: 44)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(16)
        .foregroundStyle(GardenPalette.ink)
        .background(GardenPalette.card, in: RoundedRectangle(cornerRadius: 20))
        .sheet(isPresented: $presented) {
            if current {
                if case let .ready(run, question) = result, action == nil || departure != nil {
                    PersonalitySwipeView(review: PersonalityReview(
                        importID: run, number: 1, total: 1, question: question,
                        nextIfNo: nil, nextIfYes: nil, nextIfNeutral: nil,
                        failed: false, departing: departure,
                        answer: { answer in
                            guard action == nil, result == .ready(run, question) else { return }
                            submit(.answer(run, question.id, answer))
                        }, close: { presented = false }, sourceName: name
                    ))
                    .id(question.id)
                    .interactiveDismissDisabled()
                } else {
                    details
                }
            }
        }
        .onChange(of: current) { if !$0 { presented = false } }
        .onChange(of: viewModel.questionRevision) { _ in
            // Let the next connection take this space. Keep pending checks
            // reachable so they can still be answered or stopped.
            if !presented && (finished || (result == nil && action == nil)) { dismiss() }
        }
        .task(id: work) { if let work { await process(work) } }
    }

    private var details: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Text("\(name) questions").font(.title2.bold()).accessibilityAddTraits(.isHeader)
                if action == nil && result == nil {
                    Text("Allow Written to send your saved \(name) records to Amazon Bedrock in the US? Luna collects details from this app. Sol uses them to suggest up to three questions that could help clarify your profile.")
                    Text(CampusConnectionReview.details[offer.source] ?? "")
                    Text("Permission lasts up to two hours. Written saves your answers privately and can use them for your full profile if you approve that separately. Choose “I don’t care” to skip a question.")
                    Text(CampusCorrection.notice)
                    Text("Stopping pending analysis removes corrections from this round. Requests already sent can’t be recalled. Disconnect all removes imported records and starts file cleanup.")
                    if !network.isOnline { Text(message) }
                    Button("Allow and continue") { submit(.request) }
                        .buttonStyle(PressShrinkButtonStyle(fill: GardenPalette.ink, foreground: GardenPalette.card))
                        .disabled(!network.isOnline)
                        .accessibilityIdentifier("campus.anchors.allow")
                    Button("Skip questions", action: dismiss).frame(maxWidth: .infinity, minHeight: 44)
                } else {
                    Text(message)
                    if finished {
                        Button("Continue", action: dismiss).frame(minHeight: 44)
                    } else {
                        if failed && action != .stop {
                            Button("Check again") { submit(.status) }.disabled(!network.isOnline)
                        }
                        HStack {
                            Button("Back to Grow") { presented = false }
                            Spacer()
                            stop
                        }
                        .frame(minHeight: 44)
                    }
                }
            }
            .padding(24)
            .foregroundStyle(GardenPalette.ink)
        }
        .background(GardenPalette.card.ignoresSafeArea())
    }

    private var stop: some View {
        StopButton(name: name, retry: action == .stop && failed) {
            if action != nil { submit(.stop) }
        }
        .disabled(!network.isOnline || (!failed && (action == .stop || result != .waiting)))
    }

    private struct StopButton: View {
        let name: String
        let retry: Bool
        let confirm: () -> Void
        @State private var confirming = false

        var body: some View {
            Button(retry ? "Retry stop" : "Stop analysis", role: .destructive) { confirming = true }
                .confirmationDialog("Stop analysis for \(name)?", isPresented: $confirming, titleVisibility: .visible) {
                    Button("Stop this round", role: .destructive, action: confirm)
                    Button("Cancel", role: .cancel) {}
                } message: {
                    Text("This removes answers from this round only. Earlier corrections stay saved. Requests already sent can’t be recalled.")
                }
        }
    }

    private func dismiss() {
        presented = false
        if current { viewModel.dismissAnchor(offer) }
    }

    private func submit(_ next: CampusAnchor.Action) {
        guard current else { return }
        if next == .request { guard action == nil, result == nil, network.isOnline else { return } }
        if case let .answer(_, _, answer) = next, network.isOnline { departure = answer }
        action = next
        failed = false
        generation = UUID()
    }

    @MainActor
    private func process(_ token: UUID) async {
        guard token == work, let next = action else { return }
        // An interrupted write is reconciled with a read. Never replay
        // permission or a swipe just because the app returned to the foreground.
        if next != .stop { action = .status }
        do {
            async let response = offer.call(next)
            if departure != nil {
                try await Task.sleep(for: .seconds(PersonalityReview.duration))
                departure = nil
            }
            result = nil
            var value = try await response
            var polls = 0
            while value == .waiting && work == token {
                result = .waiting
                polls += 1
                try await Task.sleep(for: .seconds(CampusProfile.pollDelay(queuedChecks: polls)))
                guard work == token else { return }
                value = try await offer.call(.status)
            }
            guard work == token else { return }
            if next == .stop && value != .revoked && value != .complete { throw URLError(.badServerResponse) }
            result = value
            action = nil
        } catch {
            guard generation == token else { return }
            departure = nil
            if !Task.isCancelled { failed = true }
        }
    }
}
#endif
