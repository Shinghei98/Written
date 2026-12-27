#if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
import Foundation

enum PersonalityAnswer: String, Codable, Sendable {
    case yes, no, neutral, favourite

    /// A neutral swipe advances the deck without a truth judgment.
    var confirmation: Bool? {
        switch self {
        case .yes, .favourite: return true
        case .no: return false
        case .neutral: return nil
        }
    }
}

/// Music features from one server scoring pass. IDs here identify stable
/// questions, not the opaque tokens used to send answers. Never persist them.
struct MusicRank: Decodable, Equatable, Sendable {
    let id: String
    let session: String
    let strategy: String
    let score: Double
    let role: String
    let action: String
    let releases: Set<String>
    let genres: [String]
    let area: String
    // The first playable row can restore this session after an app relaunch.
    let answered: [MusicRank]?
    let answer: PersonalityAnswer?

    var valid: Bool {
        strategy == "overlap" && !id.isEmpty && !session.isEmpty && !role.isEmpty && !action.isEmpty &&
            score.isFinite && score >= 0 && (area.isEmpty || genres.contains(area)) &&
            Set(genres).count == genres.count
    }

    func overlap(with other: Self) -> Double {
        guard role != "unknown", role == other.role else { return 0 }
        let shared = releases.intersection(other.releases).count
        guard shared > 0 else { return 0 }
        let total = releases.count + other.releases.count - shared
        // Keep the release weight unchanged. Genres inform swipe feedback only.
        return 0.5 * Double(shared) / Double(total)
    }
}

/// Same session-local calculation as music_questions.Session, applied before
/// revealing the next face. No network round trip or previous-session priors.
private struct MusicOrder {
    private enum Tag: Hashable {
        case role(String), action(String), multiple(Bool), genre(String)
    }
    private struct Counts {
        var yes = 0, valid = 0, total = 0
        mutating func add(_ answer: PersonalityAnswer) {
            if answer.confirmation == true { yes += 1 }
            if answer != .neutral { valid += 1 }
            total += 1
        }
        var weight: Double {
            let interest = Double(2 + yes) / Double(4 + valid)
            let validity = Double(2 + valid) / Double(4 + total)
            return 4 * interest * validity
        }
    }
    private var counts = [Tag: Counts]()
    private var confirmed = [MusicRank]()

    mutating func add(_ card: MusicRank, _ answer: PersonalityAnswer) {
        counts[.role(card.role), default: Counts()].add(answer)
        counts[.action(card.action), default: Counts()].add(answer)
        counts[.multiple(card.releases.count > 1), default: Counts()].add(answer)
        for tag in card.genres { counts[.genre(tag), default: Counts()].add(answer) }
        if answer.confirmation == true { confirmed.append(card) }
    }

    func priority(_ card: MusicRank) -> Double {
        func weight(_ tag: Tag) -> Double { counts[tag]?.weight ?? 1 }
        // The worker uses fmean. Retain low bits so equal scores break ties
        // by question ID regardless of feature order or number of genres.
        func mean(_ values: [Double]) -> Double {
            guard !values.isEmpty else { return 1 }
            var sum = 0.0, correction = 0.0
            for value in values {
                let next = sum + value
                correction += sum >= value ? (sum - next) + value : (value - next) + sum
                sum = next
            }
            return (sum + correction) / Double(values.count)
        }
        let genres = mean(card.genres.map { weight(.genre($0)) })
        let feedback = mean([weight(.role(card.role)), weight(.action(card.action)),
                             weight(.multiple(card.releases.count > 1)), genres])
        let overlap = confirmed.reduce(0.0) { max($0, card.overlap(with: $1)) }
        return card.score * feedback / (1 + overlap)
    }
}

struct PersonalityQuestion: Identifiable, Equatable, Sendable {
    let id: String
    let text: String
    let position: Int
    // Only a Yes on this question unlocks these sealed, one-level follow-ups.
    var followUps: [Self] = []
    var musicRank: MusicRank? = nil

    static func decode(_ rows: [[String: Any]]) throws -> [Self] {
        func validID(_ id: String) -> Bool {
            id.utf8.count == 25 && id.first == "Q"
                && id.dropFirst().allSatisfy { "0123456789abcdef".contains($0) }
        }
        var ids = Set<String>()
        var session: String?
        var musicIDs = Set<String>()
        func question(_ row: [String: Any]) throws -> Self {
            guard let id = row["id"] as? String, validID(id), ids.insert(id).inserted,
                  let text = row["question"] as? String,
                  !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                  let position = row["position"] as? Int
            else { throw URLError(.badServerResponse) }
            return Self(id: id, text: text, position: position)
        }
        return try rows.map { row -> Self in
            var card = try question(row)
            if let value = row["follow_ups"], !(value is NSNull) {
                guard let children = value as? [[String: Any]] else { throw URLError(.badServerResponse) }
                card.followUps = try children.map { child in
                    let next = try question(child)
                    guard next.position > card.position, child["follow_ups"] == nil else {
                        throw URLError(.badServerResponse)
                    }
                    return next
                }
            }
            if let value = row["music_rank"], !(value is NSNull) {
                guard let fields = value as? [String: Any] else { throw URLError(.badServerResponse) }
                let rank = try JSONDecoder().decode(MusicRank.self, from: JSONSerialization.data(withJSONObject: fields))
                if session == nil { session = rank.session }
                guard rank.valid, rank.answer == nil, rank.session == session, musicIDs.insert(rank.id).inserted
                else { throw URLError(.badServerResponse) }
                for previous in rank.answered ?? [] {
                    guard previous.valid, previous.answer != nil, previous.answered == nil,
                          previous.session == rank.session, musicIDs.insert(previous.id).inserted
                    else { throw URLError(.badServerResponse) }
                }
                card.musicRank = rank
            }
            return card
        }
    }
}

/// The completed report has one deck. Grow owns the presentation state
/// across tab changes and the exit animation.
struct PersonalityReviewSession {
    private struct Batch: Equatable {
        let owner: String
        let importID: UUID
    }

    #if WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS
    private static let firstDeckMinimum = 1
    #else
    private static let firstDeckMinimum = 30
    #endif
    private var opened: Batch?
    private var active: Batch?
    private var closed: Batch?
    private var bloomed: Batch?
    private var exiting: Batch?

    init(owner: String, previousBloom: UUID?, previousOpening: UUID? = nil) {
        bloomed = previousBloom.map { Batch(owner: owner, importID: $0) }
        opened = previousOpening.map { Batch(owner: owner, importID: $0) }
    }

    func isActive(owner: String, importID: UUID) -> Bool {
        active == Batch(owner: owner, importID: importID)
    }

    /// Once presented, the same import can resume with fewer cards.
    mutating func startIfReady(owner: String, importID: UUID, playable: Int) {
        let batch = Batch(owner: owner, importID: importID)
        #if WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS
        guard bloomed != batch else { return } // includes an explicit skip
        #endif
        guard playable > 0, closed != batch,
              opened == batch || playable >= Self.firstDeckMinimum else { return }
        opened = batch
        active = batch
    }

    func isClosed(owner: String, importID: UUID) -> Bool {
        closed == Batch(owner: owner, importID: importID)
    }

    func hasBloomed(owner: String, importID: UUID) -> Bool {
        let batch = Batch(owner: owner, importID: importID)
        return bloomed == batch && exiting != batch
    }

    /// A short first deck proceeds to the usual bloom and claim review.
    /// Leave its questions unanswered. Already opened decks must drain first.
    mutating func finishIfReady(owner: String, importID: UUID, playable: Int, departing: Bool) {
        let batch = Batch(owner: owner, importID: importID)
        guard closed != batch, playable == 0 || (opened != batch && playable < Self.firstDeckMinimum)
        else { return }
        if active == batch { active = nil }
        exiting = departing && bloomed != batch ? batch : nil
        closed = batch
        bloomed = batch
    }

    mutating func cardDidExit(owner: String, importID: UUID) {
        if exiting == Batch(owner: owner, importID: importID) { exiting = nil }
    }

    mutating func endPresentation() {
        active = nil
        closed = nil
        exiting = nil
    }
}

/// Only the current owner/import's view holds these rows. Keep submitted
/// IDs through stale reads, even if the answer is acknowledged mid-read.
struct PersonalityDeck {
    typealias Row = PersonalityQuestion
    private(set) var rows: ArraySlice<Row> = []
    private(set) var failed = Set<String>()
    private(set) var hasSwiped = false
    private var submitted = [String: PersonalityAnswer]()
    var answeredCount: Int { submitted.count }
    private var music = MusicOrder()
    private(set) var musicSession: String?

    mutating func restorePending(_ pending: [String: PersonalityAnswer]) {
        submitted.merge(pending) { _, pending in pending }
    }

    private func ranked(_ input: ArraySlice<Row>) -> ArraySlice<Row> {
        guard musicSession != nil else { return input }
        // Leave other domains in the slots assigned by the worker.
        var result = input
        let slots = input.indices.filter { input[$0].musicRank != nil }
        let ordered = slots.compactMap { index -> (Row, Double, String)? in
            let row = input[index]
            guard let rank = row.musicRank else { return nil }
            return (row, music.priority(rank), rank.id)
        }.sorted { $0.1 == $1.1 ? $0.2 < $1.2 : $0.1 > $1.1 }
        for (index, entry) in zip(slots, ordered) { result[index] = entry.0 }
        return result
    }

    private func ordered(_ cards: [Row]) -> ArraySlice<Row> {
        let available = cards.filter { submitted[$0.id] == nil }
            .sorted { ($0.position, $0.id) < ($1.position, $1.id) }
        #if WRITTEN_CAMPUS_STUDENT && WRITTEN_CAMPUS_ANCHORS
        // One-based server positions survive relaunch and already count follow-ups.
        return available.filter { (1...8).contains($0.position) }.prefix(max(0, 8 - answeredCount))
        #else
        return ranked(available[...])
        #endif
    }

    mutating func receive(_ incoming: [Row]) {
        music = MusicOrder()
        musicSession = nil
        // Rebuild from this snapshot alone. A pending tap still appears among
        // playable rows until the RPC lists it in answered, never in both.
        for row in incoming {
            guard let rank = row.musicRank else { continue }
            musicSession = rank.session
            for previous in rank.answered ?? [] {
                if let value = previous.answer { music.add(previous, value) }
            }
            if let pending = submitted[row.id] { music.add(rank, pending) }
        }
        let playable = incoming.flatMap { row in
            submitted[row.id]?.confirmation == true ? row.followUps : [row]
        }
        rows = ordered(playable)
    }

    /// Preview the same transition that will run when the swipe commits.
    func next(ifAnswer answer: PersonalityAnswer) -> Row? {
        guard let current = rows.first else { return nil }
        var preview = self
        return preview.take(current, answer: answer) ? preview.rows.first : nil
    }

    mutating func take(_ row: Row, answer: PersonalityAnswer) -> Bool {
        guard let current = rows.first, row.id == current.id, submitted[row.id] == nil else { return false }
        submitted[row.id] = answer
        hasSwiped = true
        failed.remove(row.id)
        rows.removeFirst()
        if let rank = current.musicRank {
            music.add(rank, answer)
        }
        if answer.confirmation == true, !current.followUps.isEmpty {
            rows = ordered(Array(rows) + current.followUps)
        } else if current.musicRank != nil {
            rows = ranked(rows)
        }
        return true
    }

    mutating func retryOnNextRead(_ id: String) {
        submitted.removeValue(forKey: id)
        failed.insert(id)
    }
}
#endif
