#if WRITTEN_CAMPUS_PROFILE
import SwiftUI

/// The same control reappears for an import restored on another phone.
struct CampusProfileControl: View {
    @ObservedObject var viewModel: DistillViewModel
    @ObservedObject private var network = Reachability.shared
    let scope: CampusProfile.Scope
    #if WRITTEN_CAMPUS_STUDENT
    let changeReply: () -> Void
    @State private var disclosure: Bool?
    #endif
    @State private var reviewing = false

    private var progress: CampusProfile.Progress { viewModel.campusProfile.progress(for: scope) }
    private var ready: Bool { viewModel.pendingAnalysis == scope.request && network.isOnline }
    private var canApprove: Bool { ready && scope.supported && progress == .server(.absent) }

    private var message: String {
        if scope.stopping && !network.isOnline { return "Offline. Reconnect to confirm your stop request." }
        if !network.isOnline { return "Reconnect to check your profile." }
        switch progress {
        case .checking: return ready ? "Checking your profile…" : "Waiting for your connections…"
        case .submitting: return "Preparing your import…"
        case .stopping: return "Requesting a stop…"
        case .stopUnconfirmed: return "We couldn’t confirm the stop. Try again."
        case .syncFailed: return "Your uploads aren’t ready. Check your connections."
        case .unknown: return "We couldn’t confirm your profile’s status."
        case .server(.absent):
            if scope.supported { return "Review your sources before starting." }
            #if WRITTEN_CAMPUS_STUDENT
            if scope.sources.contains("health") || scope.sources.contains("location") {
                return "This import includes Health or Location. These connections aren’t part of the campus pilot. Contact the pilot team for help."
            }
            #endif
            return "Some connections are outside this pilot. Contact the pilot team for help."
        case .server(.queued): return "Waiting for analysis to start."
        case .server(.running): return "Written is reading your stories."
        case .server(.complete): return "Checking your finished profile…"
        case .server(.held): return "Analysis is on hold. Check again or stop to change your reply."
        case .server(.revoked): return "Analysis stopped. Save a new reply to start again."
        case .server(.expired): return "Permission for this import expired."
        case .server(.denied), .server(.unavailable): return "Analysis is unavailable right now. Your reply is saved."
        }
    }

    var body: some View {
        content
            .sheet(isPresented: $reviewing) { review }
            .onChange(of: scope) { _ in reviewing = false }
    }

    private var content: some View {
        #if WRITTEN_CAMPUS_STUDENT
        let canStop = viewModel.campusProfile.canStop(scope)
        let expanded = viewModel.campusProfile.personalityExpanded(scope, preference: disclosure)
        let bar = ConnectedBar(modality: .personality, sources: viewModel.connectedSources(for: .personality))
        return VStack(alignment: .leading, spacing: 0) {
            if canStop {
                bar.connectionLabel(accessory: "checkmark")
            } else {
                Button { disclosure = !expanded } label: {
                    bar.connectionLabel(accessory: expanded ? "chevron.up" : "chevron.down")
                        .frame(minHeight: 44)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Connected to Personality")
                .accessibilityValue(expanded ? "Expanded" : "Collapsed")
                .accessibilityHint("Review your sources, check analysis or change your reply")
                .accessibilityIdentifier("campus.personality")
            }
            if expanded {
                VStack(alignment: .leading, spacing: 6) {
                    if !canApprove { status }
                    controls
                }
                .padding(.horizontal, 18)
                .padding(.bottom, 6)
            }
        }
        .connectedBarSurface()
        .foregroundStyle(GardenPalette.ink)
        .onChange(of: scope) { _ in disclosure = nil }
        #else
        return VStack(alignment: .leading, spacing: 8) {
            Text("Private profile").font(.headline)
            status
            controls
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(16)
        .foregroundStyle(GardenPalette.ink)
        .background(GardenPalette.card, in: RoundedRectangle(cornerRadius: 20))
        #endif
    }

    private var status: some View {
        Text(message).font(.subheadline).foregroundStyle(GardenPalette.softInk)
            .fixedSize(horizontal: false, vertical: true)
    }

    private var controls: some View {
        HStack {
            if viewModel.campusProfile.canStop(scope) {
                Button(scope.stopping ? "Retry stop" : "Stop analysis", role: .destructive) {
                    #if WRITTEN_CAMPUS_STUDENT
                    disclosure = true
                    #endif
                    viewModel.stopCampusProfile(scope)
                }
                .disabled(progress == .stopping || (scope.stopping && !network.isOnline))
                .accessibilityIdentifier("campus.stop")
            }
            #if WRITTEN_CAMPUS_STUDENT
            if !viewModel.campusProfile.canStop(scope) {
                Button("Change reply", action: changeReply)
                    .disabled(viewModel.isDistilling || viewModel.isHydrating)
                    .accessibilityIdentifier("campus.changeReply")
            }
            #endif
            if canApprove {
                #if WRITTEN_CAMPUS_STUDENT
                Spacer(minLength: 8)
                #endif
                Button("Review sources") { reviewing = true }
                    #if WRITTEN_CAMPUS_STUDENT
                    .fontWeight(.semibold)
                    #else
                    .buttonStyle(PressShrinkButtonStyle(fill: GardenPalette.ink, foreground: GardenPalette.card))
                    #endif
                    .accessibilityIdentifier("campus.review")
            } else if !scope.stopping && progress != .submitting {
                Spacer(minLength: 8)
                Button("Check now") {
                    #if WRITTEN_CAMPUS_STUDENT
                    disclosure = true
                    #endif
                    viewModel.refreshCampusProfile(scope)
                }
                .disabled(!ready)
                .accessibilityIdentifier("campus.refresh")
            }
        }
        .frame(minHeight: 44)
        #if WRITTEN_CAMPUS_STUDENT
        .font(.subheadline)
        .tint(GardenPalette.ink)
        #endif
    }

    private func sourceLabel(_ source: String) -> String {
        switch source {
        case "chatgpt": return "Personality reply from \(viewModel.personality?.provider.name ?? "your assistant")"
        case "music_library": return "Music library"
        case "location": return "Location"
        default: return Modality.displayName(forSource: source)
        }
    }

    private var review: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Text("Allow cloud analysis?").font(.title2.bold()).accessibilityAddTraits(.isHeader)
                Text("For this import, Written will send your saved reply, connected records and previous confirmations to AWS in the United States. AI models on Amazon Bedrock will create your private Memories and questions and may suggest a hometown.")
                #if WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS
                Text("Luna collects details from your sources. Sol uses them and your earlier answers to understand your profile. Finish any optional questions you want to include before continuing.")
                Text(CampusCorrection.notice)
                #endif
                Text("Permission lasts up to two hours for this import. Your saved data stays in your account after that. You can decline and keep your connections.")
                Text("Sources for this import").font(.headline)
                ForEach(scope.sources, id: \.self) { source in
                    VStack(alignment: .leading, spacing: 4) {
                        Text(sourceLabel(source))
                        #if WRITTEN_CAMPUS_STUDENT
                        if let detail = CampusConnectionReview.details[source] {
                            Text(detail).font(.subheadline).foregroundStyle(GardenPalette.softInk)
                        }
                        #endif
                    }
                }
                if scope.sources.contains("photos") {
                    #if WRITTEN_CAMPUS_STUDENT
                    Text("Only selected photos that are still visible and have finished uploading can be included. The models can read images and text in them.")
                    #else
                    Text("Only visible photos already uploaded when you allow this analysis can be included. The models can read images and text in them.")
                    #endif
                }
                if scope.sources.contains("health") {
                    Text("Includes Apple Health activity summaries and workouts.")
                }
                Text("Tap Stop analysis in Grow to withdraw while work is pending. Requests already sent can’t be recalled. Disconnect all removes imported records and starts file cleanup.")
                    .font(.footnote).foregroundStyle(GardenPalette.softInk)
                Button("Allow this analysis") {
                    guard canApprove else { return }
                    #if WRITTEN_CAMPUS_STUDENT
                    disclosure = true
                    #endif
                    viewModel.approveCampusProfile(scope)
                    reviewing = false
                }
                .buttonStyle(PressShrinkButtonStyle(fill: GardenPalette.ink, foreground: GardenPalette.card))
                .disabled(!canApprove)
                .accessibilityIdentifier("campus.allow")
                Button("Not now") { reviewing = false }
                    .frame(maxWidth: .infinity, minHeight: 44)
                    .accessibilityIdentifier("campus.decline")
            }
            .padding(24)
            .foregroundStyle(GardenPalette.ink)
        }
        .background(GardenPalette.card.ignoresSafeArea())
        .presentationDragIndicator(.visible)
    }
}
#endif

#if WRITTEN_CAMPUS_STUDENT
/// Keep the second step in the existing picker. Only the outer sheet’s
/// onDismiss starts OAuth, system access or the separate photo selection.
struct CampusConnectionPicker: View {
    let modality: Modality
    @ObservedObject var viewModel: DistillViewModel
    let owner: String
    let onChoose: (String) -> Void
    @State private var review: CampusConnectionReview?

    var body: some View {
        if let review {
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    Text("Connect \(Modality.displayName(forSource: review.source))?")
                        .font(.title2.bold()).accessibilityAddTraits(.isHeader)
                    Text(review.records)
                    if review.savesLogin {
                        Text("Written can keep your login in this iPhone’s Keychain for reconnecting. Sign out or use Disconnect all to remove it.")
                    }
                    Text("Written saves imported records and may keep copies of source data with your account in Supabase in the United States. You’ll choose separately whether to use AI to build your profile.")
                    Text("This connection is optional. Disconnect all removes imported records and starts file cleanup.")
                    Link("Privacy Policy", destination: URL(string: "https://written-stl.com/en-us/privacy/")!)
                    Button("Connect and save") {
                        guard !viewModel.isDisconnectingAll,
                              review.canConnect(currentOwner: AccountScope.current,
                                                available: SourceAvailability.sources(for: modality)) else { return }
                        onChoose(review.source)
                    }
                    .buttonStyle(PressShrinkButtonStyle(fill: GardenPalette.ink, foreground: GardenPalette.card))
                    .accessibilityIdentifier("campus.connection.confirm")
                    Button("Back") { self.review = nil }
                        .frame(maxWidth: .infinity, minHeight: 44)
                }
                .padding(24)
                .foregroundStyle(GardenPalette.ink)
            }
            .background(GardenPalette.card.ignoresSafeArea())
            .preferredColorScheme(.light)
            .presentationDetents([.large])
            .presentationDragIndicator(.visible)
        } else {
            let picker = SourcePickerSheet(modality: modality, viewModel: viewModel) { source in
                guard owner == AccountScope.current else { return }
                if source == "photos" {
                    onChoose(source)
                } else {
                    review = CampusConnectionReview(source: source, owner: owner)
                }
            }
            picker.presentationDetents([.height(picker.detentHeight + 32), .large])
        }
    }
}
#endif
