#if WRITTEN_STAGING && DEBUG
import Foundation
#if canImport(FoundationModels)
import FoundationModels
#endif

/// Only synthetic inputs. Never reads the phone's music library or a signed-in review.
struct StagingStickerCheck {
    let music: String?
    let hobby: String?
    let fallback: String?
    let modelAvailable: Bool

    static func run(infer: GardenHobbySticker.Inference? = nil) async throws -> Self {
        let tracks = (0..<8).map { i in
            GardenMusicSticker.Track(artist: "Sample artist \(i % 3)", genres: [i < 6 ? "Jazz" : "Folk"])
        }
        let sample: [String: Any] = [
            "id": "K" + String(repeating: "0", count: 32), "kind": "interest", "label": "Making henna designs",
            "reason": "Sample activity", "answer": "yes", "confidence": "supported", "evidence_count": 1,
            "receipt": String(repeating: "a", count: 64), "hidden": false, "added": false,
            "edited": false, "question": false
        ]
        let page = try ClaimReviewPage.decode([["payload": ["ready": true, "unavailable": false, "items": [sample]]]])
        var available = false
        #if canImport(FoundationModels)
        if #available(iOS 26, macOS 26, *) { available = SystemLanguageModel.default.availability == .available }
        #endif
        let music = GardenMusicSticker.word(tracks: tracks, claims: page.items)
        let fallback = await GardenHobbySticker.word(declared: nil, claims: page.items) { _ in nil }
        let hobby = await GardenHobbySticker.word(declared: nil, claims: page.items, infer: infer)
        try Task.checkCancellation()
        return Self(music: music, hobby: hobby, fallback: fallback, modelAvailable: available)
    }
}
#endif
