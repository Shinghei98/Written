import SwiftUI
import UIKit

struct PersonalityPickerSheet: View {
    @ObservedObject var viewModel: DistillViewModel
    let onImport: (PersonalityProvider, ChatGPTImport.Document) async throws -> Void
    @State private var selection: PersonalityProvider?

    var body: some View {
        if let provider = selection {
            PersonalityImportSheet(provider: provider, onBack: { selection = nil }) { reply in
                try await onImport(provider, reply)
            }
            .id(provider)
        } else {
            let picker = SourcePickerSheet(modality: .personality, viewModel: viewModel) { source in
                selection = PersonalityProvider(rawValue: source)
            }
            picker.presentationDetents([.height(picker.detentHeight)])
        }
    }
}

/// Read the clipboard only when the user taps Paste.
private struct PersonalityImportSheet: View {
    let provider: PersonalityProvider
    let onBack: () -> Void
    let onImport: (ChatGPTImport.Document) async throws -> Void

    @Environment(\.dismiss) private var dismiss
    @State private var opened = false
    @State private var errorMessage: String?
    @State private var isSaving = false

    private var instructions: String {
        #if WRITTEN_CAMPUS_STUDENT
        if opened { return "Copy the reply you want to save from \(provider.name)." }
        return "We’ll fill in the prompt. Tap Send in \(provider.name), copy your reply, then come back here."
        #else
        if opened { return "Copy your reply in \(provider.name), then tap Paste here to connect." }
        return "We’ll fill in the prompt. Tap Send in \(provider.name), copy the reply, then come back and tap Paste."
        #endif
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                HStack(alignment: .top) {
                    Button(action: onBack) {
                        Image(systemName: "chevron.left")
                            .font(.system(size: 16, weight: .medium))
                            .frame(width: 44, height: 44)
                            .contentShape(Rectangle())
                    }
                    .accessibilityLabel("Back to Personality")
                    .accessibilityIdentifier("personality.back")
                    Spacer()
                    marks
                    Spacer()
                    Button { dismiss() } label: {
                        Image(systemName: "chevron.down")
                            .font(.system(size: 15, weight: .medium))
                            .frame(width: 44, height: 44)
                            .background(GardenPalette.ink.opacity(0.05), in: Circle())
                            .contentShape(Rectangle())
                    }
                    .accessibilityLabel("Close")
                    .accessibilityIdentifier("\(provider.rawValue).cancel")
                }
                VStack(alignment: .leading, spacing: 8) {
                    Text(provider.name)
                        .font(.title2.weight(.semibold))
                        .accessibilityAddTraits(.isHeader)
                    Text(instructions)
                        .font(.body)
                        .foregroundStyle(GardenPalette.softInk)
                        .fixedSize(horizontal: false, vertical: true)
                }

                #if WRITTEN_CAMPUS_STUDENT
                Text("Paste and save uploads your reply to your Written account in Supabase in the United States. Remove sensitive details or the writing guide in section 3 before copying.")
                Text("You’ll review AI analysis separately in Grow. Use Disconnect all to remove your imports.")
                    .font(.subheadline)
                    .foregroundStyle(GardenPalette.softInk)
                #endif

                if let errorMessage {
                    Label(errorMessage, systemImage: "exclamationmark.circle")
                        .font(.subheadline.weight(.medium))
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityIdentifier("\(provider.rawValue).error")
                }

                if isSaving {
                    ProgressView("Connecting…")
                        .frame(maxWidth: .infinity, minHeight: 56)
                        .tint(GardenPalette.gold)
                } else if opened {
                    pasteButton
                    openButton
                } else {
                    openButton
                    pasteButton
                }

                #if !WRITTEN_CAMPUS_STUDENT
                Label("Written saves your reply privately. You can remove the writing guide in section 3 before pasting.", systemImage: "lock.fill")
                    .font(.footnote)
                    .foregroundStyle(GardenPalette.muted)
                    .fixedSize(horizontal: false, vertical: true)
                #endif
            }
            .foregroundStyle(GardenPalette.ink)
            .padding(22)
            .disabled(isSaving)
        }
        .interactiveDismissDisabled(isSaving)
        .background(GardenPalette.card.ignoresSafeArea())
        .preferredColorScheme(.light)
        #if WRITTEN_CAMPUS_STUDENT
        .presentationDetents([.large])
        #else
        .presentationDetents([.height(errorMessage == nil ? 420 : 494), .large])
        #endif
        .presentationDragIndicator(.hidden)
    }

    private var marks: some View {
        HStack(spacing: -18) {
            AppMark(source: provider.rawValue, diameter: 58)
                .rotationEffect(.degrees(-8))
                .zIndex(1)
            Image("WrittenLogo")
                .resizable()
                .interpolation(.high)
                .frame(width: 58, height: 58)
                .clipShape(RoundedRectangle(cornerRadius: 14, style: .continuous))
                .rotationEffect(.degrees(8))
                .offset(y: -4)
        }
        .padding(.vertical, 7)
        .padding(.leading, 4)
        .shadow(color: .black.opacity(0.09), radius: 4, y: 2)
        .accessibilityHidden(true)
    }

    private var openButton: some View {
        Button(action: openProvider) {
            Label("Open \(provider.name)", systemImage: "arrow.up.right")
        }
        .buttonStyle(PressShrinkButtonStyle(
            fill: opened ? .clear : GardenPalette.ink,
            foreground: opened ? GardenPalette.gold : GardenPalette.card,
            font: .body.weight(.semibold), minHeight: 48
        ))
        .accessibilityIdentifier("\(provider.rawValue).open")
    }

    private var pasteLabel: LocalizedStringKey {
        #if WRITTEN_CAMPUS_STUDENT
        return "Paste and save"
        #else
        return "Paste"
        #endif
    }

    private var pasteButton: some View {
        Button {
            guard !isSaving else { return }
            #if DEBUG && WRITTEN_PHONE_TIMING
            PhoneCardClock.beginPaste()
            #endif
            // Read once inside the user's tap. A sheet refresh during an
            // asynchronous item-provider callback could lose the reply.
            pasteReply(UIPasteboard.general.string)
        } label: {
            Label(pasteLabel, systemImage: "doc.on.clipboard")
                .frame(maxWidth: .infinity, minHeight: 48)
                .contentShape(Rectangle())
        }
        .buttonStyle(PressShrinkButtonStyle(
            fill: opened ? GardenPalette.ink : GardenPalette.card,
            foreground: opened ? GardenPalette.card : GardenPalette.gold,
            font: .body.weight(.semibold), minHeight: 48
        ))
        .overlay { if !opened { Capsule().stroke(GardenPalette.gold.opacity(0.45)).allowsHitTesting(false) } }
        .accessibilityHint("Imports the copied \(provider.name) reply into your private profile.")
        .accessibilityIdentifier("\(provider.rawValue).paste")
    }

    private func pasteReply(_ reply: String?) {
        guard !isSaving else { return }
        guard let reply, !reply.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            #if DEBUG && WRITTEN_PHONE_TIMING
            PhoneCardClock.stage(.noText)
            #endif
            errorMessage = "Couldn’t paste any text. Copy the full reply in \(provider.name), then tap Paste."
            return
        }
        connect(reply)
    }

    private func openProvider() {
        errorMessage = nil
        #if DEBUG && targetEnvironment(simulator)
        if DebugLaunch.personalityFixture != nil {
            opened = true
            return
        }
        #endif
        UIApplication.shared.open(provider.draftURL, options: [.universalLinksOnly: true]) { success in
            opened = true
            guard !success else { return }
            UIPasteboard.general.setObjects([ChatGPTImport.prompt as NSString], localOnly: true, expirationDate: nil)
            errorMessage = "Prompt copied. Paste it into a new chat and tap Send."
            UIApplication.shared.open(provider.newChatURL) { openedBrowser in
                if !openedBrowser {
                    errorMessage = "Prompt copied. Open \(provider.name) and paste it in a new chat."
                }
            }
        }
    }

    private func connect(_ reply: String) {
        guard !isSaving else { return }
        errorMessage = nil
        isSaving = true
        Task { @MainActor in
            do {
                let document = try ChatGPTImport.parse(reply)
                #if DEBUG && WRITTEN_PHONE_TIMING
                PhoneCardClock.stage(.parsed)
                #endif
                try await onImport(document)
                dismiss()
            } catch {
                #if DEBUG && WRITTEN_PHONE_TIMING
                if let issue = error as? ChatGPTImport.ImportError {
                    PhoneCardClock.stage(issue == .promptOnly ? .prompt : .formatError)
                } else {
                    PhoneCardClock.stage(.saveError)
                }
                #endif
                isSaving = false
                errorMessage = error.localizedDescription
            }
        }
    }
}

