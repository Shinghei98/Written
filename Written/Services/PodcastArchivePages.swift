import Foundation

/// Splits a MediaPlayer snapshot into archive pages independently of display limits.
enum PodcastArchivePages {
    enum Kind: String {
        case show
        case episode
    }

    struct Page {
        let kind: Kind
        let range: Range<Int>
    }

    private static let pageSize = 100

    static func plan(showCount: Int, episodeCount: Int) -> [Page] {
        pages(kind: .show, count: showCount) + pages(kind: .episode, count: episodeCount)
    }

    private static func pages(kind: Kind, count: Int) -> [Page] {
        stride(from: 0, to: count, by: pageSize).map { start in
            Page(kind: kind, range: start..<min(start + pageSize, count))
        }
    }
}
