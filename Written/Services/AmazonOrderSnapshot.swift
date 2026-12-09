import Foundation

/// The purchase fields available on Amazon.com's order listings.
struct AmazonOrderSnapshot: Codable, Sendable {
    enum Coverage: String, Codable, Sendable {
        case advertisedYears = "advertised_years"
        case visibleRange = "visible_range"
        case interrupted
    }

    struct Purchase: Codable, Identifiable, Sendable {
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
            case authenticated, orders, needsForeground
        }

        let kind: Kind
        let orders: [Purchase]?
    }

    struct ScanPlan: Decodable, Sendable {
        struct Window: Decodable, Sendable {
            let year: Int?
            let url: URL
        }

        let windows: [Window]
        let coverage: Coverage
        let orders: [Purchase]
    }

    static let csvHeader = "order_id,asin,product_title,order_date\r\n"

    let orders: [Purchase]
    let coverage: Coverage
    let pages: [String: String]?

    init(orders: [Purchase], coverage: Coverage, pages: [String: String]? = nil) {
        self.orders = orders
        self.coverage = coverage
        self.pages = pages
    }
}
