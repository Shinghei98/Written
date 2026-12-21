import CoreLocation
import Foundation
import ImageIO
import UniformTypeIdentifiers

/// swiftc -D DEBUG Written/Services/OwnerPhotoLocation.swift tools/test_owner_photo_location.swift -o /tmp/test-owner-location
@main
enum TestOwnerPhotoLocation {
    static func jpeg(tagged: Bool) -> Data {
        let data = NSMutableData()
        let dest = CGImageDestinationCreateWithData(data, UTType.jpeg.identifier as CFString, 1, nil)!
        let image = CGContext(data: nil, width: 2, height: 2, bitsPerComponent: 8, bytesPerRow: 8,
                              space: CGColorSpaceCreateDeviceRGB(),
                              bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)!.makeImage()!
        let tags: [String: Any] = [
            kCGImagePropertyGPSDictionary as String: [
                kCGImagePropertyGPSLatitude as String: 12.5, kCGImagePropertyGPSLatitudeRef as String: "S",
                kCGImagePropertyGPSLongitude as String: 45.25, kCGImagePropertyGPSLongitudeRef as String: "W",
                kCGImagePropertyGPSAltitude as String: 18, kCGImagePropertyGPSAltitudeRef as String: 1,
                kCGImagePropertyGPSHPositioningError as String: 7.5,
                kCGImagePropertyGPSDateStamp as String: "2024:07:19",
                kCGImagePropertyGPSTimeStamp as String: "12:34:56",
                kCGImagePropertyGPSImgDirection as String: 237.5,
            ] as [String: Any],
            kCGImagePropertyIPTCDictionary as String: [kCGImagePropertyIPTCCity as String: "Fixture Town",
                kCGImagePropertyIPTCByline as String: ["Never export this"]],
            kCGImagePropertyExifDictionary as String: [
                kCGImagePropertyExifDateTimeOriginal as String: "2024:07:19 14:34:56",
                kCGImagePropertyExifOffsetTimeOriginal as String: "+02:00"]
        ]
        CGImageDestinationAddImage(dest, image, tagged ? tags as CFDictionary : nil)
        precondition(CGImageDestinationFinalize(dest))
        return data as Data
    }

    static func main() throws {
        let original = jpeg(tagged: true)
        let row = OwnerPhotoLocation.original(CGImageSourceCreateWithData(original as CFData, nil))
        let encoded = String(decoding: try JSONSerialization.data(withJSONObject: row), as: UTF8.self)
        precondition(!encoded.contains("Never export this") && encoded.contains("Fixture Town"))
        let gps = row["gps"] as! [String: Any]
        precondition(row["coordinate"] as? [String: Double] == ["latitude": -12.5, "longitude": -45.25])
        precondition(gps[kCGImagePropertyGPSHPositioningError as String] as? Double == 7.5)
        precondition(gps[kCGImagePropertyGPSAltitudeRef as String] as? Int == 1)
        precondition(gps[kCGImagePropertyGPSImgDirection as String] as? Double == 237.5)
        precondition(row["offset_time_original"] as? String == "+02:00")
        let stripped = jpeg(tagged: false)
        let bare = OwnerPhotoLocation.original(CGImageSourceCreateWithData(stripped as CFData, nil))
        precondition(bare["status"] as? String == "read" && bare["coordinate"] == nil && bare["gps"] == nil)
        precondition(OwnerPhotoLocation.original(nil)["status"] as? String == "unreadable")
        for bad in [("LatitudeRef", "X"), ("Longitude", 190.0), ("Latitude", Double.nan),
                    ("LongitudeRef", ""), ("Latitude", -1)] as [(String, Any)] {
            var invalid = gps
            invalid[bad.0] = bad.1
            precondition(OwnerPhotoLocation.coordinate(invalid) == nil)
        }
        let fix = CLLocation(coordinate: .init(latitude: 13, longitude: -44), altitude: -9,
                             horizontalAccuracy: 5.5, verticalAccuracy: 2.5, timestamp: Date(timeIntervalSince1970: 0))
        let position = OwnerPhotoLocation.photoKit(fix)
        precondition(position["horizontal_accuracy_m"] as? Double == 5.5 && position["altitude_m"] as? Double == -9)
        precondition(position["coordinate"] as? [String: Double] == ["latitude": 13, "longitude": -44])
        let invalid = CLLocation(coordinate: fix.coordinate, altitude: 0, horizontalAccuracy: -1, verticalAccuracy: -1, timestamp: .now)
        precondition(OwnerPhotoLocation.photoKit(invalid)["coordinate"] == nil)
        let owner = UUID().uuidString
        precondition(OwnerPhotoLocation.pairedOwner(owner.lowercased(), signedIn: owner) == owner)
        for other in [nil, "", "local", UUID().uuidString] as [String?] {
            precondition(OwnerPhotoLocation.pairedOwner(other, signedIn: owner) == nil)
            precondition(OwnerPhotoLocation.pairedOwner(owner, signedIn: other) == nil)
        }
        if CommandLine.arguments.count == 2 {
            let dir = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
            try original.write(to: dir.appendingPathComponent("tagged.jpg"), options: .withoutOverwriting)
            try stripped.write(to: dir.appendingPathComponent("untagged.jpg"), options: .withoutOverwriting)
        }
        print("Owner photo location checks passed")
    }
}
