import Foundation

/// The purchase fields available on Amazon.com's order listings.
struct AmazonOrderSnapshot: Decodable, Sendable {
    enum Coverage: String, Decodable, Sendable {
        case advertisedYears = "advertised_years"
        case visibleRange = "visible_range"
    }

    struct Purchase: Decodable, Sendable {
        let order: String
        let asin: String
        let title: String
        let date: String
    }

    let orders: [Purchase]
    let coverage: Coverage

    var csv: String {
        var lines = ["order_id,asin,product_title,order_date"]
        lines.reserveCapacity(orders.count + 1)
        for purchase in orders {
            lines.append([purchase.order, purchase.asin, purchase.title, purchase.date]
                .map(CSVExporter.escape).joined(separator: ","))
        }
        return lines.joined(separator: "\r\n") + "\r\n"
    }
}
