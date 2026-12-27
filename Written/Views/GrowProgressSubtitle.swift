import SwiftUI

/// Shared by source connections and the four Personality stages.
struct GrowProgressSubtitle: View {
    let subtitle: String
    var isVisible = true

    private static let reminder = "You can switch apps and come back later."
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.accessibilityVoiceOverEnabled) private var voiceOver
    @State private var reminderFor: String?

    var body: some View {
        let active = isVisible && scenePhase == .active
        let showReminder = active && reminderFor == subtitle
        FadingCaptions(subtitle: subtitle, animatableData: showReminder ? 1 : -1)
            .multilineTextAlignment(.center)
            .fixedSize(horizontal: false, vertical: true)
            .accessibilityRepresentation {
                // Keep the spoken text stable while the visual caption changes.
                Text(verbatim: voiceOver ? "\(subtitle). \(Self.reminder)" : (showReminder ? Self.reminder : subtitle))
                    .accessibilityIdentifier("grow.progress.subtitle")
            }
            #if WRITTEN_STAGING && DEBUG
            .onAppear { traceCaption(showReminder) }
            .onChange(of: showReminder) { if active { traceCaption($0) } }
            #endif
            .task(id: active ? subtitle : nil) {
                reminderFor = nil
                guard active else { return }
                while !Task.isCancelled {
                    do { try await Task.sleep(for: .seconds(4)) } catch { return }
                    guard !Task.isCancelled else { return }
                    withAnimation(reduceMotion ? nil : .easeInOut(duration: 0.8)) {
                        reminderFor = reminderFor == nil ? subtitle : nil
                    }
                }
            }
    }

    /// One continuous fade through zero. Only one line has ink at a time.
    /// Both stay in the layout so wrapping never moves the progress bar.
    private struct FadingCaptions: View, Animatable {
        let subtitle: String
        var animatableData: Double

        var body: some View {
            ZStack {
                Text(verbatim: subtitle).opacity(max(0, -animatableData))
                Text(verbatim: GrowProgressSubtitle.reminder).opacity(max(0, animatableData))
            }
        }
    }

    #if WRITTEN_STAGING && DEBUG
    private func traceCaption(_ reminder: Bool) {
        guard ProcessInfo.processInfo.arguments.contains("-preview-grow-subtitles") else { return }
        let seconds = String(format: "%.2f", ProcessInfo.processInfo.systemUptime)
        print("[GrowSubtitle] \(seconds) \(reminder ? Self.reminder : subtitle)")
    }
    #endif
}

struct GardenProgressHeader: View {
    let title: String
    let subtitle: String
    let isVisible: Bool
    let progress: Double
    let storyStep: Int?
    let pulse: Bool

    init(phase: StoryPhase, isVisible: Bool, pulse: Bool) {
        title = phase.title
        subtitle = phase.subtitle
        self.isVisible = isVisible
        progress = Double(phase.rawValue - 1) / Double(StepProgressBar.stops - 1)
        storyStep = phase.rawValue
        self.pulse = pulse
    }

    init(modality: Modality, isVisible: Bool, progress: Double) {
        title = "Distilling \(modality.label)…"
        subtitle = "Watering with \(modality.label)"
        self.isVisible = isVisible
        self.progress = progress
        storyStep = nil
        pulse = false
    }

    var body: some View {
        VStack(spacing: 8) {
            Text(verbatim: title)
                .font(BrandFont.title(30))
                .foregroundStyle(GardenPalette.ink)

            GrowProgressSubtitle(subtitle: subtitle, isVisible: isVisible)
                .font(.system(size: 15))
                .foregroundStyle(GardenPalette.muted)

            StepProgressBar(progress: progress, pulse: pulse)
                .frame(width: 196, height: 12)
                .accessibilityElement(children: .ignore)
                .accessibilityLabel("Progress")
                .accessibilityValue(storyStep.map { "Step \($0) of \(StepProgressBar.stops)" } ?? "In progress")
                .accessibilityIdentifier("grow.progress")
                .padding(.top, 6)
        }
        .multilineTextAlignment(.center)
        .frame(maxWidth: .infinity)
        .padding(.top, 6)
    }
}

struct StepProgressBar: View {
    let progress: Double
    let pulse: Bool
    static let stops = 4

    var body: some View {
        GeometryReader { geometry in
            let width = geometry.size.width
            let middle = geometry.size.height / 2
            let head = min(max(progress, 0), 1) * width

            ZStack(alignment: .leading) {
                Capsule()
                    .fill(GardenPalette.ink.opacity(0.12))
                    .frame(height: 2)

                Capsule()
                    .fill(GardenPalette.ink)
                    .frame(width: head, height: 2)

                ForEach(0..<Self.stops, id: \.self) { step in
                    let at = width * CGFloat(step) / CGFloat(Self.stops - 1)
                    Circle()
                        .fill(at <= head + 0.5 ? GardenPalette.ink : GardenPalette.ink.opacity(0.16))
                        .frame(width: 5, height: 5)
                        .position(x: at, y: middle)
                }

                Group {
                    if pulse {
                        TimelineView(.animation(minimumInterval: 1.0 / 12)) { tick in
                            let angle = tick.date.timeIntervalSinceReferenceDate * .pi
                            Circle().fill(GardenPalette.ink.opacity(0.8 + 0.2 * cos(angle)))
                        }
                    } else {
                        Circle().fill(GardenPalette.ink)
                    }
                }
                    .frame(width: 9, height: 9)
                    .position(x: head, y: middle)
            }
        }
    }
}
