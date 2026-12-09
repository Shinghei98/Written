import Foundation

/// Distills the signals listed for YouTube in written_api.xlsx:
/// subscriptions, liked videos, playlists (and their contents).
struct YouTubeDistiller {

    let oauth: OAuthPKCEService

    private static let baseURL = "https://www.googleapis.com/youtube/v3"

    // MARK: - API response shapes (only the fields we distill)

    private struct Item: Decodable {
        struct Snippet: Decodable {
            let title: String?
            let description: String?
            let channelTitle: String?
            /// The channel a *video* belongs to. Liked videos name their channel
            /// but nothing else identifies it, so without this the dashboard has
            /// to join likes to subscriptions on the title string — which breaks
            /// the moment a channel is renamed.
            let channelId: String?
            let publishedAt: String?
            let resourceId: ResourceID?
            let thumbnails: Thumbnails?
            /// YouTube's own category for a video — 10 is Music, 20 Gaming, 28
            /// Science & Technology. **The most ontology-shaped field this API
            /// offers**, and it was already inside the snippet being decoded
            /// and thrown away at the parse.
            let categoryId: String?
            /// Uploader-supplied keywords. Returned to the video's owner for
            /// certain; whether a third party sees them is **unverified**, so
            /// this is decoded and recorded when present rather than relied on.
            let tags: [String]?
        }
        struct ResourceID: Decodable {
            let channelId: String?
            let videoId: String?
        }
        /// `default` is a keyword, and the small size is 88px — too soft for a
        /// 40pt tile at 3×. Medium and high are enough.
        struct Thumbnails: Decodable {
            let medium: Thumbnail?
            let high: Thumbnail?

            var url: String? { medium?.url ?? high?.url }
        }
        struct Thumbnail: Decodable {
            let url: String?
        }
        struct ContentDetails: Decodable {
            let itemCount: Int?
            /// ISO 8601, "PT12M31S". Kept raw: parsing it here would invent a
            /// unit the API did not state, and `extra` is where platform quirks
            /// belong.
            let duration: String?
            /// `playlistItems.contentDetails` — the video's own id and the date
            /// it was published, as against `snippet.publishedAt`, which is when
            /// it was *added to the playlist*. Two different facts that the
            /// snippet alone cannot tell apart.
            let videoId: String?
            let videoPublishedAt: String?
            /// `subscriptions.contentDetails`. `newItemCount` is what YouTube
            /// says is unwatched, which is the closest this API comes to saying
            /// whether a subscription is live or abandoned — and watch history
            /// is not reachable at all, so it is the only such signal here.
            let totalItemCount: Int?
            let newItemCount: Int?
        }
        /// Wikipedia and Freebase topic URLs — YouTube's own classification of
        /// what a video is *about*, which is a different and better question
        /// than what category it was filed under.
        struct TopicDetails: Decodable {
            let topicCategories: [String]?
        }
        /// **Statistics are the one class III.E.4 lets outlive thirty days**, so
        /// these are the only fields here that a sweep does not have to take —
        /// and until now none were kept for a *video*, only for a channel.
        struct Statistics: Decodable {
            let subscriberCount: String?
            let viewCount: String?
            let likeCount: String?
            let videoCount: String?
        }
        /// **Uploader-supplied channel keywords** — the same class as
        /// `snippet.tags`, which `0078` licensed by name as *reading a supplied
        /// label*. It reaches the half of the corpus tags cannot:
        /// `subscriptions.list` carries no `topicDetails`, so subscriptions
        /// arrive with far less than liked videos do.
        struct BrandingSettings: Decodable {
            struct Channel: Decodable {
                let keywords: String?
            }
            let channel: Channel?
        }
        let id: String?
        let snippet: Snippet?
        let contentDetails: ContentDetails?
        let topicDetails: TopicDetails?
        let statistics: Statistics?
        let brandingSettings: BrandingSettings?
    }

    // MARK: - Distillation

    struct Report {
        let records: [DistilledRecord]
        let shortfalls: [RawArchive.Shortfall]

        var missingDataTypes: [String] { Set(shortfalls.flatMap(\.dataTypes)).sorted() }
    }

    func distill() async throws -> Report {
        let owner = AccountScope.current
        let token = try await oauth.validAccessToken()
        guard AccountScope.current == owner else { throw YouTubePages.Failure.accountChanged }
        let archive = await RawArchive.shared.beginRun(source: .youtube, expectedOwner: owner)
        var shortfalls: [RawArchive.Shortfall] = []
        var stop: YouTubePages.Failure?
        var firstFailure: YouTubePages.Failure?
        var primaryPagesRead = 0
        // Preserve the existing profile size while the raw importer reads every page.
        let profileItemLimit = 50 * AppConfig.maxPagesPerEndpoint

        func read(
            _ path: String, query: [String: String], types: [String],
            primary: Bool = false, retainedItemLimit: Int = .max
        ) async -> [Item] {
            let endpoint = query["playlistId"].map { "\(path)/\($0)" } ?? path
            if let stop {
                shortfalls.append(.init(endpoint: endpoint, reason: "skipped: \(stop.archiveReason)", dataTypes: types))
                return []
            }
            let result = await YouTubePages.collect(Item.self, retainedItemLimit: retainedItemLimit) { cursor in
                try await fetchPage(token: token, path: path, query: query, cursor: cursor, owner: owner, archive: archive)
            }
            if primary { primaryPagesRead += result.pagesRead }
            if let failure = result.failure {
                shortfalls.append(.init(endpoint: endpoint, reason: failure.archiveReason, dataTypes: types))
                firstFailure = firstFailure ?? failure
                if failure.stopsImport { stop = failure }
            }
            return result.items
        }

        // Fetch the user's own lists before expanding playlists and channel details.
        let subscriptions = await read("subscriptions",
            query: ["part": "snippet,contentDetails", "mine": "true", "maxResults": "50"],
            types: ["subscription", "channel_details"], primary: true)
        let liked = await read("videos",
            query: ["part": "snippet,contentDetails,topicDetails,statistics", "myRating": "like", "maxResults": "50"],
            types: ["liked_video"], primary: true, retainedItemLimit: profileItemLimit)
        let playlists = await read("playlists",
            query: ["part": "snippet,contentDetails", "mine": "true", "maxResults": "50"],
            types: ["playlist", "playlist_item"], primary: true)

        // Use YouTube's own metadata for the existing subscription projection.
        let profileSubscriptions = subscriptions.prefix(profileItemLimit)
        let profileChannelIDs = Set(profileSubscriptions.compactMap { $0.snippet?.resourceId?.channelId })
        let subscribedIDs = Set(subscriptions.compactMap { $0.snippet?.resourceId?.channelId }).sorted()
        var channelItems: [Item] = []
        for batch in stride(from: 0, to: subscribedIDs.count, by: 50) {
            let ids = subscribedIDs[batch..<min(batch + 50, subscribedIDs.count)]
            let items = await read("channels",
                query: ["part": "snippet,topicDetails,statistics,brandingSettings", "id": ids.joined(separator: ","),
                        "maxResults": "50"], types: ["channel_details"])
            channelItems += items.filter { $0.id.map(profileChannelIDs.contains) == true }
            if stop != nil { break }
        }
        let channelFacts = channelFacts(from: channelItems)
        var records: [DistilledRecord] = []

        records += profileSubscriptions.map { item in
            let channelID = item.snippet?.resourceId?.channelId ?? item.id ?? ""
            // Pulled out as locals rather than inlined into the array literal:
            // Swift's type checker times out on long heterogeneous lists of
            // optionals, and this one was already close to the edge.
            let subscribedAt = "subscribed_at=\(item.snippet?.publishedAt ?? "")"
            let artwork: String? = item.snippet?.thumbnails?.url.map { "artwork=\($0)" }
            let facts = channelFacts[channelID]
            let topics: String? = facts.map(\.topics).flatMap {
                $0.isEmpty ? nil : "topics=" + $0.joined(separator: "|")
            }
            // **Why a size is worth keeping at all.** It is what tells an
            // official artist channel from somebody's repost account without
            // deciding what *kind* of channel it is — which is `channel_role`,
            // is "the type of a channel" in III.E.4.h's own words, and is not
            // ours to compute. A published number compared against a threshold
            // is read; a label applied to a channel is inferred.
            let subscribers: String? = facts?.subscriberCount.map { "subscriber_count=\($0)" }
            // Pipe-joined to match `tags=` on liked videos, so one parser serves
            // both and the resolver's whole-tag rule reads the same shape from
            // either. Capped for the reason every list here is capped.
            let keywords: String? = facts.map(\.keywords).flatMap {
                $0.isEmpty ? nil : "keywords=" + $0.prefix(12).joined(separator: "|")
            }
            let items: String? = item.contentDetails?.totalItemCount.map { "total_items=\($0)" }
            let unwatched: String? = item.contentDetails?.newItemCount.map { "new_items=\($0)" }
            return record(
                dataType: "subscription",
                itemID: channelID,
                name: item.snippet?.title ?? "",
                creator: item.snippet?.title ?? "",
                detail: snippetPrefix(item.snippet?.description),
                // The channel's own avatar, which is what a subscription's
                // thumbnails are.
                // Annotated `[String?]` rather than inferred. The list gained a
                // fourth element and the note above is explicit that it was
                // already close to the type checker's limit; naming the element
                // type leaves it nothing to solve.
                extra: joined([subscribedAt, artwork, topics, subscribers,
                               keywords, items, unwatched] as [String?])
            )
        }

        records += liked.map { item in
            record(
                dataType: "liked_video",
                itemID: item.id ?? "",
                name: item.snippet?.title ?? "",
                creator: item.snippet?.channelTitle ?? "",
                detail: snippetPrefix(item.snippet?.description),
                // `artwork` here is the video's still, not the channel's avatar
                // — the only image this endpoint carries. It stands in for the
                // channel the way an album cover stands in for an artist.
                extra: joined([
                    "published_at=\(item.snippet?.publishedAt ?? "")",
                    item.snippet?.channelId.map { "channel_id=\($0)" },
                    item.snippet?.thumbnails?.url.map { "artwork=\($0)" },
                    item.snippet?.categoryId.map { "category_id=\($0)" },
                    item.contentDetails?.duration.map { "duration=\($0)" },
                    // **Statistics, so these outlive the thirty-day sweep** —
                    // III.E.4 permits storing statistics beyond 30 days where a
                    // title or a channel name must be refreshed or deleted. A
                    // liked video kept none until now, only channels did.
                    item.statistics?.viewCount.map { "view_count=\($0)" },
                    item.statistics?.likeCount.map { "like_count=\($0)" },
                    // Last path component of each Wikipedia URL — the topic
                    // itself rather than a link to it, which is what a keyword
                    // stage would want and is shorter to store.
                    item.topicDetails?.topicCategories.map {
                        "topics=" + $0.compactMap { URL(string: $0)?.lastPathComponent }.joined(separator: "|")
                    },
                    (item.snippet?.tags?.isEmpty == false)
                        ? "tags=" + (item.snippet?.tags ?? []).prefix(12).joined(separator: "|")
                        : nil
                ])
            )
        }

        records += playlists.prefix(profileItemLimit).map { item in
            record(
                dataType: "playlist",
                itemID: item.id ?? "",
                name: item.snippet?.title ?? "",
                creator: item.snippet?.channelTitle ?? "",
                detail: snippetPrefix(item.snippet?.description),
                extra: "item_count=\(item.contentDetails?.itemCount.map(String.init) ?? "")"
            )
        }

        var expandedPlaylists: Set<String> = []
        for (index, playlist) in playlists.enumerated() {
            if stop != nil {
                shortfalls.append(.init(endpoint: "playlistItems", reason: "skipped: import interrupted",
                                        dataTypes: ["playlist_item"]))
                break
            }
            guard let playlistID = playlist.id else {
                shortfalls.append(.init(endpoint: "playlistItems", reason: "missing_playlist_id",
                                        dataTypes: ["playlist_item"]))
                continue
            }
            guard expandedPlaylists.insert(playlistID).inserted else { continue }
            let playlistName = playlist.snippet?.title ?? playlistID
            let items = await read("playlistItems",
                query: ["part": "snippet,contentDetails", "playlistId": playlistID, "maxResults": "50"],
                types: ["playlist_item"],
                retainedItemLimit: index < AppConfig.maxPlaylistsExpanded ? profileItemLimit : 0)

            records += items.map { item in
                record(
                    dataType: "playlist_item",
                    itemID: item.snippet?.resourceId?.videoId ?? item.id ?? "",
                    name: item.snippet?.title ?? "",
                    creator: item.snippet?.channelTitle ?? "",
                    detail: "playlist=\(playlistName)",
                    // **`added_at` and `published_at` are two different dates
                    // and the snippet only tells you the first.**
                    // `snippet.publishedAt` on a playlist item is when it was
                    // *added to the playlist*; the video's own publication date
                    // is in `contentDetails`, and without it a 2009 song added
                    // last week reads as a 2026 one — which is exactly what the
                    // decade and scene concepts are computed from.
                    extra: joined([
                        "added_at=\(item.snippet?.publishedAt ?? "")",
                        item.contentDetails?.videoId.map { "video_id=\($0)" },
                        item.contentDetails?.videoPublishedAt.map { "published_at=\($0)" }
                    ] as [String?])
                )
            }
        }

        if let archive {
            let staged = await RawArchive.shared.finishRun(archive, shortfalls: shortfalls)
            if !staged {
                shortfalls.append(.init(endpoint: "archive", reason: "archive_staging_failed",
                                        dataTypes: ["raw_archive"]))
            }
        } else if AppConfig.rawArchiveEnabled {
            shortfalls.append(.init(endpoint: "archive", reason: "archive_unavailable", dataTypes: ["raw_archive"]))
        }

        if primaryPagesRead == 0, let firstFailure { throw firstFailure }
        return Report(records: records, shortfalls: shortfalls)
    }

    // MARK: - Helpers

    /// What one `channels.list` call answers about a channel.
    ///
    /// **Two facts from one request rather than two requests.** The call was
    /// already being made for `topicDetails`; `statistics` is another `part` on
    /// it, which costs no extra quota unit and is exactly the "extra `part=` on
    /// a request already being made" the extraction rule licenses by name.
    struct ChannelFacts {
        let topics: [String]
        /// **A statistic, and that word is load-bearing.** III.E.4 permits
        /// storing Analytics data, Reporting data and *statistics* beyond 30
        /// calendar days, where titles and channel names must be refreshed or
        /// deleted. A subscriber count is a statistic by that clause's own
        /// example, so unlike everything else this distiller keeps about a
        /// channel, it is not on the thirty-day clock.
        ///
        /// Kept as YouTube sends it — a string — because it arrives as one and
        /// because a count that overflows an `Int` on some future channel should
        /// fail at whoever parses it rather than here.
        let subscriberCount: String?
        /// **Uploader-supplied keywords, which is why they may be kept at all.**
        /// `0078` recorded the determination for `snippet.tags`: matching a whole
        /// tag against a controlled vocabulary is *reading a supplied label*, not
        /// inferring one. These are the same field one level up, and they reach
        /// the channels tags cannot — a subscription carries no video snippet.
        ///
        /// Already split; see `keywords(from:)` for why that is not `split(" ")`.
        let keywords: [String]
    }

    /// YouTube returns channel keywords as **one space-delimited string with
    /// quoted phrases** — `kpop "girl group" dance` is three keywords, not four.
    ///
    /// Splitting on whitespace would turn every multi-word keyword into
    /// fragments, and a fragment is exactly what `0078`'s guards exist to keep
    /// out: `creator:yg` matched in that measurement because two characters match
    /// noise in any corpus. Whole keywords in, or nothing.
    static func keywords(from raw: String?) -> [String] {
        guard let raw, !raw.isEmpty else { return [] }
        var out: [String] = []
        var current = ""
        var quoted = false
        for character in raw {
            switch character {
            case "\"":
                quoted.toggle()
            case " " where !quoted:
                if !current.isEmpty { out.append(current); current = "" }
            default:
                current.append(character)
            }
        }
        if !current.isEmpty { out.append(current) }
        // An unterminated quote leaves the tail in `current`, which is kept
        // rather than dropped: a malformed keyword string is the uploader's
        // doing and losing the last keyword silently is worse than keeping one
        // that reads oddly.
        return out
    }

    private func channelFacts(from items: [Item]) -> [String: ChannelFacts] {
        var facts: [String: ChannelFacts] = [:]
        for item in items {
            guard let id = item.id else { continue }
            let topics = (item.topicDetails?.topicCategories ?? [])
                .compactMap { URL(string: $0)?.lastPathComponent }
            let subscribers = item.statistics?.subscriberCount
            let keywords = Self.keywords(from: item.brandingSettings?.channel?.keywords)
            facts[id] = ChannelFacts(topics: topics, subscriberCount: subscribers, keywords: keywords)
        }
        return facts
    }

    private func fetchPage(
        token: String, path: String, query: [String: String], cursor: String?, owner: String,
        archive: RawArchive.CaptureRun?
    ) async throws -> Data {
        guard AccountScope.current == owner else { throw YouTubePages.Failure.accountChanged }
        guard var components = URLComponents(string: "\(Self.baseURL)/\(path)") else {
            throw YouTubePages.Failure.invalidResponse
        }
        var query = query
        query["pageToken"] = cursor
        components.queryItems = query.sorted(by: { $0.key < $1.key })
            .map { URLQueryItem(name: $0.key, value: $0.value) }
        guard let url = components.url else { throw YouTubePages.Failure.invalidResponse }

        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 30)
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        let (data, response) = try await URLSession.shared.data(for: request)
        guard AccountScope.current == owner else { throw YouTubePages.Failure.accountChanged }
        guard let status = (response as? HTTPURLResponse)?.statusCode else {
            throw YouTubePages.Failure.invalidResponse
        }
        guard status == 200 else { throw YouTubePages.refusal(status: status, data: data) }
        if let archive {
            await RawArchive.shared.capturePage(archive, request: request, data: data, httpStatus: status)
        }
        return data
    }

    private func record(
        dataType: String,
        itemID: String,
        name: String,
        creator: String,
        detail: String,
        extra: String
    ) -> DistilledRecord {
        DistilledRecord(
            source: "youtube",
            dataType: dataType,
            itemID: itemID,
            name: name,
            creator: creator,
            detail: detail,
            extra: extra,
            collectedAt: Date()
        )
    }

    /// `extra` pairs, skipping the ones the API didn't give us — an empty
    /// `artwork=` is worse than no key at all, since readers treat a present
    /// key as a value.
    private func joined(_ pairs: [String?]) -> String {
        pairs.compactMap { $0 }.joined(separator: ";")
    }

    private func snippetPrefix(_ text: String?) -> String {
        guard let text, !text.isEmpty else { return "" }
        return String(text.replacingOccurrences(of: "\n", with: " ").prefix(120))
    }
}
