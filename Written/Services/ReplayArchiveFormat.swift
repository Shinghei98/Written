import Foundation
import zlib

enum ReplayArchiveSource: String, CaseIterable, Sendable {
    case appleMusic = "apple_music"
    case applePodcasts = "apple_podcasts"
    case appleCalendar = "apple_calendar"
    case googleCalendar = "google_calendar"
    case outlookCalendar = "outlook_calendar"
    case youtube
    case duolingo
    case hulu
    case disneyPlus = "disney_plus"
    case netflixExport = "netflix_export"
    case amazonOrders = "amazon_orders"
    case chewyOrders = "chewy_orders"
    case petSmartOrders = "petsmart_orders"
    case playStationExport = "playstation_export"
    case xboxExport = "xbox_export"

    static let activityExports: [Self] = [.netflixExport, .playStationExport, .xboxExport, .amazonOrders, .chewyOrders, .petSmartOrders]
    static let streamingActivity: [Self] = [.hulu, .disneyPlus]

    var isActivityExport: Bool { Self.activityExports.contains(self) }

    var filenamePrefix: String { rawValue + "__" }

    init?(filename: String) {
        guard let source = Self.allCases.first(where: { filename.hasPrefix($0.filenamePrefix) }) else { return nil }
        self = source
    }
}

enum ReplayArchiveFormat {
    /// A real RFC 1952 gzip member, including its CRC and uncompressed length.
    /// The original archive used the raw DEFLATE output of Apple's Compression API.
    static func gzip(_ input: Data) -> Data? {
        guard !input.isEmpty, input.count <= Int(UInt32.max) - 64 else { return nil }
        var stream = z_stream()
        guard deflateInit2_(&stream, Z_DEFAULT_COMPRESSION, Z_DEFLATED, 31,
                           8, Z_DEFAULT_STRATEGY, ZLIB_VERSION, Int32(MemoryLayout<z_stream>.size)) == Z_OK
        else { return nil }
        defer { deflateEnd(&stream) }

        let capacity = Int(deflateBound(&stream, uLong(input.count)))
        guard capacity <= UInt32.max else { return nil }
        var output = Data(count: capacity)
        let status = output.withUnsafeMutableBytes { destination in
            input.withUnsafeBytes { source in
                stream.next_in = UnsafeMutablePointer(mutating: source.bindMemory(to: Bytef.self).baseAddress!)
                stream.avail_in = uInt(input.count)
                stream.next_out = destination.bindMemory(to: Bytef.self).baseAddress!
                stream.avail_out = uInt(capacity)
                return deflate(&stream, Z_FINISH)
            }
        }
        guard status == Z_STREAM_END else { return nil }
        return output.prefix(Int(stream.total_out))
    }

    static func runKey(source: ReplayArchiveSource, id: UUID, startedAt: Date) -> String {
        let stamp = Int64(startedAt.timeIntervalSince1970 * 1000)
        let run = source == .youtube ? "\(stamp)_\(id)" : id.uuidString
        return source.filenamePrefix + run
    }

    static func pageName(runKey: String, number: Int) -> String {
        "\(runKey)__page-\(number).json.gz"
    }

    static func manifestName(runKey: String) -> String {
        "\(runKey)__manifest.json.gz"
    }

    static func isRunObject(_ filename: String, source: ReplayArchiveSource) -> Bool {
        let parts = filename.components(separatedBy: "__")
        guard parts.count == 3, parts[0] == source.rawValue, UUID(uuidString: parts[1]) != nil else { return false }
        let object = parts[2]
        if object == "manifest.json.gz" { return true }
        guard object.hasPrefix("page-"), object.hasSuffix(".json.gz") else { return false }
        let number = object.dropFirst("page-".count).dropLast(".json.gz".count)
        return (Int(number) ?? 0) > 0
    }

    static func isActivityExportObject(_ filename: String) -> Bool {
        ReplayArchiveSource.activityExports.contains { isRunObject(filename, source: $0) }
    }

    static func activityManifest(for filename: String) -> String? {
        guard isActivityExportObject(filename), let separator = filename.range(of: "__page-", options: .backwards) else {
            return nil
        }
        return manifestName(runKey: String(filename[..<separator.lowerBound]))
    }

    static func canUpload(_ filename: String, withPending pending: Set<String>, latestPetManifest: String? = nil) -> Bool {
        if let manifest = activityManifest(for: filename) { return pending.contains(manifest) }
        guard filename.hasSuffix("__manifest.json.gz") else { return true }
        let prefix = filename.dropLast("manifest.json.gz".count) + "page-"
        guard !pending.contains(where: { $0.hasPrefix(prefix) }) else { return false }
        // Supabase selects the most recently acknowledged retailer manifest.
        // If two offline imports reconnect together, UUID order cannot decide
        // which portrait is current. Publish the latest capture last.
        if filename == latestPetManifest, let source = ReplayArchiveSource(filename: filename),
           source == .chewyOrders || source == .petSmartOrders {
            return !pending.contains {
                $0 != filename && $0.hasSuffix("__manifest.json.gz") && isRunObject($0, source: source)
            }
        }
        return true
    }
}
