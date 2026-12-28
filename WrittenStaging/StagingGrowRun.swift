#if WRITTEN_STAGING && DEBUG
import Foundation

/// A replay of fixed Luna extracts and Sol branches. The personal variant
/// comes from a local development launch, never from a target resource.
struct StagingGrowSamples: Decodable {
    struct Evidence: Decodable { let evidence, claim: String }
    struct Card: Decodable, Identifiable {
        let id, text: String
        let pet: Bool?
        let requires, blockedBy: [String]?
    }
    struct Photo: Decodable {
        let evidence, claim: String
        let durationMs: Int
        let card: Card
    }
    final class Branch: Decodable {
        let id: String
        let yes, no, skip: Branch?
        func child(_ answer: PersonalityAnswer) -> Branch? {
            switch answer {
            case .yes, .favourite: yes
            case .no: no
            case .neutral: skip
            }
        }
    }
    struct Source: Decodable, Identifiable {
        let id, name, group, evidence, claim: String
        let cards: [Card]
        let tree: Branch
    }
    let sources: [Source]
    let photo, personality: Evidence
    let photos: [Photo]?
    let global: [Card]
    let personal: Bool?
    var isPersonal: Bool { personal == true }
    // The legacy private replay has just one description. It can be
    // reviewed as a saved record without inventing an interest question.
    var photoInputs: [Photo] { photos ?? [] }
    var hasSavedPhotos: Bool { !photoInputs.isEmpty || (photos == nil && !photo.claim.isEmpty) }
    var cards: [Card] { sources.flatMap(\.cards) + photoInputs.map(\.card) + global }

    static func load(_ data: Data) throws -> Self {
        guard data.count <= 100_000 else { throw CocoaError(.fileReadTooLarge) }
        let s = try JSONDecoder().decode(Self.self, from: data)
        let owner = UUID().uuidString
        guard (1...14).contains(s.sources.count), Set(s.sources.map(\.id)).count == s.sources.count,
              Set(s.cards.map(\.id)).count == s.cards.count,
              s.photoInputs.allSatisfy({ !$0.evidence.isEmpty && !$0.claim.isEmpty &&
                  $0.durationMs >= 0 && !$0.card.text.isEmpty && !$0.card.id.isEmpty && $0.card.pet != true }),
              s.sources.allSatisfy({ src in
                  CampusConnectionReview(source: src.id, owner: owner) != nil
                      && src.cards.first?.id == src.tree.id
              }) else { throw CocoaError(.fileReadCorruptFile) }
        return s
    }

    #if os(iOS)
    private static var cache: URL {
        FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("local-grow-v1.json")
    }

    static func privateSample() -> Self? {
        if let value = ProcessInfo.processInfo.environment["WRITTEN_LOCAL_GROW_SAMPLE"],
           let data = Data(base64Encoded: value), let sample = try? load(data), sample.isPersonal {
            try? data.write(to: cache, options: [.atomic, .completeFileProtection])
            return sample
        }
        guard let data = try? Data(contentsOf: cache), let sample = try? load(data), sample.isPersonal else { return nil }
        return sample
    }

    static func removePrivateSample() throws {
        if FileManager.default.fileExists(atPath: cache.path) {
            try FileManager.default.removeItem(at: cache)
        }
        UserDefaults.standard.removeObject(forKey: "written.staging.grow.personal.false.v1")
    }

    static func fictional() -> Self? {
        guard let url = Bundle.main.url(forResource: "GrowSamples", withExtension: "json"),
              let data = try? Data(contentsOf: url), let sample = try? load(data), !sample.isPersonal else { return nil }
        return sample
    }
    #endif
}

/// Simulate the same four concurrent thumbnail reads as the student app.
/// A slow read occupies one slot without holding up the other three.
struct StagingPhotoPass {
    let selected: [StagingGrowSamples.Photo]
    let completed: [StagingGrowSamples.Photo]
    let elapsed: Duration

    let anchors: StagingPhotoAnchors?
    var firstObservation: String? {
        guard let anchors else { return completed.first?.claim }
        guard let best = anchors.choose(after: [:]) else { return nil }
        return anchors.subjects(best).joined(separator: ", ")
    }

    init(scan: StagingPhotoScan, excluding answered: Set<String> = []) {
        let plan = StagingPhotoAnchors.fixture.grounded(in: scan, excluding: answered)
        anchors = plan
        let options = plan.questions.map { row in
            let subjects = plan.subjects(row)
            let context = subjects.prefix(2).joined(separator: ", ") +
                (subjects.count > 2 ? " +\(subjects.count - 2)" : "")
            let question = StagingGrowSamples.Card(id: row.id, text: row.text, pet: nil,
                                                   requires: nil, blockedBy: nil)
            return StagingGrowSamples.Photo(evidence: context, claim: subjects.joined(separator: ", "),
                                            durationMs: 0, card: question)
        }
        selected = options
        completed = options
        elapsed = scan.elapsed
    }

    init<R: RandomNumberGenerator>(_ authorized: [StagingGrowSamples.Photo], using random: inout R) {
        anchors = nil
        selected = CampusPhotoPass.shuffled(authorized, using: &random)
        var slots = Array(repeating: Duration.zero, count: CampusPhotoPass.parallelReads)
        var ready = [StagingGrowSamples.Photo]()
        for photo in selected {
            guard let slot = slots.indices.min(by: { slots[$0] < slots[$1] }),
                  slots[slot] < CampusPhotoPass.readWindow else { break }
            slots[slot] += .milliseconds(photo.durationMs)
            if slots[slot] < CampusPhotoPass.readWindow { ready.append(photo) }
        }
        completed = ready
        elapsed = min(CampusPhotoPass.readWindow, slots.max() ?? .zero)
    }
}

struct StagingGrowRun {
    enum Step: Equatable {
        case garden, connection(String), saving(String), offer(String), extracting(String), inferring(String)
        case scanning(UUID), reply, consent, analysis(StoryPhase), cards, bloom, result
    }
    let samples: StagingGrowSamples
    let session = UUID()
    private var owner: String { session.uuidString.lowercased() }
    private var queue = CampusAnchorQueue()
    private var ticket: UUID?
    private var branch: StagingGrowSamples.Branch?
    private var deck = PersonalityDeck()
    private var reviewing: String?
    private let defaults: UserDefaults
    private let key: String
    private(set) var step = Step.garden
    private(set) var saved = [String]()
    private(set) var answers = [String: PersonalityAnswer]()
    private(set) var corrections: Set<String>
    private(set) var lastConnection: String?
    private(set) var globalCount = 0
    private(set) var photoPass: StagingPhotoPass?
    private(set) var scan: StagingPhotoScan?
    private var photoResponses = [String: PersonalityAnswer]()
    var photoEffects: [String] {
        photoPass?.anchors?.effects(answers, excluding: Set((confirmed + markedFalse).map(\.text))) ?? []
    }
    private var liveCards: [StagingGrowSamples.Card] {
        scan == nil ? [] : (photoPass?.completed.map(\.card) ?? [])
    }

    init(_ samples: StagingGrowSamples, defaults: UserDefaults = .standard) {
        self.samples = samples
        self.defaults = defaults
        key = samples.isPersonal ? "written.staging.grow.personal.false.v1" : "written.staging.grow.demo.false.v1"
        corrections = Set(defaults.stringArray(forKey: key) ?? []).intersection(samples.cards.map(\.id))
    }

    func source(_ id: String) -> StagingGrowSamples.Source? { samples.sources.first { $0.id == id } }
    func name(_ id: String) -> String { source(id)?.name ?? "Photos" }
    var names: [String] { saved.map { name($0) } }
    var tree: TreeState {
        var value = TreeState.empty
        for key in saved {
            if let m = Modality.owning(source: key) {
                value.branches[m] = ModalityMetrics(volume: 1, diversity: 0.6, dominantShare: 0.5)
            }
        }
        return value
    }
    var pending: [String] { queue.offers.map(\.source) }
    var confirmed: [StagingGrowSamples.Card] {
        (samples.cards + liveCards).filter { answers[$0.id]?.confirmation == true && !corrections.contains($0.id) }
    }
    var markedFalse: [StagingGrowSamples.Card] { (samples.cards + liveCards).filter { corrections.contains($0.id) } }
    var facts: [String] {
        let records = saved.compactMap { id -> String? in
            guard let source = source(id) else { return nil }
            return source.name + " · " + source.claim
        }
        // Full-profile processing still sees the entire saved selection.
        let replayFacts: [String]
        if scan != nil || !saved.contains("photos") { replayFacts = [] }
        else if samples.photos == nil { replayFacts = [samples.photo.claim] }
        else { replayFacts = photoPass?.selected.map(\.claim) ?? [] }
        return records + replayFacts + [samples.personality.claim]
    }
    var hasPet: Bool { confirmed.contains { $0.pet == true } }
    var cardsTitle: String {
        if reviewing == "photos", scan != nil, let question,
           let cue = photoPass?.completed.first(where: { $0.card.id == question.id }) {
            return cue.evidence
        }
        return reviewing.map { name($0) } ?? "Full profile"
    }
    var fullReview: Bool { reviewing == nil }
    var question: PersonalityQuestion? { deck.rows.first }

    mutating func select(_ id: String) {
        guard step == .garden else { return }
        if pending.contains(id) { step = .offer(id); return }
        guard !saved.contains(id), id == "photos" || source(id) != nil else { return }
        step = .connection(id)
    }

    mutating func beginScan() {
        guard step == .connection("photos"), !saved.contains("photos") else { return }
        step = .scanning(UUID())
    }

    mutating func finishScan(_ result: StagingPhotoScan, token: UUID) {
        guard step == .scanning(token) else { return }
        step = .connection("photos")
        scan = result
        connect()
        finishSave()
    }

    mutating func retryScan() {
        guard step == .offer("photos"), scan != nil, photoPass?.completed.isEmpty == true else { return }
        skip()
        saved.removeAll { $0 == "photos" }
        lastConnection = saved.last
        photoPass = nil
        scan = nil
        select("photos")
        beginScan()
    }

    mutating func cancelScan(_ token: UUID) {
        guard step == .scanning(token) else { return }
        step = .connection("photos")
    }

    mutating func connect() {
        guard case .connection(let id) = step else { return }
        let token = UUID()
        ticket = token
        queue.connect(id, owner: owner, selection: id == "photos" ? UUID() : nil)
        queue.uploading(id, owner: owner, ticket: token, hasRecords: true)
        queue.endConnection(id, owner: owner)
        step = .saving(id)
    }

    mutating func finishSave(success: Bool = true) {
        guard case .saving(let id) = step, let ticket else { return }
        self.ticket = nil
        queue.finished(ticket, owner: owner, source: id, saved: success)
        guard success else { step = .garden; return }
        saved.append(id)
        lastConnection = id
        if id == "photos" {
            if let scan {
                let answered = Set((confirmed + markedFalse).map(\.text))
                photoPass = StagingPhotoPass(scan: scan, excluding: answered)
            } else {
                var rng = SystemRandomNumberGenerator()
                photoPass = StagingPhotoPass(samples.photoInputs, using: &rng)
                if samples.photos == nil, let offer = queue.offers.first(where: { $0.source == id }) {
                    queue.dismiss(offer)
                }
            }
        }
        step = pending.contains(id) ? .offer(id) : .garden
    }

    mutating func allowSource() {
        guard case .offer(let id) = step, pending.contains(id) else { return }
        step = .extracting(id)
    }

    mutating func showClaim() {
        guard case .extracting(let id) = step else { return }
        if id == "photos", photoPass?.completed.first == nil {
            reviewing = id
            endSource()
            return
        }
        step = .inferring(id)
    }

    mutating func startSourceCards() {
        guard case .inferring(let id) = step, pending.contains(id) else { return }
        reviewing = id
        deck = PersonalityDeck()
        if id == "photos", let scan {
            // An answer might have been recorded in another app while the
            // optional Photos offer was pending.
            photoPass = StagingPhotoPass(scan: scan, excluding: Set((confirmed + markedFalse).map(\.text)))
            advancePhoto()
            return
        }
        if id == "photos" {
            let answered = Set((confirmed + markedFalse).map(\.text))
            let candidates = (photoPass?.completed ?? []).map(\.card)
                .filter { !corrections.contains($0.id) && !answered.contains($0.text) }.prefix(3)
            deck.receive(candidates.enumerated().map {
                PersonalityQuestion(id: $0.element.id, text: $0.element.text, position: $0.offset + 1)
            })
            if deck.rows.isEmpty { endSource() } else { step = .cards }
            return
        }
        branch = source(id)?.tree
        advanceSource()
    }

    private func photoQuestion(after responses: [String: PersonalityAnswer]) -> PersonalityQuestion? {
        guard let best = photoPass?.anchors?.choose(after: responses) else { return nil }
        return .init(id: best.id, text: best.text, position: responses.count + 1)
    }

    private mutating func advancePhoto() {
        guard let next = photoQuestion(after: photoResponses) else { endSource(); return }
        deck.receive([next])
        step = .cards
    }

    // The same statement can appear in the scan and a saved app. Reuse
    // only exact answers within this run. Never persist the photo answer.
    private func unanswered(_ start: StagingGrowSamples.Branch?) -> StagingGrowSamples.Branch? {
        var candidate = start
        while let node = candidate {
            if corrections.contains(node.id) {
                candidate = node.no
            } else if let id = reviewing, let question = source(id)?.cards.first(where: { $0.id == node.id }),
                      let match = liveCards.first(where: { $0.text == question.text }),
                      let answer = answers[match.id] {
                candidate = node.child(answer)
            } else { break }
        }
        return candidate
    }

    private mutating func advanceSource() {
        branch = unanswered(branch)
        if let id = reviewing, let node = branch, deck.answeredCount < 3,
           let card = source(id)?.cards.first(where: { $0.id == node.id }) {
            deck.receive([.init(id: card.id, text: card.text, position: deck.answeredCount + 1)])
            step = .cards
        } else { endSource() }
    }

    private mutating func endSource() {
        if let id = reviewing, let offer = queue.offers.first(where: { $0.source == id }) { queue.dismiss(offer) }
        reviewing = nil
        branch = nil
        deck = PersonalityDeck()
        step = .garden
    }

    mutating func backToGarden() {
        switch step {
        case .saving: finishSave(success: false)
        case .scanning, .connection, .offer, .extracting, .inferring, .reply, .consent: step = .garden
        case .analysis: step = .consent
        default: break
        }
    }

    mutating func skip() {
        switch step {
        case .offer(let id):
            reviewing = id
            endSource()
        case .cards:
            if fullReview { step = .bloom } else { endSource() }
        default: break
        }
    }

    mutating func openPersonality() { if step == .garden { step = .reply } }
    mutating func saveReply() { if step == .reply { step = .consent } }
    mutating func approve() {
        guard step == .consent else { return }
        queue = CampusAnchorQueue()
        reviewing = nil
        branch = nil
        step = .analysis(.gathering)
    }

    mutating func progress() {
        guard case .analysis(let phase) = step else { return }
        if let next = StoryPhase(rawValue: phase.rawValue + 1) {
            step = .analysis(next)
            return
        }
        var positives = Set(confirmed.map(\.id))
        var negatives = corrections
        if scan == nil && saved.contains("photos") { positives.insert("photos") }
        for match in liveCards {
            guard let value = answers[match.id]?.confirmation else { continue }
            for replay in samples.cards where match.text == replay.text {
                if value { positives.insert(replay.id) } else { negatives.insert(replay.id) }
            }
        }
        let eligible = samples.global.filter { card in
            let required = card.requires ?? []
            return !negatives.contains(card.id) && !positives.contains(card.id)
                && negatives.isDisjoint(with: card.blockedBy ?? [])
                && (required.isEmpty || !positives.isDisjoint(with: required))
        }.prefix(8)
        deck = PersonalityDeck()
        deck.receive(eligible.enumerated().map {
            PersonalityQuestion(id: $0.element.id, text: $0.element.text, position: $0.offset + 1)
        })
        globalCount = deck.rows.count
        step = globalCount == 0 ? .bloom : .cards
    }

    mutating func answer(_ question: PersonalityQuestion, _ answer: PersonalityAnswer) {
        guard step == .cards, deck.take(question, answer: answer) else { return }
        if answer != .neutral { answers[question.id] = answer }
        if answer == .no {
            corrections.insert(question.id)
            storeCorrections()
        }
        if fullReview {
            if deck.rows.isEmpty { step = .bloom }
        } else if reviewing == "photos", scan != nil {
            photoResponses[question.id] = answer
            advancePhoto()
        } else if reviewing == "photos" {
            if deck.rows.isEmpty { endSource() }
        } else {
            branch = branch?.child(answer)
            advanceSource()
        }
    }

    func next(_ answer: PersonalityAnswer) -> PersonalityQuestion? {
        if reviewing == "photos", scan != nil, let question {
            var preview = photoResponses
            preview[question.id] = answer
            return photoQuestion(after: preview)
        }
        guard let id = reviewing, id != "photos" else { return deck.next(ifAnswer: answer) }
        let child = unanswered(branch?.child(answer))
        guard let key = child?.id, let card = source(id)?.cards.first(where: { $0.id == key }) else { return nil }
        return .init(id: key, text: card.text, position: deck.answeredCount + 2)
    }

    private func storeCorrections() {
        // Only saved replay corrections persist across sessions.
        defaults.set(corrections.intersection(samples.cards.map(\.id)).sorted(), forKey: key)
    }
    mutating func undo(_ id: String) {
        guard step == .garden, corrections.remove(id) != nil else { return }
        answers.removeValue(forKey: id)
        storeCorrections()
    }
    mutating func reveal() { if step == .bloom { step = .result } }
    mutating func restart(clearCorrections: Bool = false) {
        if clearCorrections { defaults.removeObject(forKey: key) }
        self = Self(samples, defaults: defaults)
    }
}
#endif
