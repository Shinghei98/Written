#if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
import SwiftUI

/// Mounted only after a matching completion receipt. Load the final list
/// once and advance it locally. Leaving the garden drops this copy.
struct PersonalityQuestionCard: View {
    let owner: String
    let importID: UUID
    let show: Bool
    @Binding var session: PersonalityReviewSession
    let rowSpacing: CGFloat
    let onFinish: (Bool) -> Void
    let onReady: () -> Void

    @ObservedObject private var auth = SupabaseAuth.shared
    @State private var deck = PersonalityDeck()
    @State private var readAttempt: UInt = 0
    @State private var readFailed = false
    @State private var sending = false
    @State private var pendingWrites = false
    @State private var paused = false
    @State private var finishAfterExit = false
    @State private var departure: (question: PersonalityQuestion, answer: PersonalityAnswer)?

    private var answers: PendingPersonalityAnswers {
        PendingPersonalityAnswers(owner: owner, importID: importID)
    }

    private var closed: Bool { session.isClosed(owner: owner, importID: importID) }
    private var active: Bool { session.isActive(owner: owner, importID: importID) }
    private var canPresent: Bool { show && !paused && auth.userID == owner }

    private var review: PersonalityReview? {
        guard canPresent, active || departure != nil,
              let current = departure?.question ?? deck.rows.first else { return nil }
        return PersonalityReview(
            importID: importID, number: max(1, deck.answeredCount + (departure == nil ? 1 : 0)),
            total: deck.answeredCount + deck.rows.count, question: current,
            nextIfNo: closed ? nil : (departure == nil ? deck.next(ifAnswer: .no) : deck.rows.first),
            nextIfYes: closed ? nil : (departure == nil ? deck.next(ifAnswer: .yes) : deck.rows.first),
            nextIfNeutral: closed ? nil : (departure == nil ? deck.next(ifAnswer: .neutral) : deck.rows.first),
            failed: deck.failed.contains(current.id), departing: departure?.answer,
            answer: { choose($0, for: current) }, close: { paused = true }
        )
    }

    var body: some View {
        VStack(spacing: 0) {
            if show, !closed, auth.userID == owner {
                if paused, active, !deck.rows.isEmpty {
                    Button { paused = false } label: {
                        Text("Continue questions")
                            .font(BrandFont.body(17).bold())
                            .frame(maxWidth: .infinity, minHeight: 48)
                            .background(GardenPalette.card, in: Capsule())
                    }
                    .buttonStyle(.plain)
                    .padding(.top, rowSpacing)
                    .onAppear(perform: onReady)
                } else if readFailed, !active || deck.rows.isEmpty {
                    Button("Couldn’t load questions. Try again") { readAttempt &+= 1 }
                        .frame(minHeight: 44)
                        .padding(.top, rowSpacing)
                        .onAppear(perform: onReady)
                }
                #if WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS
                if paused || readFailed {
                    Button("Skip remaining questions") { finishIfReady(skip: true) }
                        .frame(minHeight: 44)
                        .accessibilityIdentifier("campus.questions.skip")
                }
                #endif
            }
        }
        .foregroundStyle(GardenPalette.ink)
        .preference(key: PersonalityReview.self, value: review)
        .onChange(of: canPresent) { ready in
            // Questions can arrive before the sheet dismisses.
            if ready { startIfReady() }
        }
        .task(id: departure?.question.id) {
            // Only the outgoing image waits. The next row and the outbox
            // already advanced even if the app is suspended mid-flight.
            guard let id = departure?.question.id else { return }
            do { try await Task.sleep(for: .seconds(PersonalityReview.duration)) } catch { return }
            if departure?.question.id == id {
                departure = nil
                if closed { session.cardDidExit(owner: owner, importID: importID) }
                if finishAfterExit {
                    finishAfterExit = false
                    onFinish(false)
                }
            }
        }
        .onDisappear {
            // A tab or scene change can cancel the animation task.
            if closed { session.cardDidExit(owner: owner, importID: importID) }
        }
        .task(id: auth.userID == owner ? readAttempt : nil) {
            if auth.userID == owner { await loadDeck() }
        }
        .task(id: pendingWrites) {
            // A lost acknowledgement retries only the durable answer outbox.
            while pendingWrites && !Task.isCancelled {
                do { try await Task.sleep(for: .seconds(3)) } catch { return }
                if pendingWrites { sendPending() }
            }
        }
    }

    private func startIfReady() {
        guard canPresent, !active, !closed, AccountScope.current == owner else { return }
        session.startIfReady(owner: owner, importID: importID, playable: deck.rows.count)
        if active && PersonalityAnalysis.openedImportID != importID {
            PersonalityAnalysis.openedImportID = importID
        }
    }

    private func choose(_ value: PersonalityAnswer, for question: PersonalityQuestion) {
        guard canPresent, active, departure == nil, AccountScope.current == owner,
              question.id == deck.rows.first?.id else { return }
        do {
            try answers.stage(question.id, value: value)
        } catch {
            deck.retryOnNextRead(question.id)
            return
        }
        guard deck.take(question, answer: value) else { return }
        departure = (question, value)
        #if DEBUG && WRITTEN_PHONE_TIMING
        PhoneCardClock.swiped(importID, question.id, remaining: deck.rows.count)
        if question.musicRank != nil { PhoneCardClock.reordered(importID, deck.rows.map(\.id)) }
        #endif
        finishIfReady()
        sendPending()
    }

    private func finishIfReady(skip: Bool = false) {
        guard !closed, auth.userID == owner, AccountScope.current == owner else { return }
        let firstBloom = !session.hasBloomed(owner: owner, importID: importID)
        session.finishIfReady(owner: owner, importID: importID, playable: skip ? 0 : deck.rows.count,
                              departing: departure != nil)
        if closed {
            PersonalityAnalysis.bloomedImportID = importID
            if firstBloom {
                onFinish(true)
            } else if deck.hasSwiped {
                if departure == nil { onFinish(false) }
                else { finishAfterExit = true }
            }
        }
    }

    @MainActor
    private func loadDeck() async {
        #if WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS
        if session.hasBloomed(owner: owner, importID: importID) {
            sendPending()
            return
        }
        #endif
        guard !closed else {
            // Delivery of staged swipes continues independently of presentation.
            sendPending()
            return
        }
        do {
            // Capture the pending IDs before the request. An older view may
            // finish saving them while this first read is still on the wire.
            let pending = try answers.load()
            deck.restorePending(pending)
            #if DEBUG && WRITTEN_PHOTO_TIMING
            PhotoTiming.mark("deckRead", 1)
            #endif
            let rows = try await InternalImport.shared.questions(owner: owner, importID: importID)
            guard !Task.isCancelled, !closed, AccountScope.current == owner else { return }
            deck.receive(rows)
            startIfReady()
            #if DEBUG && WRITTEN_PHOTO_TIMING
            PhotoTiming.mark("deckReceived", 1, deck.rows.count)
            #endif
            #if DEBUG && WRITTEN_PHONE_TIMING
            if let musicSession = deck.musicSession {
                PhoneCardClock.adaptive(importID, session: musicSession,
                                        count: deck.rows.filter { $0.musicRank != nil }.count)
            }
            PhoneCardClock.received(importID, deck.rows.map(\.id))
            #endif
            readFailed = false
            finishIfReady()
            if !pending.isEmpty { sendPending() }
            else if !sending { pendingWrites = false }
        } catch {
            guard !Task.isCancelled, AccountScope.current == owner else { return }
            readFailed = true
        }
    }

    @MainActor
    private func sendPending() {
        guard !sending else { return }
        sending = true
        pendingWrites = true
        let time = BackgroundTime.begin("personality-answers")
        // Advancing the deck never waits for a network round trip. An
        // interrupted write restarts on the next successful foreground read.
        Task {
            defer {
                sending = false
                time.end()
            }
            do {
                try await answers.flush { id, value in
                    try await InternalImport.shared.answer(id, value: value, owner: owner, importID: importID)
                } refused: { id in
                    // A withdrawn card cannot be restored from disk.
                    // Show it again only on a fresh, authenticated read.
                    deck.retryOnNextRead(id)
                    if !closed { readAttempt &+= 1 }
                }
                pendingWrites = false
            } catch {
                // The pending write task will retry, including after the last swipe.
            }
        }
    }
}
#endif
