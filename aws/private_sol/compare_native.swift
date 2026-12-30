// On one host, compare deck decode and synchronous answer handling across
// saved deliveries. No requests, account actions, screen drawing or logging
// of questions or votes. Run only against trusted local simulator snapshots.
import Foundation

@main
enum CompareNative {
    struct Sample {
        let data: Data
        let source: String
        let revision: String
        let ticket: String

        func decode() throws -> PrivateSolDeck {
            try PrivateSolDeck.decode(data, source: source, revision: revision, ticket: ticket)
        }

        static func load(_ path: String) throws -> [Sample] {
            let data = try Data(contentsOf: URL(fileURLWithPath: path))
            guard let rows = try JSONSerialization.jsonObject(with: data) as? [[String: Any]],
                  !rows.isEmpty else { throw Failure.malformed }
            return try rows.map { row in
                guard let source = row["source"] as? String, let revision = row["revision"] as? String,
                      let ticket = row["ticket"] as? String else { throw Failure.malformed }
                return try Sample(data: JSONSerialization.data(withJSONObject: row, options: .sortedKeys),
                                  source: source, revision: revision, ticket: ticket)
            }
        }
    }

    enum Failure: Error { case malformed }

    struct Timings {
        var decode = [UInt64]()
        var swipe = [UInt64]()

        func summary() -> [String: [String: Int]] {
            func stats(_ values: [UInt64]) -> [String: Int] {
                let sorted = values.sorted()
                if sorted.isEmpty { return ["count": 0] }
                return ["count": sorted.count, "medianNs": Int(sorted[sorted.count / 2]),
                        "p95Ns": Int(sorted[(sorted.count * 95 - 1) / 100])]
            }
            return ["decode": stats(decode), "swipe": stats(swipe)]
        }
    }

    static func main() throws {
        let batches = try CommandLine.arguments.dropFirst().map(Sample.load)
        guard let first = batches.first, batches.allSatisfy({ $0.map(\.source) == first.map(\.source) })
        else { throw Failure.malformed }
        var totals = batches.map { _ in Timings() }
        for round in 0...100 {
            for index in batches.indices {
                let i = (index + round) % batches.count
                for sample in batches[i] {
                    let start = DispatchTime.now().uptimeNanoseconds
                    var deck = try sample.decode()
                    let elapsed = DispatchTime.now().uptimeNanoseconds - start
                    if round > 0 { totals[i].decode.append(elapsed) }
                    while let card = deck.current {
                        let now = DispatchTime.now().uptimeNanoseconds
                        try deck.swipe(id: card.id, choice: "yes")
                        let step = DispatchTime.now().uptimeNanoseconds - now
                        guard deck.current?.id != card.id else { throw Failure.malformed }
                        if round > 0 { totals[i].swipe.append(step) }
                    }
                }
            }
        }
        let encoded = try JSONEncoder().encode(totals.map { $0.summary() })
        print(String(decoding: encoded, as: UTF8.self))
    }
}
