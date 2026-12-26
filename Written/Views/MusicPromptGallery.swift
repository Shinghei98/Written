#if DEBUG
import SwiftUI

/// Private comparisons only. No account, discovery requests or actions.
struct MusicPromptGallery: View {
    let sampler: MusicPrompt.Sampler
    @State private var prompts: [MusicPrompt] = []

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Text("Music prompts").font(.system(.title2, design: .serif, weight: .bold))
                Spacer()
                Button {
                    prompts = sampler.shuffle()
                } label: {
                    Label("Shuffle", systemImage: "shuffle")
                        .font(.system(.subheadline, weight: .semibold))
                        .foregroundStyle(GardenPalette.card)
                        .padding(.horizontal, 16)
                        .frame(minHeight: 44)
                        .background(GardenPalette.ink, in: Capsule())
                }
                .buttonStyle(.plain)
                .disabled(prompts.isEmpty)
            }
            .padding(.horizontal, 20)
            .padding(.vertical, 10)

            ScrollView {
                if prompts.isEmpty {
                    Text("No complete artist and song pairs to preview.").padding()
                } else {
                    LazyVGrid(columns: [GridItem(.adaptive(minimum: 325), spacing: 16, alignment: .top)], spacing: 16) {
                        ForEach(prompts, id: \.heading) { prompt in
                            MusicPromptCard(prompt: prompt)
                        }
                    }
                    .padding(.horizontal, 20)
                    .padding(.vertical, 8)
                }
            }
        }
        .foregroundStyle(GardenPalette.ink)
        .background(GardenPalette.parchment.ignoresSafeArea())
        .preferredColorScheme(.light)
        .onAppear { if prompts.isEmpty { prompts = sampler.shuffle() } }
    }

    // Public examples for the simulator. Private libraries stay outside the app.
    static let examples = MusicPrompt.Sampler(tracks: [
        .init(credit: "Scott Joplin", title: "The Entertainer"),
        .init(credit: "Scott Joplin", title: "Maple Leaf Rag"),
        .init(credit: "Claude Debussy", title: "Clair de lune"),
        .init(credit: "Frédéric Chopin", title: "Fantaisie-Impromptu"),
        .init(credit: "Antonio Vivaldi", title: "Spring"),
        .init(credit: "J. S. Bach", title: "Goldberg Variations"),
        .init(credit: "Erik Satie", title: "Gymnopédie No. 1"),
        .init(credit: "Clara Schumann", title: "Piano Trio in G minor"),
        .init(credit: "George Gershwin", title: "Rhapsody in Blue"),
        .init(credit: "Florence Price", title: "Fantasie Nègre No. 1"),
        .init(credit: "Maurice Ravel", title: "Boléro")
    ])
}
#endif
