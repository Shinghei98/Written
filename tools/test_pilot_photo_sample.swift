import Foundation

@main enum PilotPhotoSampleTests {
    typealias Asset = PilotPhotoSample.Asset

    static func records(_ n: Int) -> [Asset] {
        (0..<n).map { i in
            Asset(id: String(format: "%05d", i), created: Date(timeIntervalSince1970: Double(i / 4)), hidden: false)
        }
    }

    static func selection(_ records: [Asset]) -> [String] {
        PilotPhotoSample.indices(records).map { records[$0].id }
    }

    static func main() {
        for n in [0, 1, 499, 500, 501, 5432] {
            let rows = records(n)
            let ids = selection(rows)
            precondition(ids.count == min(n, 500) && Set(ids).count == ids.count)
            precondition(ids == selection(rows.reversed()))
            precondition(ids.first == rows.first?.id && ids.last == rows.last?.id)
            if n == 5432 {
                let steps = zip(ids.dropFirst(), ids).map { Int($0)! - Int($1)! }
                precondition(steps.min() == 10 && steps.max() == 11)
            }
        }
        let rows = records(3)
        let hidden = Asset(id: rows[1].id, created: rows[1].created, hidden: true)
        precondition(selection(rows + [rows[0], hidden]) == [rows[0].id, rows[2].id])
        precondition(selection([hidden]).isEmpty)
        precondition(selection([rows[0], rows[1]]) == [rows[0].id, rows[1].id])
        print("Pilot selections passed for 0–5,432 assets, stable retries, ties, hidden and duplicate identifiers.")
    }
}
