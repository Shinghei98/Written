#if WRITTEN_PRIVATE_SOL
import SwiftUI

// The private target ships the garden artwork without the full app's tree
// models, source registry or account configuration.
private enum PrivateGarden {
    static let parchment = Color(red: 0.953, green: 0.937, blue: 0.914)
    static let card = Color(red: 0.988, green: 0.980, blue: 0.965)
    static let ink = Color(red: 0.102, green: 0.102, blue: 0.094)
    static let softInk = Color(red: 0.35, green: 0.34, blue: 0.32)
    static let gold = Color(red: 0.549, green: 0.478, blue: 0.333)
    static let badgeGold = Color(red: 0.831, green: 0.667, blue: 0.212)
    static let connectedBorder = gold.opacity(0.22)
}

/// Only the paired interview is reachable in this build. The session owns all
/// navigation, including the decision that a complete deck is ready to use.
@MainActor
struct PrivateSolGrowView: View {
    @ObservedObject var model: PrivateSolModel
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var scenePhase
    @State private var invitation = ""
    @State private var confirmingDisconnect = false

    private var source: PrivateSolSource? {
        model.sources.indices.contains(model.index) ? model.sources[model.index] : nil
    }

    var body: some View {
        VStack(spacing: 14) {
            header
            switch model.phase {
            case .ready:
                if let deck = model.deck, deck.source == source?.id, let card = deck.current {
                    PrivateSolQuestion(card: card, number: deck.answers.count + 1) { answer in
                        model.swipe(ticket: deck.ticket, id: card.id, choice: answer.rawValue)
                    }
                    // Node IDs are local to a delivery. Reset gesture and disclosure
                    // state even if another source starts with the same node ID.
                    .id("\(deck.ticket)/\(card.id)")
                } else {
                    VStack(spacing: 20) {
                        title("This interview is unavailable")
                        primary("Disconnect", id: "leave", action: model.disconnect)
                    }
                    .frame(maxHeight: .infinity)
                }
            default:
                GeometryReader { space in
                    ScrollView {
                        VStack(spacing: 20) {
                            stage(height: space.size.height)
                        }
                        .frame(maxWidth: .infinity, minHeight: space.size.height)
                    }
                    .scrollDismissesKeyboard(.interactively)
                }
            }
        }
        .padding(.horizontal, 20)
        .padding(.bottom, 12)
        .frame(maxWidth: 540)
        .frame(maxWidth: .infinity)
        .font(BrandFont.body(17))
        .multilineTextAlignment(.center)
        .foregroundStyle(PrivateGarden.ink)
        .background(PrivateGarden.parchment.ignoresSafeArea())
        .preferredColorScheme(.light)
        .accessibilityHidden(scenePhase != .active)
        .overlay {
            if scenePhase != .active { PrivateGarden.parchment.ignoresSafeArea() }
        }
        .confirmationDialog("Disconnect this interview?", isPresented: $confirmingDisconnect, titleVisibility: .visible) {
            Button("Disconnect", role: .destructive, action: model.disconnect)
                .accessibilityIdentifier("privateSol.confirmDisconnect")
            Button("Cancel", role: .cancel) {}
        }
    }

    private var header: some View {
        VStack(spacing: 6) {
            HStack(spacing: 10) {
                if let source {
                    Image(systemName: source.id == "combined" ? "brain.head.profile" : "leaf.fill")
                        .foregroundStyle(PrivateGarden.gold)
                        .accessibilityHidden(true)
                    Text(verbatim: source.name)
                        .font(BrandFont.body(19).bold())
                        .multilineTextAlignment(.leading)
                        .accessibilityAddTraits(.isHeader)
                        .accessibilityIdentifier("privateSol.source")
                    Spacer(minLength: 0)
                    Text("\(model.index + 1) / \(model.sources.count)")
                        .font(BrandFont.body(14).bold())
                        .foregroundStyle(PrivateGarden.softInk)
                        .accessibilityLabel("Stage \(model.index + 1) of \(model.sources.count)")
                } else {
                    Image("WrittenSignature")
                        .resizable().scaledToFit()
                        .frame(width: 86, height: 54)
                        .accessibilityLabel("Written")
                }
                switch model.phase {
                case .unpaired, .pairing, .complete: EmptyView()
                default:
                    Button { confirmingDisconnect = true } label: {
                        Image(systemName: "xmark")
                            .font(.body.weight(.medium))
                            .frame(width: 44, height: 44)
                            .contentShape(Circle())
                    }
                    .accessibilityLabel("Disconnect interview")
                    .accessibilityIdentifier("privateSol.disconnect")
                }
            }
            if !model.sources.isEmpty {
                ProgressView(value: Double(model.index), total: Double(model.sources.count))
                    .tint(PrivateGarden.gold)
                    .accessibilityLabel("Interview progress")
            }
        }
    }

    @ViewBuilder private func stage(height: CGFloat) -> some View {
        switch model.phase {
        case .unpaired, .pairing:
            garden(height: height, watering: false)
            title("Grow your profile")
            if model.phase == .pairing {
                ProgressView("Pairing…")
            } else {
                SecureField("Paste your pairing code", text: $invitation)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .submitLabel(.go)
                    .onSubmit(pair)
                    .padding()
                    .background(PrivateGarden.card, in: RoundedRectangle(cornerRadius: 16))
                    .privacySensitive()
                    .accessibilityIdentifier("privateSol.code")
                if !model.message.isEmpty { detail(model.message) }
                primary("Pair", id: "pair", action: pair)
                    .disabled(trimmedInvitation.isEmpty)
                    .opacity(trimmedInvitation.isEmpty ? 0.5 : 1)
            }
        case .connected, .preparing:
            garden(height: height, watering: model.phase == .preparing)
            if model.phase == .preparing {
                title("Preparing your questions…")
                    .accessibilityIdentifier("privateSol.preparing")
                if reduceMotion { ProgressView() }
            } else if let source {
                title(source.id == "combined" ? "Bring it all together" : "Add \(source.name)")
                detail(disclosure(for: source))
                primary("Connect & analyze", id: "begin", action: model.begin)
            }
        case .saving:
            ProgressView("Saving your answers…")
                .accessibilityIdentifier("privateSol.saving")
        case .empty:
            title("No questions this time")
                .accessibilityIdentifier("privateSol.empty")
            primary("Continue", id: "advance", action: model.advanceEmpty)
        case .failed:
            retry
        case .complete:
            garden(height: height, watering: false)
            title("Interview complete")
                .accessibilityIdentifier("privateSol.complete")
            primary("Done", id: "done", action: model.disconnect)
        case .ready:
            EmptyView()
        }
    }

    private var trimmedInvitation: String {
        invitation.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private func pair() {
        let code = trimmedInvitation
        guard !code.isEmpty else { return }
        invitation = ""
        model.pair(code)
    }

    private func disclosure(for source: PrivateSolSource) -> String {
        if source.id == "health" {
            return "Written sends your step and workout summaries to OpenAI in the US for private fitness questions. Health data and answers stay out of your profile and matching."
        }
        if model.index == 0 {
            return "Written sends selected observations from \(source.name) to OpenAI in the US to create your private questions."
        }
        return "Written sends selected observations from \(source.name), along with eligible earlier observations and answers, to OpenAI in the US to create your private questions."
    }

    private func garden(height: CGFloat, watering: Bool) -> some View {
        let progress = CGFloat(model.index) / CGFloat(max(1, model.sources.count))
        let side = min(310, max(110, height * 0.40))
        return ZStack(alignment: .bottom) {
            Image("PlantSapling").resizable().scaledToFit()
                .frame(height: side * (0.63 + 0.20 * progress))
            // No elapsed-time or first-card completion path.
            if watering && !reduceMotion {
                PrivateSolWatering().frame(width: side, height: side)
            }
        }
        .frame(height: side, alignment: .bottom)
        .accessibilityHidden(true)
    }

    private var retry: some View {
        VStack(spacing: 20) {
            title("Let’s try that again")
            if !model.message.isEmpty { detail(model.message) }
            primary("Try again", id: "retry", action: model.retry)
        }
        .frame(maxHeight: .infinity)
    }

    private func title(_ text: String) -> some View {
        Text(verbatim: text).font(BrandFont.title(30).bold()).accessibilityAddTraits(.isHeader)
    }

    private func detail(_ text: String) -> some View {
        Text(verbatim: text)
            .foregroundStyle(PrivateGarden.softInk)
            .lineSpacing(3)
            .fixedSize(horizontal: false, vertical: true)
            .privacySensitive()
    }

    private func primary(_ text: String, id: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(verbatim: text)
                .font(BrandFont.body(18).bold())
                .padding(14)
                .frame(maxWidth: .infinity, minHeight: 54)
                .foregroundStyle(PrivateGarden.card)
                .background(PrivateGarden.ink, in: Capsule())
        }
        .buttonStyle(.plain)
        .accessibilityIdentifier("privateSol.\(id)")
    }
}

/// Only the canvas redraws. The plant and the rest of the screen stay still.
private struct PrivateSolWatering: View {
    var body: some View {
        TimelineView(.animation(minimumInterval: 1 / 30)) { clock in
            Canvas { context, size in
                let time = clock.date.timeIntervalSinceReferenceDate
                context.scaleBy(x: size.width / 300, y: size.height / 300)
                let ink = GraphicsContext.Shading.color(PrivateGarden.ink)
                // A tipped can. Keep the sprinkler at the origin of every arc.
                var can = context
                can.translateBy(x: 185, y: 66)
                can.rotate(by: .degrees(-32))
                var handle = Path()
                handle.addEllipse(in: CGRect(x: 62, y: -3, width: 28, height: 30))
                handle.addEllipse(in: CGRect(x: 39, y: -20, width: 30, height: 30))
                can.stroke(handle, with: ink, lineWidth: 3)
                var vessel = Path()
                vessel.move(to: CGPoint(x: 0, y: -2))
                vessel.addLine(to: CGPoint(x: 36, y: 19))
                vessel.addLine(to: CGPoint(x: 38, y: -6))
                vessel.addLine(to: CGPoint(x: 72, y: -6))
                vessel.addLine(to: CGPoint(x: 76, y: 36))
                vessel.addLine(to: CGPoint(x: 33, y: 36))
                vessel.addLine(to: CGPoint(x: 0, y: 3))
                vessel.closeSubpath()
                can.fill(vessel, with: ink)
                can.fill(Path(ellipseIn: CGRect(x: -4, y: -8, width: 9, height: 16)), with: ink)
                for index in 0..<28 {
                    let lane = CGFloat(index % 7) / 6
                    let phase = (time * 0.95 + Double(index) * 0.618).truncatingRemainder(dividingBy: 1)
                    let t = CGFloat(phase)
                    let x = 183 - (18 + 70 * lane) * t
                    let y = 69 + 204 * t * t
                    let drop = CGRect(x: x, y: y, width: 1.7, height: 2 + 5 * t)
                    context.opacity = 0.75 * (1 - phase * phase)
                    context.fill(Path(ellipseIn: drop), with: ink)
                }
            }
        }
    }
}

private enum PrivateSolAnswer: String {
    case yes, no, favourite, skip

    var arrow: String {
        switch self {
        case .yes: "arrow.right"
        case .no: "arrow.left"
        case .favourite: "arrow.up"
        case .skip: "arrow.down"
        }
    }

    static func direction(_ delta: CGSize, allowVertical: Bool) -> Self? {
        if abs(delta.width) > abs(delta.height) * 1.3 { return delta.width > 0 ? .yes : .no }
        if allowVertical, abs(delta.height) > abs(delta.width) * 1.3 {
            return delta.height > 0 ? .skip : .favourite
        }
        return nil
    }

    static func resolve(_ delta: CGSize, predicted: CGSize, width: CGFloat, allowVertical: Bool) -> Self? {
        guard width > 0, let choice = direction(delta, allowVertical: allowVertical),
              direction(predicted, allowVertical: allowVertical) == choice else { return nil }
        let distance = max(abs(delta.width), abs(delta.height))
        let flick = distance >= width * 0.08 && max(abs(predicted.width), abs(predicted.height)) >= width * 0.46
        return distance >= width * 0.27 || flick ? choice : nil
    }
}

private struct PrivateSolQuestion: View {
    let card: PrivateSolDeck.Card
    let number: Int
    let answer: (PrivateSolAnswer) -> Void
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.dynamicTypeSize) private var typeSize
    @AccessibilityFocusState private var focused: Bool
    @AccessibilityFocusState private var reasonFocused: Bool
    @State private var explaining = false
    @GestureState private var drag: CGSize = .zero

    var body: some View {
        GeometryReader { space in
            let width = space.size.width
            if typeSize.isAccessibilitySize || space.size.height < 420 {
                ScrollView {
                    VStack(spacing: 12) {
                        face(width: width, allowVertical: false)
                        controls
                    }
                }
            } else {
                VStack(spacing: 12) {
                    face(width: width, allowVertical: true)
                    controls
                }
            }
        }
        .onAppear { focused = true }
    }

    private func face(width: CGFloat, allowVertical: Bool) -> some View {
        let shape = RoundedRectangle(cornerRadius: 28, style: .continuous)
        return VStack(spacing: 8) {
            Text("Question \(number)")
                .font(BrandFont.body(15).bold())
                .foregroundStyle(PrivateGarden.softInk)
                .frame(maxWidth: .infinity, minHeight: 44)
                .contentShape(Rectangle())
                .simultaneousGesture(swipe(width, vertical: allowVertical))
            if explaining {
                let reason = Text(verbatim: card.why)
                    .lineSpacing(3)
                    .privacySensitive()
                    .accessibilityIdentifier("privateSol.reason")
                    .accessibilityFocused($reasonFocused)
                    .onAppear { reasonFocused = true }
                if allowVertical {
                    ScrollView { reason }
                } else {
                    reason.fixedSize(horizontal: false, vertical: true)
                }
            } else if !allowVertical {
                prompt.simultaneousGesture(swipe(width, vertical: false))
            } else {
                ViewThatFits(in: .vertical) {
                    prompt
                        .frame(maxWidth: .infinity, maxHeight: .infinity)
                        .contentShape(Rectangle())
                        .simultaneousGesture(swipe(width, vertical: allowVertical))
                    // A scroll to read a long question cannot record a vertical answer.
                    ScrollView { prompt }
                        .simultaneousGesture(swipe(width, vertical: false))
                }
            }
            Button {
                explaining.toggle()
                focused = !explaining
            } label: {
                Text(explaining ? "Back to question" : "Why this question?")
                    .font(BrandFont.body(15).bold())
                    .foregroundStyle(PrivateGarden.softInk)
                    .frame(minHeight: 44)
                    .contentShape(Rectangle())
            }
            .accessibilityIdentifier("privateSol.why")
        }
        .padding(.horizontal, 18)
        .padding(.vertical, 8)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(PrivateGarden.card, in: shape)
        .overlay { shape.strokeBorder(PrivateGarden.connectedBorder) }
        .overlay {
            if let choice = PrivateSolAnswer.direction(drag, allowVertical: true) {
                Text(verbatim: choice.rawValue.uppercased())
                    .font(BrandFont.title(25).bold())
                    .padding(12)
                    .background(PrivateGarden.badgeGold, in: Capsule())
                    .allowsHitTesting(false)
                    .accessibilityHidden(true)
            }
        }
        .rotationEffect(.degrees(reduceMotion ? 0 : drag.width * 0.04))
        .offset(reduceMotion ? .zero : drag)
    }

    private var prompt: some View {
        VStack(spacing: 20) {
            Text(verbatim: card.question)
                .font(BrandFont.title(30).bold())
                .lineSpacing(2)
                .privacySensitive()
                .accessibilityAddTraits(.isHeader)
                .accessibilityIdentifier("privateSol.question")
                .accessibilityFocused($focused)
            Image("WrittenSignature")
                .resizable().scaledToFit().frame(width: 88, height: 54)
                .accessibilityHidden(true)
        }
        .fixedSize(horizontal: false, vertical: true)
    }

    private var controls: some View {
        VStack(spacing: 8) {
            button(.favourite)
            HStack(spacing: 10) {
                button(.no)
                button(.yes)
            }
            button(.skip)
        }
        .environment(\.layoutDirection, .leftToRight)
        .buttonStyle(.plain)
    }

    private func button(_ choice: PrivateSolAnswer) -> some View {
        let selected = PrivateSolAnswer.direction(drag, allowVertical: true) == choice
        return Button { answer(choice) } label: {
            HStack(spacing: 7) {
                if choice == .favourite {
                    Image(systemName: "star.fill").foregroundStyle(PrivateGarden.badgeGold)
                }
                if choice == .no || choice == .skip { Image(systemName: choice.arrow) }
                Text(verbatim: choice.rawValue.capitalized)
                if choice == .yes || choice == .favourite { Image(systemName: choice.arrow) }
            }
            .font(BrandFont.body(18).bold())
            .padding(.horizontal, 10)
            .frame(maxWidth: .infinity, minHeight: 50)
            .foregroundStyle(selected ? PrivateGarden.card : PrivateGarden.ink)
            .background(selected ? PrivateGarden.ink : PrivateGarden.card, in: Capsule())
            .overlay { Capsule().strokeBorder(PrivateGarden.connectedBorder) }
            .contentShape(Capsule())
        }
        .accessibilityLabel(Text(verbatim: choice.rawValue.capitalized))
        .accessibilityIdentifier("privateSol.\(choice.rawValue)")
    }

    private func swipe(_ width: CGFloat, vertical: Bool) -> some Gesture {
        DragGesture(minimumDistance: 12, coordinateSpace: .global)
            .updating($drag) { event, state, _ in
                guard PrivateSolAnswer.direction(event.translation, allowVertical: vertical) != nil else {
                    state = .zero
                    return
                }
                state = event.translation
            }
            .onEnded { event in
                if let choice = PrivateSolAnswer.resolve(event.translation, predicted: event.predictedEndTranslation,
                                                         width: width, allowVertical: vertical) {
                    answer(choice)
                }
            }
    }
}
#endif
