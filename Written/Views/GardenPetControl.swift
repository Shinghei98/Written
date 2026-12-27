#if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
import SwiftUI

/// The server chooses one eligible pet for this notebook. Permission applies
/// only to the exact profile snapshot the owner saw when opting in.
struct GardenPetControl: View {
    let draw: GardenDraw
    @Binding var sticker: GardenPetSticker?
    @Environment(\.scenePhase) private var phase
    @State private var confirmation: GardenPetSticker?
    @State private var operation = Operation()
    @State private var checking = false
    @State private var failed = false

    private struct Operation: Equatable {
        let id = UUID()
        var action = GardenPetSticker.Action.status
        var scope: String?
    }

    var body: some View {
        VStack(spacing: 0) {
            if failed {
                Button("Check pet sticker again") { operation = Operation() }
            } else if let sticker {
                switch sticker.state {
                case .available:
                    Button { confirmation = sticker } label: {
                        Label("Make my pet sticker", systemImage: "pawprint.fill")
                    }
                case .pending:
                    HStack(spacing: 8) {
                        ProgressView().controlSize(.small)
                        Text("Painting your pet…")
                        Button("Cancel") { confirmation = sticker }
                    }
                case .ready:
                    HStack(spacing: 8) {
                        Text(sticker.basis == .portrait ? "Painted from a pet photo" : "Painted from a description")
                        Button("Remove") { confirmation = sticker }
                    }
                case .unavailable:
                    Text("Add a clear pet photo or appearance details in Chewy or PetSmart, then import again.")
                case .failed:
                    Text("We couldn’t finish this sticker. You can try again with a new pet import.")
                }
            }
        }
        .font(.footnote)
        .tint(GardenPalette.ink)
        .foregroundStyle(GardenPalette.ink)
        .buttonStyle(.bordered)
        .controlSize(.regular)
        .disabled(checking)
        .multilineTextAlignment(.center)
        .accessibilityIdentifier("stickers.pet")
        .privacySensitive()
        .confirmationDialog(confirmation?.state == .available ? "Make a pet watercolor?" : "Remove this pet sticker?",
            isPresented: Binding(get: { confirmation != nil }, set: { if !$0 { confirmation = nil } }),
            titleVisibility: .visible, presenting: confirmation) { item in
            if item.state == .available {
                Button("Allow and create") { operation = Operation(action: .request, scope: item.scope) }
            } else {
                Button("Remove", role: .destructive) { operation = Operation(action: .remove, scope: item.scope) }
            }
            Button("Keep as is", role: .cancel) {}
        } message: { item in
            if item.state == .available {
                Text("Written checks your connected Chewy and PetSmart records for a match. OpenAI receives one pet’s appearance and matching profile photo, if available, to check and paint the sticker. Without a photo it uses a description. Only you can see the result unless you share it.")
            } else {
                Text("This stops future processing and removes the watercolor from this notebook across devices. You can’t generate it again for the same import. Requests already sent can’t be recalled.")
            }
        }
        .task(id: phase == .active ? operation.id : nil) {
            guard phase == .active else {
                confirmation = nil
                sticker = nil
                return
            }
            await run(operation)
        }
        .onDisappear { sticker = nil }
    }

    @MainActor private func run(_ request: Operation) async {
        guard !Task.isCancelled, operation.id == request.id else { return }
        failed = false
        checking = true
        defer { if operation.id == request.id { checking = false } }
        do {
            // Resume with a status read after a foreground transition or lost reply.
            if request.action != .status {
                operation.action = .status
                operation.scope = nil
            }
            try await GardenPetSticker.follow(action: request.action, scope: request.scope, fetch: { action, scope in
                guard operation.id == request.id, phase == .active else { throw CancellationError() }
                return try await InternalImport.shared.petSticker(owner: draw.owner, importID: draw.importID,
                                                                  action: action, scope: scope)
            }, receive: { result in
                guard operation.id == request.id, phase == .active else { throw CancellationError() }
                sticker = result
                checking = false
            })
        } catch is CancellationError {
            if !Task.isCancelled, operation.id == request.id { sticker = nil }
        } catch {
            guard !Task.isCancelled, operation.id == request.id else { return }
            sticker = nil
            failed = true
        }
    }
}
#endif
