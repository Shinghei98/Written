import Foundation

/// The purchase fields available on Amazon.com's order listings.
struct AmazonOrderSnapshot: Decodable, Sendable {
    enum Coverage: String, Codable, Sendable {
        case advertisedYears = "advertised_years"
        case visibleRange = "visible_range"
        case interrupted
    }

    struct Purchase: Decodable, Identifiable, Sendable {
        let order: String
        let asin: String
        let title: String
        let date: String

        var id: [String] { [order, asin, title.lowercased()] }

        var csvRow: String {
            [order, asin, title, date].map(CSVExporter.escape).joined(separator: ",") + "\r\n"
        }
    }

    struct Event: Decodable, Sendable {
        enum Kind: String, Decodable, Sendable {
            case authenticated, orders
        }

        let kind: Kind
        let orders: [Purchase]?
    }

    static let csvHeader = "order_id,asin,product_title,order_date\r\n"

    let orders: [Purchase]
    let coverage: Coverage
}
