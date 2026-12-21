#if DEBUG
import SwiftUI
import UIKit

struct DisneyDesktopBrowserFrame: Decodable {
    let image: String
    let width: Int
    let height: Int
    let origin: String
    let keyboard: String

    var hostname: String? {
        guard !origin.isEmpty else { return nil }
        return URL(string: origin)?.host ?? URL(string: "https://\(origin)")?.host
    }
}

struct DisneyDesktopBrowserInput: Encodable {
    var kind: String
    var x: Int? = nil
    var y: Int? = nil
    var delta: Int? = nil
    var text: String? = nil
    var key: String? = nil
    var keyboard: String? = nil

    static func tap(x: Int, y: Int) -> Self {
        Self(kind: "tap", x: x, y: y)
    }

    static func scroll(delta: Int) -> Self {
        Self(kind: "scroll", delta: delta)
    }

    static func text(_ value: String, keyboard: String) -> Self {
        Self(kind: "text", text: value, keyboard: keyboard)
    }
}

@MainActor
final class DisneyDesktopBrowserModel: ObservableObject, Identifiable {
    let id = UUID()

    @Published var frame: DisneyDesktopBrowserFrame? {
        didSet {
            guard frame?.image != oldValue?.image else { return }
            image = frame.flatMap { Data(base64Encoded: $0.image) }.flatMap { UIImage(data: $0) }
        }
    }
    @Published var isSaving = false
    var sendInput: ((DisneyDesktopBrowserInput) async throws -> Void)?
    fileprivate private(set) var image: UIImage?
}

@MainActor
struct DisneyDesktopBrowserSheet: View {
    @ObservedObject var model: DisneyDesktopBrowserModel
    let onCancel: () -> Void
    @FocusState private var inputFocused: Bool
    @State private var draft = ""
    @State private var sending: Task<Void, Never>?
    @State private var inputFailed = false

    var body: some View {
        NavigationStack {
            content
                .navigationTitle("Disney+")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("Cancel") {
                            closeInput()
                            onCancel()
                        }
                        .disabled(model.isSaving)
                    }
                }
        }
        .interactiveDismissDisabled()
        .onChange(of: inputFocused) { if !$0 { draft = "" } }
        .onChange(of: model.frame?.origin) { _ in clearInput() }
        .onChange(of: model.frame?.keyboard) { _ in clearInput() }
        .onChange(of: model.isSaving) { if $0 { closeInput() } }
        .onDisappear { closeInput() }
    }

    @ViewBuilder
    private var content: some View {
        if model.isSaving {
            ProgressView("Preparing to save…")
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else if let frame = model.frame, let image = model.image, frame.width > 0, frame.height > 0 {
            VStack(spacing: 12) {
                Text(frame.hostname ?? "Offline test session")
                    .font(.footnote)
                    .foregroundStyle(.secondary)
                preview(frame: frame, image: image)
                if inputFailed {
                    Text("Couldn’t send input to the Mac. Try again.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
                if let keyboard = Keyboard(rawValue: frame.keyboard) {
                    keyboardControls(keyboard)
                }
            }
            .padding(.horizontal)
            .padding(.vertical, 8)
        } else {
            ProgressView("Waiting for the Mac browser…")
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
    }

    private func preview(frame: DisneyDesktopBrowserFrame, image: UIImage) -> some View {
        GeometryReader { geometry in
            let scale = min(geometry.size.width / CGFloat(frame.width), geometry.size.height / CGFloat(frame.height))
            if scale > 0 {
                let width = CGFloat(frame.width) * scale
                let height = CGFloat(frame.height) * scale

                Image(uiImage: image)
                    .resizable()
                    .frame(width: width, height: height)
                    .contentShape(Rectangle())
                    .gesture(SpatialTapGesture().onEnded { tap in
                        guard (0..<width).contains(tap.location.x), (0..<height).contains(tap.location.y) else { return }
                        clearInput()
                        send(.tap(x: Int(tap.location.x / scale), y: Int(tap.location.y / scale)))
                    })
                    .simultaneousGesture(DragGesture(minimumDistance: 16).onEnded { drag in
                        let dy = drag.translation.height
                        guard abs(dy) > abs(drag.translation.width) else { return }
                        let delta = min(1_200, max(-1_200, -dy / scale))
                        send(.scroll(delta: Int(delta.rounded())))
                    })
                    .accessibilityLabel("Disney+ browser on your Mac")
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
    }

    private func keyboardControls(_ keyboard: Keyboard) -> some View {
        HStack(spacing: 12) {
            Group {
                if keyboard == .password {
                    SecureField("Password", text: $draft)
                } else {
                    TextField(keyboard.placeholder, text: $draft)
                        .keyboardType(keyboard.inputType)
                }
            }
            .textFieldStyle(.roundedBorder)
            .textInputAutocapitalization(.never)
            .autocorrectionDisabled()
            .focused($inputFocused)
            .submitLabel(.send)
            .onSubmit { sendText(keyboard) }

            Button("Send") { sendText(keyboard) }
                .buttonStyle(.bordered)
                .disabled(draft.isEmpty || sending != nil)
        }
    }

    private func sendText(_ keyboard: Keyboard) {
        guard !draft.isEmpty, model.frame?.keyboard == keyboard.rawValue, sending == nil else { return }
        let input = DisneyDesktopBrowserInput.text(draft, keyboard: keyboard.rawValue)
        clearInput()
        send(input)
    }

    private func send(_ input: DisneyDesktopBrowserInput) {
        guard !model.isSaving, model.frame != nil, sending == nil, let sendInput = model.sendInput else { return }
        inputFailed = false
        sending = Task { @MainActor in
            defer { sending = nil }
            do {
                try await sendInput(input)
            } catch {
                if !Task.isCancelled { inputFailed = true }
            }
        }
    }

    private func clearInput() {
        draft = ""
        inputFocused = false
    }

    private func closeInput() {
        clearInput()
        sending?.cancel()
    }

    private enum Keyboard: String {
        case text, email, password, number, numeric, tel, otp

        var placeholder: String {
            switch self {
            case .email: return "Email"
            case .otp: return "Verification code"
            default: return "Text"
            }
        }

        var inputType: UIKeyboardType {
            switch self {
            case .email: return .emailAddress
            case .number, .numeric, .otp: return .numberPad
            case .tel: return .phonePad
            default: return .default
            }
        }
    }
}
#endif
