#if WRITTEN_INTERNAL_RECALL || WRITTEN_CAMPUS_STUDENT
import Foundation

/// Legacy internal builds may have a locally prepared sticker file for an import.
/// These are presentation inputs. They never create or answer claims.
struct GardenStickerPreparation: Codable {
    let origin: String?
    let genre: String?
    let hobby: String?
    var hasPetWatercolor: Bool? = nil
    // The Nomad writer supplies the finished body for this owner and import.
    var nomadNote: String? = nil

#if WRITTEN_CAMPUS_PROFILE || WRITTEN_CAMPUS_STUDENT
    // A file left by an earlier install cannot stand in for current consent.
    // Supplying a local portrait also hides the live pet status and removal UI.
    static func load(owner: String, importID: UUID) -> (Self?, Data?) { (nil, nil) }
#else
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
#endif
}
#endif
