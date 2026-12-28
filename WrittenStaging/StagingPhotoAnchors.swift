#if WRITTEN_STAGING && DEBUG
import Foundation

/// The probabilities are simulated. The weights and branch-specific entropy
/// reductions are compiled by the same build_plan as the disabled worker.
/// Only the scan can supply evidence. A fixture is never itself an observation.
struct StagingPhotoAnchors: Decodable, Sendable {
    struct Target: Decodable, Sendable {
        let title, text: String
        let labels, context: Set<String>
    }
    struct Link: Decodable, Sendable {
        let claim: String
        let gain, yes, no: Int
    }
    struct Candidate: Decodable, Sendable {
        let id, topic, text: String
        var links: [Link]
    }
    let targets: [String: Target]
    let questions: [Candidate]
    let minimum: Int

    private struct Fixture: Decodable { let photoReview: StagingPhotoAnchors }

    // Also use this audited fictional graph when the private Data 1 cache
    // predates Photos. Never use that cache's description to supply a cue.
    static let fixture: Self = {
        #if os(iOS)
        let url = Bundle.main.url(forResource: "GrowSamples", withExtension: "json")
        #else
        let url: URL? = URL(fileURLWithPath: "WrittenStaging/GrowSamples.json")
        #endif
        guard let url, let data = try? Data(contentsOf: url),
              let parsed = try? JSONDecoder().decode(Fixture.self, from: data) else {
            return Self(targets: [:], questions: [], minimum: Int.max / 1000)
        }
        return parsed.photoReview
    }()

    private static let byLabel: [String: Set<String>] = {
        var index = [String: Set<String>]()
        for (id, target) in fixture.targets where TermPolicy.allows(target.title, as: .concept) {
            for label in target.labels { index[label, default: []].insert(id) }
        }
        return index
    }()

    /// Only tally matches on the same revalidated image. Neither a kitchen
    /// in a separate shot nor two synonyms in one shot count as extra support.
    static func observe(_ labels: [String], into counts: inout [String: Int]) {
        let observed = Set(labels)
        let matches = Set(observed.flatMap { byLabel[$0] ?? [] })
        for id in matches {
            guard let cue = fixture.targets[id],
                  cue.context.isEmpty || !cue.context.isDisjoint(with: observed) else { continue }
            counts[id, default: 0] += 1
        }
    }

    func grounded(in scan: StagingPhotoScan, excluding answered: Set<String>) -> Self {
        let available = targets.filter { key, target in
            let hits = scan.support[key, default: 0]
            return hits >= 2 && hits <= scan.completed && !answered.contains(target.text)
        }
        let options = questions.compactMap { question -> Candidate? in
            guard !answered.contains(question.text),
                  TermPolicy.allows(question.topic, as: .concept) else { return nil }
            var row = question
            row.links.removeAll { available[$0.claim] == nil }
            // Stricter than the worker for this limited simulation. No
            // isolated hypothesis earns a swipe even if it is very frequent.
            return row.links.count >= 2 ? row : nil
        }
        return Self(targets: available, questions: options, minimum: minimum)
    }

    /// Mirror anchor_selection.choose over the observed subgraph. Each
    /// distinct tentative claim contributes at most once. Skip uses a slot
    /// but provides no evidence. Never sum overlapping reductions.
    func choose(after responses: [String: PersonalityAnswer]) -> Candidate? {
        guard responses.count < 3 else { return nil }
        var covered = [String: Int]()
        for row in questions {
            guard let answer = responses[row.id]?.confirmation else { continue }
            covered[row.id] = 1000
            for link in row.links {
                covered[link.claim] = max(covered[link.claim, default: 0], answer ? link.yes : link.no)
            }
        }
        var winner: Candidate?
        var best = minimum * 1000 - 1
        for row in questions where responses[row.id] == nil {
            var score = row.links.reduce(0) { $0 + $1.gain * (1000 - covered[$1.claim, default: 0]) }
            score = score * (1000 - covered[row.id, default: 0]) / 1000
            if score > best {
                best = score
                winner = row
            }
        }
        return winner
    }

    func subjects(_ row: Candidate) -> [String] {
        row.links.compactMap { targets[$0.claim]?.title }
    }

    /// Tentative interpretations only. The direct answer is the only
    /// proposition eligible to become a confirmed Memory. With conflicting
    /// directions, leave the related item unresolved.
    func effects(_ answers: [String: PersonalityAnswer], excluding settled: Set<String>) -> [String] {
        var directions = [String: Set<Bool>]()
        for row in questions {
            guard let answer = answers[row.id]?.confirmation else { continue }
            for link in row.links { directions[link.claim, default: []].insert(answer) }
        }
        return directions.keys.sorted().compactMap { key in
            guard let target = targets[key], !settled.contains(target.text),
                  let values = directions[key], values.count == 1 else { return nil }
            return (values.contains(true) ? "More likely · " : "Less likely · ") + target.text
        }
    }
}
#endif
