import Foundation

enum OrderHistorySource: String, CaseIterable, Identifiable, Sendable {
    case amazon, chewy
    var id: Self { self }
    var name: String { self == .amazon ? "Amazon" : "Chewy" }
    var archiveSource: ReplayArchiveSource { self == .amazon ? .amazonOrders : .chewyOrders }
}

struct ChewyPetProfile: Codable, Sendable {
    let id: String?
    let species: String?
    let breed: String?
    let birthday: String?
    let age: String?
    let sex: String?
    let weight: String?
    let weightUnit: String?
}

/// The purchase fields available on Amazon.com's order listings.
struct AmazonOrderSnapshot: Codable, Sendable {
    enum Coverage: String, Codable, Sendable {
        case advertisedYears = "advertised_years"
        case visibleRange = "visible_range"
        case accountHistory = "account_history"
        case profilesUnverified = "profiles_unverified"
        case interrupted
    }

    struct Purchase: Codable, Identifiable, Sendable {
        let order: String
        let asin: String
        let title: String
        let date: String

        var productID: String? = nil
        var quantity: String? = nil
        var petProfile: ChewyPetProfile? = nil

        var id: [String] {
            if let petProfile {
                if let id = petProfile.id, !id.isEmpty { return ["pet", id] }
                return ["pet", "", title.lowercased(), petProfile.species?.lowercased() ?? ""]
            }
            return [order, productID ?? asin, title.lowercased()]
        }

        var isPet: Bool { petProfile != nil }

        func csvRow(for source: OrderHistorySource) -> String {
            guard source == .chewy else { return csvRow }
            let fields: [String]
            if let pet = petProfile {
                let profile = [pet.id, title, pet.species, pet.breed, pet.birthday, pet.age, pet.sex, pet.weight, pet.weightUnit]
                fields = ["pet_profile", "", "", "", "", ""] + profile.map { $0 ?? "" }
            } else {
                fields = ["purchase", order, productID ?? "", title, date, quantity ?? ""]
                    + Array(repeating: "", count: 9)
            }
            return fields.map(CSVExporter.escape).joined(separator: ",") + "\r\n"
        }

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

    static func csvHeader(for source: OrderHistorySource) -> String {
        if source == .amazon { return csvHeader }
        return "record_type,order_id,product_id,product_title,order_date,quantity,pet_id,pet_name,species,breed,birthday,age,sex,weight,weight_unit\r\n"
    }

    let orders: [Purchase]
    let coverage: Coverage
    let pages: [String: String]?

    init(orders: [Purchase], coverage: Coverage, pages: [String: String]? = nil) {
        self.orders = orders
        self.coverage = coverage
        self.pages = pages
    }
}
