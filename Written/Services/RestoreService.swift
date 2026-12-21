import Foundation

/// Reads an account's state back out of Postgres.
///
/// The missing half of `SyncService`. Sync has pushed since the backend landed
/// and nothing has ever pulled, which made the server a backup nobody restored
/// from: every row safe in Postgres, and a reinstall or a new phone starting at
/// bare soil regardless.
///
/// Everything here is a plain `GET` under row-level security — the access token
/// is the user's own, so `auth.uid()` decides what comes back and there is no
/// user id in any query. `RecordStore` is now a cache in front of this rather
/// than the record itself.
actor RestoreService {

    static let shared = RestoreService()

    /// Everything one account has on the server.
    struct Snapshot {
        var records: [DistilledRecord] = []
        var connectedSources: Set<String> = []
        var personality: PersonalityAnalysis?
        var bans = BanList()
        var lifestyle: Lifestyle?
        var identity = IdentitySummary()
        var treeSeed: UInt64?
        var lastCollectedAt: Date?

        /// Whether the server holds a *typed* birthday rather than a year.
        ///
        /// **Not derivable from `identity.age`**, which is filled from either
        /// `birth_date` or `birth_year`, so a Health-derived account and one
        /// whose exact date never landed look identical through it. This is the
        /// one thing `repairIdentityPush` has to be able to tell apart: the
        /// exact date is written by two paths that both push in a detached
        /// `Task` and neither of which re-asks, so a push that failed is
        /// permanent and invisible unless something notices the column is empty
        /// while the device still holds the answer.
        var hasExactBirthday = false

        /// The `0034` columns, as *presence* rather than value.
        ///
        /// `repairIdentityPush` is the only reader and the only question it asks
        /// is whether the server is empty while the device holds an answer — the
        /// same guard `hasExactBirthday` exists for. What the column says when it
        /// does hold something is `loadProfile`'s business, and it has already
        /// adopted it by the time this is read.
        var hasExplored = false
        var hasInterest = false
        var hasCommunicationStyle = false
    }

    /// The derived health figures, which are all that ever leaves the device.
    ///
    /// Kept as one value rather than four loose optionals because they are
    /// written and read as a set: a restore that produced sports without a
    /// chronotype would be a half-applied answer, and the lifestyle card would
    /// have no way to tell that from "no data".
    struct Lifestyle {
        var chronotype: LifestyleHighlights.Chronotype?
        var sports: [LifestyleHighlights.Sport] = []
        var hourlyActivity: [Double] = []
        var averageDailySteps: Int?
    }

    private(set) var lastError: String?

    func hydrate(
        owner: String,
        onConnections: @MainActor @Sendable (Set<String>) -> Void
    ) async -> Snapshot? {
        guard let token = await SupabaseAuth.shared.validAccessToken(),
              await SupabaseAuth.shared.userID == owner, AccountScope.current == owner else { return nil }

        var snapshot = Snapshot()
        do {
            // **Five independent reads, not five waits.** These were awaited one
            // after another, so signing in cost the sum of every round trip
            // rather than the longest — and the records leg is itself several
            // serial pages, so everything else queued behind the slowest thing
            // here. The garden and the chat list both wait on this, which is
            // what "it takes a tremendous time to render" was.
            //
            // The same rule `AppleMusicDistiller` already follows and this
            // file did not: independent fetches run concurrently. Nothing here
            // reads anything another produces — only `lastCollectedAt` depends
            // on the records, and that is computed after they land.
            //
            // Records stay internally serial: each page is asked for only once
            // the previous one has proved to be full, which is the one ordering
            // that cannot be lifted without a separate count.
            async let records = allRecords(token: token, owner: owner)
            async let profile = profileValues(token: token)
            async let connections = connectionValues(token: token, owner: owner)
            async let lifestyle = lifestyleValues(token: token)
            async let bans = banValues(token: token)

            // A slow page of records must not hide an already connected garden.
            // Only publish connection names here. Records and bans stay atomic.
            snapshot.connectedSources = try await connections
            guard AccountScope.current == owner, !Task.isCancelled else { return nil }
            await onConnections(snapshot.connectedSources)
            let restored = try await records
            snapshot.personality = PersonalityAnalysis.resolve(restored)
            snapshot.records = restored.filter { $0.source != ChatGPTDistiller.source }
            snapshot.lastCollectedAt = snapshot.records.map(\.collectedAt).max()
            let savedProfile = try await profile
            snapshot.lifestyle = try await lifestyle
            snapshot.bans = try await bans
            guard AccountScope.current == owner, !Task.isCancelled else { return nil }
            applyProfile(savedProfile, to: &snapshot)
            lastError = nil
            return snapshot
        } catch {
            // A failed restore leaves the cache in place rather than blanking the
            // garden — offline is not the same as "this account has nothing".
            lastError = error.localizedDescription
            return nil
        }
    }

    /// Lightweight check while a bud is waiting. No reply text, other sources
    /// or profile fields are fetched. Both IDs must still describe this import.
    func personalityAnalysis(owner: String) async throws -> PersonalityAnalysis? {
        guard let token = await SupabaseAuth.shared.validAccessToken(),
              await SupabaseAuth.shared.userID == owner, AccountScope.current == owner
        else { throw ChatGPTDistiller.Failure.accountChanged }
        let rows = try await get(
            path: "rest/v1/summary_distilled_records", token: token,
            query: [
                .init(name: "select", value: "source,data_type,item_id,extra,collected_at,removed_at"),
                .init(name: "user_id", value: "eq." + owner),
                .init(name: "source", value: "eq." + ChatGPTDistiller.source),
                .init(name: "item_id", value: "eq.current"),
                .init(name: "data_type", value: "in.(personality_v4,personality_result)")
            ])
        return PersonalityAnalysis.resolve(rows.compactMap(Self.record(from:)))
    }

    // MARK: - Records

    /// Every distilled row, in pages, summarised across every run.
    ///
    /// Reads the `summary_distilled_records` view rather than the table. The
    /// table is append-only — one set of rows per distillation, kept forever —
    /// and the view reduces that to the latest row per item, which is the
    /// combined picture the dashboard wants. Reading the table directly would
    /// return every run at once and count everything as many times as it has
    /// been distilled.
    ///
    /// **PostgREST answers at most `maxRowsPerRequest` rows and says nothing
    /// about it.** No error, no flag — a `200 OK` carrying the first thousand of
    /// however many there are. The summary passed a thousand some time ago, so
    /// an unranged read would restore a healthy-looking fraction of a library
    /// and quietly get every artist count wrong. An offset asks for the
    /// rest — and it matters more over time, not less, since the summary only
    /// grows as new items appear across runs. Give each page its own URL.
    private func allRecords(token: String, owner: String) async throws -> [DistilledRecord] {
        var all: [DistilledRecord] = []
        var offset = 0

        while true {
            try Task.checkCancellation()
            guard AccountScope.current == owner else { throw ChatGPTDistiller.Failure.accountChanged }
            let page = try await get(
                path: "rest/v1/summary_distilled_records",
                token: token,
                query: [
                    URLQueryItem(
                        name: "select",
                        value: "source,data_type,item_id,name,creator,detail,extra,collected_at,removed_at,removed_reason"
                    ),
                    URLQueryItem(name: "user_id", value: "eq." + owner),
                    URLQueryItem(name: "order", value: "source.asc,data_type.asc,item_id.asc"),
                    URLQueryItem(name: "limit", value: String(Self.maxRowsPerRequest)),
                    URLQueryItem(name: "offset", value: String(offset))
                ]
            )

            all += page.compactMap(Self.record(from:))
            // A short page is the last page. Asking again would cost a round trip
            // to be told the same thing.
            if page.count < Self.maxRowsPerRequest { break }
            offset += Self.maxRowsPerRequest

            // A runaway guard, not a limit anyone should hit: 50 pages is
            // 50,000 rows, an order of magnitude past the largest real library.
            if offset >= Self.maxRowsPerRequest * 50 { break }
        }
        return all
    }

    /// PostgREST's default ceiling. Matching it exactly means a full page is an
    /// unambiguous "there may be more".
    private static let maxRowsPerRequest = 1_000

    /// One row back into the shape the app works in.
    ///
    /// Reverses both changes `SyncService.row(for:)` makes on the way out:
    /// `extra` is a JSON object on the server and `key=value;…` here, and the
    /// removal note lives in real columns there but inside `extra` here, where
    /// `isRemovedByUser` looks for it.
    private static func record(from row: [String: Any]) -> DistilledRecord? {
        guard let source = row["source"] as? String,
              let dataType = row["data_type"] as? String,
              let itemID = row["item_id"] as? String,
              let collected = (row["collected_at"] as? String).flatMap(parseDate)
        else { return nil }

        var pairs: [String] = []
        if let extra = row["extra"] as? [String: Any] {
            // Sorted so a record round-trips to the same string every time;
            // dictionary order is not stable and `extra` is compared as text.
            for key in extra.keys.sorted() {
                let value = String(describing: extra[key] ?? "")
                guard !value.isEmpty else { continue }
                pairs.append("\(key)=\(value)")
            }
        }
        if let removedAt = row["removed_at"] as? String {
            pairs.append("\(DistilledRecord.removalKey)=\(removedAt)")
            if let reason = row["removed_reason"] as? String {
                pairs.append("removed_reason=\(reason)")
            }
        }

        return DistilledRecord(
            source: source,
            dataType: dataType,
            itemID: itemID,
            name: row["name"] as? String ?? "",
            creator: row["creator"] as? String ?? "",
            detail: row["detail"] as? String ?? "",
            extra: pairs.joined(separator: ";"),
            collectedAt: collected
        )
    }

    // MARK: - The user object

    /// Fetching and interpreting are separated so the fetch can run alongside
    /// the others — see `hydrate`. The reasoning below is unchanged; only the
    /// moment it runs is.
    private func profileValues(token: String) async throws -> [String: Any]? {
        try await get(
            path: "rest/v1/users",
            token: token,
            query: [URLQueryItem(
                name: "select",
                value: "birth_date,birth_year,sex,place,tree_seed,"
                     + "has_explored,interested_in,flirt_level,response_time"
            )]
        ).first
    }

    private func applyProfile(_ row: [String: Any]?, to snapshot: inout Snapshot) {
        guard let row else { return }

        // Age is derived, never stored — a number written down on a birthday is
        // wrong the next one. See migration 0003.
        //
        // Two precisions, and the exact one wins. `birth_date` is only set when
        // the user typed a full birthday; `birth_year` is what HealthKit gives,
        // which deliberately keeps the year alone. Reading only the date — as
        // this did at first — left every Health-derived account with no age at
        // all, because that column is null for all of them.
        if let birth = (row["birth_date"] as? String).flatMap(Self.parseDay) {
            snapshot.identity.age = Calendar.current
                .dateComponents([.year], from: birth, to: Date()).year
            // Mirrored locally on the way past, so the onboarding gate knows
            // this account has already answered.
            //
            // **It narrows the window and no longer has to close it.** This
            // runs after `AppShell` mounts, which is far too late to decide a
            // route; what closes the window is `SupabaseAuth.loadProfile`,
            // which reads the same column inside `restoreSession` — before
            // `RootView` recomputes the route. This is the second of the two
            // and costs nothing when the first has already run.
            Identity.save(birthday: birth)
            snapshot.hasExactBirthday = true
        } else if let year = (row["birth_year"] as? NSNumber)?.intValue {
            // Accurate to within a year, which is the best this column can do:
            // without a month and day there is no telling whether the birthday
            // has passed.
            let thisYear = Calendar.current.component(.year, from: Date())
            let age = thisYear - year
            if (0...130).contains(age) { snapshot.identity.age = age }
        }
        snapshot.identity.sex = row["sex"] as? String
        snapshot.identity.place = row["place"] as? String

        // Presence only — see the note on these fields. `interested_in` counts
        // as absent when it is an empty array as well as when it is null, since
        // `needsInterest` reads an empty set as nobody having answered.
        snapshot.hasExplored = row["has_explored"] as? Bool == true
        snapshot.hasInterest = !((row["interested_in"] as? [String]) ?? []).isEmpty
        snapshot.hasCommunicationStyle =
            row["flirt_level"] is String && row["response_time"] is String
        if let seed = row["tree_seed"] as? NSNumber {
            snapshot.treeSeed = seed.uint64Value
        }
    }

    private func connectionValues(token: String, owner: String) async throws -> Set<String> {
        let rows = try await get(
            path: "rest/v1/source_connections",
            token: token,
            query: [
                URLQueryItem(name: "select", value: "source"),
                URLQueryItem(name: "user_id", value: "eq." + owner)
            ]
        )
        return Set(rows.compactMap { $0["source"] as? String })
    }

    // MARK: - Health, derived only

    private func lifestyleValues(token: String) async throws -> Lifestyle? {
        let signalRows = try await get(
            path: "rest/v1/summary_health_signals",
            token: token,
            query: [URLQueryItem(
                name: "select",
                value: "chronotype_label,median_wake_minutes,spread_minutes,days_observed,average_daily_steps,hourly_activity"
            )]
        )
        let sportRows = try await get(
            path: "rest/v1/summary_health_sports",
            token: token,
            query: [
                URLQueryItem(name: "select", value: "sport,sessions,minutes"),
                URLQueryItem(name: "order", value: "minutes.desc")
            ]
        )

        // No row at all means Health was never connected on this account, which
        // is different from connected-and-empty; leave `lifestyle` nil so the
        // card draws nothing rather than drawing zeroes.
        guard let signals = signalRows.first else { return nil }

        var lifestyle = Lifestyle()
        if let label = signals["chronotype_label"] as? String,
           let median = signals["median_wake_minutes"] as? Int {
            lifestyle.chronotype = LifestyleHighlights.Chronotype(
                medianWakeMinutes: median,
                spreadMinutes: signals["spread_minutes"] as? Int ?? 0,
                label: label,
                days: signals["days_observed"] as? Int ?? 0
            )
        }
        lifestyle.averageDailySteps = signals["average_daily_steps"] as? Int
        lifestyle.hourlyActivity = (signals["hourly_activity"] as? [Any])?
            .compactMap { ($0 as? NSNumber)?.doubleValue } ?? []
        lifestyle.sports = sportRows.compactMap { row in
            guard let name = row["sport"] as? String else { return nil }
            return LifestyleHighlights.Sport(
                name: name,
                sessions: row["sessions"] as? Int ?? 0,
                minutes: row["minutes"] as? Int ?? 0
            )
        }
        return lifestyle
    }

    // MARK: - Bans

    private func banValues(token: String) async throws -> BanList {
        let rows = try await get(
            path: "rest/v1/bans",
            token: token,
            query: [URLQueryItem(name: "select", value: "kind,value,banned_at")]
        )

        var bans = BanList()
        for row in rows {
            guard let rawKind = row["kind"] as? String,
                  let kind = BanList.Kind(rawValue: rawKind),
                  let value = row["value"] as? String
            else { continue }
            bans.add(kind, value)
        }
        return bans
    }

    // MARK: - Transport

    private enum RestoreError: LocalizedError {
        case server(String)
        var errorDescription: String? { if case .server(let m) = self { return m } else { return nil } }
    }

    private func get(
        path: String,
        token: String,
        query: [URLQueryItem]
    ) async throws -> [[String: Any]] {
        var components = URLComponents(
            url: AppConfig.supabaseURL.appendingPathComponent(path),
            resolvingAgainstBaseURL: false
        )
        components?.queryItems = query
        guard let url = components?.url else { throw RestoreError.server("Bad restore URL.") }

        var request = URLRequest(url: url)
        request.cachePolicy = .reloadIgnoringLocalCacheData
        request.setValue(AppConfig.supabaseAnonKey, forHTTPHeaderField: "apikey")
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")

        let (data, response) = try await URLSession.shared.data(for: request)
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard (200..<300).contains(status) else {
            let detail = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])
                .flatMap { $0?["message"] as? String }
            throw RestoreError.server(detail ?? "Restore failed (\(status)).")
        }
        guard let rows = try JSONSerialization.jsonObject(with: data) as? [[String: Any]] else {
            throw RestoreError.server("Invalid restore response.")
        }
        return rows
    }

    /// Postgres timestamps come back as `2026-07-28T14:30:04.368075+00:00`, with
    /// fractional seconds that the plain ISO-8601 formatter rejects outright.
    private static func parseDate(_ text: String) -> Date? {
        let withFraction = ISO8601DateFormatter()
        withFraction.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return withFraction.date(from: text) ?? ISO8601DateFormatter().date(from: text)
    }

    /// A `date` column is `2001-04-17` — no time, so the timestamp parsers above
    /// return nil for it.
    private static func parseDay(_ text: String) -> Date? {
        let formatter = DateFormatter()
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.timeZone = TimeZone(secondsFromGMT: 0)
        formatter.dateFormat = "yyyy-MM-dd"
        return formatter.date(from: text)
    }
}
