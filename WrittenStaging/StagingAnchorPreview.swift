#if WRITTEN_STAGING && DEBUG
import Foundation

/// Frozen statements only. Keep demonstration corrections separate from any account or import.
struct StagingAnchorSample {
    enum Stage { case amazon, personality, summary }
    enum Card: String, CaseIterable {
        case chess, club, games, teach
        var text: String {
            switch self {
            case .chess: return "I play chess."
            case .club: return "I’ve played chess in a club."
            case .games: return "I enjoy strategy games with friends."
            case .teach: return "I like teaching friends how to play chess."
            }
        }
    }

    private let defaults: UserDefaults
    private static let key = "written.staging.chessSample.false.v1"
    private(set) var corrections: Set<Card>
    private(set) var confirmed = Set<Card>()
    private(set) var stage = Stage.amazon
    private(set) var deck = PersonalityDeck()

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        corrections = Set((defaults.stringArray(forKey: Self.key) ?? []).compactMap(Card.init(rawValue:)))
        loadDeck()
    }

    private mutating func loadDeck() {
        deck = PersonalityDeck()
        func row(_ card: Card, _ position: Int) -> PersonalityQuestion? {
            guard !corrections.contains(card) else { return nil }
            return PersonalityQuestion(id: card.rawValue, text: card.text, position: position)
        }
        switch stage {
        case .amazon:
            guard var source = row(.chess, 1) else { return }
            source.followUps = [row(.club, 2)].compactMap { $0 }
            deck.receive([source])
        case .personality:
            let card: Card = confirmed.contains(.chess) ? .teach : .games
            deck.receive([row(card, 1)].compactMap { $0 })
        case .summary: break
        }
    }

    mutating func advance() {
        stage = stage == .amazon ? .personality : .summary
        loadDeck()
    }

    mutating func answer(_ question: PersonalityQuestion, _ answer: PersonalityAnswer) {
        guard let card = Card(rawValue: question.id), deck.take(question, answer: answer) else { return }
        if answer == .no {
            corrections.insert(card)
            save()
        } else if answer.confirmation == true {
            confirmed.insert(card)
        }
        if deck.rows.isEmpty { advance() }
    }

    mutating func undo(_ card: Card) {
        corrections.remove(card)
        save()
        if !deck.hasSwiped { loadDeck() }
    }

    private func save() {
        defaults.set(corrections.map(\.rawValue).sorted(), forKey: Self.key)
    }

    mutating func replay() { self = Self(defaults: defaults) }
}

#if os(iOS)
import SwiftUI

// The real swipe surface exposes optional walkthrough targets. Staging has no walkthrough.
enum Tutorial {
    enum Target: Hashable { case ambiguityQuestion, ambiguityFalse, ambiguityTrue, ambiguityNeutral, ambiguityFavourite }
    struct Step { let targets: Set<Target> }
}
extension View {
    func tutorialTarget(_ target: Tutorial.Target?) -> some View { self }
}

struct StagingAnchorPreview: View {
    @State private var sample = StagingAnchorSample()
    @State private var presented = false
    @State private var departing: PersonalityAnswer?
    @State private var session = UUID()

    var body: some View {
        List {
            Section {
                Label("Offline demo", systemImage: "airplane").font(.headline)
                Text("These cards use a fixed, fictional profile. Nothing connects, uploads or runs a model.")
                    .font(.callout).foregroundStyle(.secondary)
            }

            if sample.stage != .summary {
                let source = sample.stage == .amazon
                Section(source ? "1 · Amazon" : "2 · Personality") {
                    Label(source ? "Folding chess set" : "“I like game nights with friends.”",
                          systemImage: source ? "shippingbox" : "person.crop.circle")
                        .font(.headline)
                    Text(source ? "A purchase alone can’t tell us who plays. Review a card to clarify."
                                : "The full profile combines this sample answer with your earlier choices.")
                        .font(.callout).foregroundStyle(.secondary)
                    if sample.deck.rows.isEmpty {
                        Text("Your saved correction already covers this card.")
                        Button("Continue") { sample.advance() }
                    } else {
                        Button(source ? "Review Amazon cards" : "Review full profile") { presented = true }
                        Button("Skip for now") { sample.advance() }
                    }
                }
            } else {
                Section("Sample profile") {
                    if sample.confirmed.isEmpty { Text("No statements confirmed.") }
                    Button("Replay sample") { sample.replay() }
                }
            }
            if !sample.confirmed.isEmpty {
                Section("Confirmed this time") {
                    ForEach(StagingAnchorSample.Card.allCases.filter(sample.confirmed.contains), id: \.self) {
                        Label($0.text, systemImage: "checkmark.circle")
                    }
                }
            }
            Section {
                if sample.corrections.isEmpty {
                    Text("No corrections saved.").foregroundStyle(.secondary)
                }
                ForEach(StagingAnchorSample.Card.allCases.filter(sample.corrections.contains), id: \.self) { card in
                    HStack {
                        Label(card.text, systemImage: "xmark.circle")
                        Spacer()
                        Button("Undo") { sample.undo(card) }.buttonStyle(.borderless)
                    }
                }
            } header: {
                Text("Marked false")
            } footer: {
                Text("Only False choices are saved in this demo on this device. Replay skips those cards until you undo them.")
            }
        }
        .navigationTitle("Ambiguity cards")
        .navigationBarTitleDisplayMode(.inline)
        .fullScreenCover(isPresented: $presented) {
            if let question = sample.deck.rows.first {
                PersonalitySwipeView(review: PersonalityReview(
                    importID: session, number: question.position, total: sample.deck.answeredCount + sample.deck.rows.count,
                    question: question, nextIfNo: sample.deck.next(ifAnswer: .no),
                    nextIfYes: sample.deck.next(ifAnswer: .yes), nextIfNeutral: sample.deck.next(ifAnswer: .neutral),
                    failed: false, departing: departing, answer: { departing = $0 },
                    close: { presented = false },
                    sourceName: sample.stage == .amazon ? "Demo · Amazon" : "Demo · Full profile"
                ))
                .id(question.id)
                .task(id: departing) {
                    guard let answer = departing else { return }
                    do { try await Task.sleep(for: .seconds(PersonalityReview.duration)) } catch { return }
                    let stage = sample.stage
                    sample.answer(question, answer)
                    departing = nil
                    if stage != sample.stage { presented = false }
                }
            }
        }
    }
}
#endif
#endif
