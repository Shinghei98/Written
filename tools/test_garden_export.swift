// Run via tools/test_garden_student.sh. No system pasteboard, apps or network.
import Foundation

@MainActor final class Bundle {
    static let main = Bundle()
    var info: [String: Any] = [:]
    func object(forInfoDictionaryKey key: String) -> Any? { info[key] }
}

struct UIImage {
    let bytes: Data?
    func pngData() -> Data? { bytes }
}

@MainActor final class UIApplication {
    static let shared = UIApplication()
    var installed = false
    var acceptsDraft = false
    var attempts: [URL] = []
    func canOpenURL(_ url: URL) -> Bool { installed }
    func open(_ url: URL) async -> Bool {
        attempts.append(url)
        return acceptsDraft
    }
}

@MainActor final class UIPasteboard {
    enum Key { case localOnly, expirationDate }
    static let general = UIPasteboard()
    var writes = 0
    var items: [[String: Data]] = []
    var options: [Key: Any] = [:]
    func setItems(_ items: [[String: Data]], options: [Key: Any]) {
        writes += 1
        self.items = items
        self.options = options
    }
}

@main enum GardenExportChecks {
    @MainActor static func main() async throws {
        let app = UIApplication.shared, board = UIPasteboard.general
        let image = UIImage(bytes: Data("synthetic notebook".utf8))
        for name in ["Written", "WrittenStaging"] {
            let bytes = try Data(contentsOf: URL(fileURLWithPath: name + "-Info.plist"))
            let info = try PropertyListSerialization.propertyList(from: bytes, format: nil) as! [String: Any]
            let appID = info["FacebookAppID"] as! String
            precondition((info["LSApplicationQueriesSchemes"] as? [String])?.contains("instagram-stories") == true)
            let before = board.writes
            app.installed = true
            app.acceptsDraft = true
            for invalid in ["", "123&extra", "invalid"] {
                Bundle.main.info = ["FacebookAppID": invalid]
                let result = await GardenStickerExport.openInstagram(image)
                precondition(!result)
            }
            Bundle.main.info = info
            app.installed = false
            let missing = await GardenStickerExport.openInstagram(image)
            app.installed = true
            let invalidImage = await GardenStickerExport.openInstagram(UIImage(bytes: nil))
            precondition(!missing && !invalidImage && board.writes == before && app.attempts.count == before)

            for accepted in [false, true] {
                app.acceptsDraft = accepted
                let start = Date()
                let result = await GardenStickerExport.openInstagram(image)
                precondition(result == accepted && board.writes == app.attempts.count)
                precondition(app.attempts.last?.absoluteString == "instagram-stories://share?source_application=" + appID)
                precondition(board.items == [["com.instagram.sharedSticker.backgroundImage": image.bytes!]])
                precondition(board.options[.localOnly] as? Bool == true)
                let expiry = board.options[.expirationDate] as! Date
                precondition(expiry >= start.addingTimeInterval(300) && expiry <= Date().addingTimeInterval(300))
            }
        }
        precondition(board.writes == 4)
        print("PASS Instagram handoff configuration, unavailable app, failed open, image transfer and expiry")
    }
}
