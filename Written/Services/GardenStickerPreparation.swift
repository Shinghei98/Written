#if WRITTEN_INTERNAL_RECALL
import Foundation

/// The pilot's finished selections and optional watercolor live with their owner and import.
/// These are presentation inputs. They never create or answer claims.
struct GardenStickerPreparation: Codable {
    let origin: String?
    let genre: String?
    let hobby: String?
    var hasPetWatercolor: Bool? = nil
    // The Nomad writer supplies the finished body for this owner and import.
    var nomadNote: String? = nil

    private static func baseURL(owner: String, importID: UUID) -> URL? {
        guard let userID = UUID(uuidString: owner) else { return nil }
        return FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first?
            .appendingPathComponent("written-toon-\(userID.uuidString.lowercased())-\(importID.uuidString.lowercased())")
    }

    static func load(owner: String, importID: UUID) -> (Self?, Data?) {
        guard let base = baseURL(owner: owner, importID: importID),
              let data = try? Data(contentsOf: base.appendingPathExtension("json")),
              let preparation = try? JSONDecoder().decode(Self.self, from: data) else { return (nil, nil) }
        let portrait = preparation.hasPetWatercolor == true ? try? Data(contentsOf: base.appendingPathExtension("png")) : nil
        return (preparation, portrait)
    }

    static func hobbyWord(_ declared: String?, claims: [ReviewClaim]) -> String? {
        let labels = ["cooking": "COOK", "baking": "BAKE", "reading novels": "READ NOVELS",
                      "playing basketball": "BASKETBALL", "playing soccer": "SOCCER", "gaming": "GAME",
                      "dancing": "DANCE", "clubbing": "CLUB", "raving": "RAVE", "partying": "PARTY",
                      "skiing": "SKI", "snowboarding": "SNOWBOARD", "playing violin": "PLAY VIOLIN",
                      "running": "RUN", "swimming": "SWIM", "hiking": "HIKE", "cycling": "CYCLE"]
        func word(_ label: String) -> String? {
            var text = label.lowercased().trimmingCharacters(in: CharacterSet(charactersIn: ".? "))
            for prefix in ["do you like ", "are you interested in ", "do you enjoy ", "have you ever tried ", "i enjoy ", "i love "] where text.hasPrefix(prefix) {
                text = String(text.dropFirst(prefix.count)); break
            }
            return labels[text]
        }
        let valid = Set(labels.values)
        let choice = declared?.uppercased()
        var excluded = Set<String>(), supported = Set<String>()
        for row in claims {
            let current = word(row.displayLabel)
            let original = word(row.termLabel ?? row.label)
            if row.correction != nil, original != current, let original { excluded.insert(original) }
            if row.hidden || row.answer == "neutral" || row.answer == "no" {
                excluded.formUnion([current, original].compactMap { $0 })
            } else if row.answer == "yes" || row.correction != nil || row.added {
                let label = row.displayLabel.lowercased()
                if row.kind == "interest" || ["do you like ", "do you enjoy ", "i enjoy ", "i love "].contains(where: label.hasPrefix),
                   let candidate = current ?? original { supported.insert(candidate) }
            }
        }
        if let choice, valid.contains(choice), !excluded.contains(choice) { return choice }
        return supported.subtracting(excluded).sorted().first
    }
}
#endif
