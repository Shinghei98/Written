#if DEBUG
import SwiftUI

struct MusicPromptCard: View {
    let prompt: MusicPrompt
    @ScaledMetric(relativeTo: .headline) private var headingSize: CGFloat = 16
    @ScaledMetric(relativeTo: .title2) private var answerSize: CGFloat = 21

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(verbatim: prompt.heading.rawValue)
                .font(.system(size: headingSize, weight: .bold))
                .fixedSize(horizontal: false, vertical: true)

            let lines = prompt.lines
            VStack(alignment: .leading, spacing: 4) {
                if prompt.format == .paragraph {
                    Text(verbatim: lines.joined(separator: ", "))
                } else {
                    ForEach(lines.indices, id: \.self) { index in
                        HStack(alignment: .firstTextBaseline, spacing: 7) {
                            Text("-")
                            Text(verbatim: lines[index])
                        }
                    }
                }
            }
            .font(.system(size: answerSize, design: .serif))
            .lineSpacing(3)
            .fixedSize(horizontal: false, vertical: true)
        }
        .foregroundStyle(GardenPalette.ink)
        .padding(22)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(GardenPalette.card, in: RoundedRectangle(cornerRadius: 24))
        .overlay {
            RoundedRectangle(cornerRadius: 24).strokeBorder(GardenPalette.ink.opacity(0.07))
        }
        .accessibilityElement(children: .combine)
    }
}
#endif
