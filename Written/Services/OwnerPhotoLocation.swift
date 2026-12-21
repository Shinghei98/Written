#if DEBUG
import CoreLocation
import Foundation
import ImageIO

/// Private diagnostic only. Never merge this into an upload manifest, distilled
/// record or model input. PhotoKit may reflect a later edit to the original fix.
enum OwnerPhotoLocation {
    typealias Fields = [String: Any]

    static func pairedOwner(_ configured: String?, signedIn: String?) -> String? {
        guard let configured, let expected = UUID(uuidString: configured),
              let signedIn, UUID(uuidString: signedIn) == expected else { return nil }
        return signedIn
    }

    // Keep ImageIO's GPS tags (including time, datum, direction and accuracy)
    // even when partial. Do not treat a destination or a location shown in the
    // image as the camera position. Do not copy unrelated EXIF/IPTC fields.
    static func original(_ source: CGImageSource?) -> Fields {
        guard let source, let properties = CGImageSourceCopyPropertiesAtIndex(
            source, 0, [kCGImageSourceShouldCache: false] as CFDictionary
        ) as? Fields else { return ["status": "unreadable"] }
        var result: Fields = ["status": "read"]
        if let gps = properties[kCGImagePropertyGPSDictionary as String] as? Fields {
            result["gps"] = gps.compactMapValues(jsonValue)
            result["coordinate"] = coordinate(gps)
        }
        if let iptc = properties[kCGImagePropertyIPTCDictionary as String] as? Fields {
            let keys = [kCGImagePropertyIPTCCity, kCGImagePropertyIPTCSubLocation,
                        kCGImagePropertyIPTCProvinceState, kCGImagePropertyIPTCCountryPrimaryLocationCode,
                        kCGImagePropertyIPTCCountryPrimaryLocationName, kCGImagePropertyIPTCContentLocationName,
                        kCGImagePropertyIPTCContentLocationCode, kCGImagePropertyIPTCExtLocationCreated,
                        kCGImagePropertyIPTCExtLocationShown]
            var places: Fields = [:]
            for key in keys { places[key as String] = iptc[key as String].flatMap(jsonValue) }
            if !places.isEmpty { result["iptc_places"] = places }
        }
        if let exif = properties[kCGImagePropertyExifDictionary as String] as? Fields {
            result["date_time_original"] = exif[kCGImagePropertyExifDateTimeOriginal as String] as? String
            result["offset_time_original"] = exif[kCGImagePropertyExifOffsetTimeOriginal as String] as? String
        }
        return result
    }

    private static func jsonValue(_ value: Any) -> Any? {
        if let data = value as? Data { return ["base64": data.base64EncodedString()] }
        if let string = value as? String { return string }
        if let n = value as? NSNumber, n.doubleValue.isFinite { return n }
        if let array = value as? [Any] { return array.compactMap(jsonValue) }
        if let dictionary = value as? Fields { return dictionary.compactMapValues(jsonValue) }
        return nil
    }

    static func coordinate(_ gps: Fields) -> [String: Double]? {
        func axis(_ key: CFString, _ ref: CFString, _ plus: String, _ minus: String, _ limit: Double) -> Double? {
            guard let n = gps[key as String] as? NSNumber, CFGetTypeID(n) != CFBooleanGetTypeID(),
                  (0...limit).contains(n.doubleValue),
                  let direction = (gps[ref as String] as? String)?.uppercased(),
                  direction == plus || direction == minus else { return nil }
            return direction == minus ? -n.doubleValue : n.doubleValue
        }
        guard let lat = axis(kCGImagePropertyGPSLatitude, kCGImagePropertyGPSLatitudeRef, "N", "S", 90),
              let lon = axis(kCGImagePropertyGPSLongitude, kCGImagePropertyGPSLongitudeRef, "E", "W", 180)
        else { return nil }
        return ["latitude": lat, "longitude": lon]
    }

    static func photoKit(_ fix: CLLocation) -> Fields {
        let c = fix.coordinate
        guard CLLocationCoordinate2DIsValid(c), fix.horizontalAccuracy.isFinite,
              fix.horizontalAccuracy >= 0 else { return ["status": "invalid_fix"] }
        var fields: Fields = [
            "coordinate": ["latitude": c.latitude, "longitude": c.longitude],
            "horizontal_accuracy_m": fix.horizontalAccuracy,
            "timestamp": ISO8601DateFormatter().string(from: fix.timestamp)
        ]
        if fix.verticalAccuracy.isFinite, fix.verticalAccuracy >= 0, fix.altitude.isFinite {
            fields["altitude_m"] = fix.altitude
            fields["vertical_accuracy_m"] = fix.verticalAccuracy
        }
        if fix.speed >= 0, fix.speed.isFinite {
            fields["speed_m_per_s"] = fix.speed
            if fix.speedAccuracy >= 0, fix.speedAccuracy.isFinite { fields["speed_accuracy_m_per_s"] = fix.speedAccuracy }
        }
        if (0..<360).contains(fix.course) {
            fields["course_deg"] = fix.course
            if fix.courseAccuracy >= 0, fix.courseAccuracy.isFinite { fields["course_accuracy_deg"] = fix.courseAccuracy }
        }
        fields["floor"] = fix.floor?.level
        return fields
    }
}
#endif
