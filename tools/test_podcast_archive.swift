import Foundation
import zlib

@main
struct PodcastArchiveChecks {
    static func main() throws {
        let pages = PodcastArchivePages.plan(showCount: 201, episodeCount: 611)
        let shows = pages.filter { $0.kind == .show }
        let episodes = pages.filter { $0.kind == .episode }
        precondition(shows.flatMap(\.range) == Array(0..<201))
        precondition(episodes.flatMap(\.range) == Array(0..<611))
        precondition(pages.allSatisfy { (1...100).contains($0.range.count) })
        precondition(PodcastArchivePages.plan(showCount: 0, episodeCount: 0).isEmpty)

        let key = ReplayArchiveFormat.runKey(source: .applePodcasts, id: UUID(), startedAt: Date())
        let names = pages.indices.map { ReplayArchiveFormat.pageName(runKey: key, number: $0 + 1) }
        let manifest = ReplayArchiveFormat.manifestName(runKey: key)
        precondition(names.allSatisfy { $0.hasPrefix("apple_podcasts__") })
        precondition(!ReplayArchiveFormat.canUpload(manifest, withPending: Set(names + [manifest])))
        precondition(ReplayArchiveFormat.canUpload(manifest, withPending: [manifest]))

        let raw = Data(#"{"objects":[{"collection_index":0,"title":"中英双语; episode=1","bookmark_time":50.8}]}"#.utf8)
        guard let compressed = ReplayArchiveFormat.gzip(raw) else { preconditionFailure("Compression failed") }
        precondition(Array(compressed.prefix(2)) == [0x1f, 0x8b])
        precondition(inflate(compressed, length: raw.count) == raw)
        print("Apple Podcasts archive pagination, manifest ordering, and gzip checks passed")
    }

    private static func inflate(_ data: Data, length: Int) -> Data {
        var stream = z_stream()
        precondition(inflateInit2_(&stream, 31, ZLIB_VERSION, Int32(MemoryLayout<z_stream>.size)) == Z_OK)
        defer { inflateEnd(&stream) }
        var decoded = Data(count: length)
        let result = decoded.withUnsafeMutableBytes { output in
            data.withUnsafeBytes { input in
                stream.next_in = UnsafeMutablePointer(mutating: input.bindMemory(to: Bytef.self).baseAddress!)
                stream.avail_in = uInt(data.count)
                stream.next_out = output.bindMemory(to: Bytef.self).baseAddress!
                stream.avail_out = uInt(length)
                return zlib.inflate(&stream, Z_FINISH)
            }
        }
        precondition(result == Z_STREAM_END)
        return decoded
    }
}
