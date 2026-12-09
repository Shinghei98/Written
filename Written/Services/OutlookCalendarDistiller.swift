import Foundation

/// Outlook and Microsoft 365 calendars, through Microsoft Graph v1.0.
///
/// **The third calendar provider, and deliberately the least original.** Its
/// whole job is to produce the same `DistilledRecord` shape `CalendarDistiller`
/// and `GoogleCalendarDistiller` produce, so that nothing downstream learns a
/// third vocabulary: same `data_type`, same `extra` keys, same booked-against-
/// typed distinction, one row per recurring series. Outlook is a measurement of
/// the same thing, not a second kind of thing.
///
/// **`calendarView`, not `/events`.** The events endpoint returns single
/// instances *and* recurring-series masters, leaving the caller to work out how
/// often something actually happened. `calendarView` expands a window into the
/// occurrences that fall inside it, which is what frequency evidence needs —
/// and it is why this file collapses a series back to one row afterwards rather
/// than trying to reconstruct it.
///
/// **`$select` is data minimisation, not bandwidth.** `body`, `bodyPreview`,
/// `attendees`, `attachments`, `onlineMeeting` and `webLink` are all available
/// and none is requested. The one field asked for beyond the obvious is
/// `sensitivity`, which exists so the private and confidential ones can be
/// dropped before anything reads a title.
///
struct OutlookCalendarDistiller {

    enum CalendarError: LocalizedError {
        case notConnected
        case tenantRefused
        case server(String)

        var errorDescription: String? {
            switch self {
            case .notConnected:
                return "Connect Outlook Calendar first."
            case .tenantRefused:
                // **Not "connection failed".** `Calendars.ReadBasic` does not
                // normally need administrator consent, but an organisation can
                // forbid consenting to an unverified publisher — so a work or
                // university account can sign in perfectly and still be
                // refused. That is somebody's IT department, not a broken app,
                // and saying so is the difference between a person retrying
                // forever and a person moving on.
                return "Your Microsoft organisation doesn't allow this connection. "
                     + "You can continue without Outlook Calendar."
            case .server(let detail):
                return detail
            }
        }
    }

    private let oauth: OAuthPKCEService

    init(oauth: OAuthPKCEService) {
        self.oauth = oauth
    }

    // MARK: - Graph shapes

    /// Internal rather than private so the parse can be exercised against a
    /// recorded Graph response without a tenant — see `shape(calendars:)`.
    struct CalendarEntry: Decodable {
        var id: String
        var name: String?
    }

    struct EventEntry: Decodable {
        struct When: Decodable {
            var dateTime: String?
            /// Graph states the zone separately rather than in the string, so a
            /// timestamp parsed without it is silently wrong by hours.
            var timeZone: String?
        }
        var id: String
        var iCalUId: String?
        var subject: String?
        var start: When?
        var end: When?
        var isAllDay: Bool?
        var isCancelled: Bool?
        /// `normal | personal | private | confidential`.
        var sensitivity: String?
        var categories: [String]?
        var showAs: String?
        /// `singleInstance | occurrence | exception | seriesMaster`.
        var type: String?
        var seriesMasterId: String?
    }

    // MARK: - Distillation

    func distill() async throws -> CalendarImportReport {
        let owner = AccountScope.current
        let token = try await oauth.validAccessToken()
        guard AccountScope.current == owner else { throw CalendarArchivePages.Failure.accountChanged }

        let now = Date()
        let window = DateInterval(
            start: now.addingTimeInterval(-Double(AppConfig.calendarLookbackDays) * 86_400),
            end: now.addingTimeInterval(Double(AppConfig.calendarLookaheadDays) * 86_400)
        )
        let archive = await RawArchive.shared.beginRun(source: .outlookCalendar, expectedOwner: owner)
        var records: [DistilledRecord] = []
        var seen: Set<String> = []
        var calendars: [CalendarEntry] = []
        var counts = ["calendar": 0, "event": 0]
        var endpoint = "calendars"

        do {
            try await readPages(
                url: "\(AppConfig.microsoftGraphBase)/me/calendars",
                query: ["$select": CalendarArchivePages.outlookCalendarFields.joined(separator: ","), "$top": "100"],
                areEvents: false, token: token, owner: owner, archive: archive
            ) { (entries: [CalendarEntry]) in
                calendars += entries
                counts["calendar", default: 0] += entries.count
            }
            let chunks = Self.windowChunks(now: now, window: window)
            for calendar in calendars where !CalendarDistiller.isGenerated(calendar.name ?? "") {
                if records.count < AppConfig.maxCalendarEvents { records.append(Self.record(for: calendar)) }
                endpoint = "calendarView"
                for chunk in chunks {
                    try await events(in: calendar.id, window: chunk, token: token, owner: owner, archive: archive) {
                        counts["event", default: 0] += $0.count
                        Self.appendEvents($0, calendar: calendar, records: &records, seen: &seen)
                    }
                }
            }
        } catch {
            if let archive {
                await RawArchive.shared.finishRun(
                    archive, shortfalls: [.init(endpoint: endpoint, reason: CalendarArchivePages.Failure.code(for: error),
                                                dataTypes: ["raw_archive"])],
                    observedObjects: counts, requestedWindow: window
                )
            }
            throw error
        }

        var saved = !AppConfig.rawArchiveEnabled
        if let archive {
            saved = await RawArchive.shared.finishRun(
                archive, shortfalls: [], observedObjects: counts, requestedWindow: window
            )
        }
        return CalendarImportReport(records: records, archiveStaged: saved)
    }

    /// Projection used by the recorded Microsoft Graph response probe.
    static func shape(calendars: [(CalendarEntry, [EventEntry])]) -> [DistilledRecord] {
        var records: [DistilledRecord] = []
        var seen: Set<String> = []
        for (calendar, events) in calendars where !CalendarDistiller.isGenerated(calendar.name ?? "") {
            guard records.count < AppConfig.maxCalendarEvents else { break }
            records.append(Self.record(for: calendar))
            appendEvents(events, calendar: calendar, records: &records, seen: &seen)
        }
        return records
    }

    private static func appendEvents(
        _ events: [EventEntry], calendar: CalendarEntry, records: inout [DistilledRecord], seen: inout Set<String>
    ) {
        for event in events where records.count < AppConfig.maxCalendarEvents {
            guard let record = Self.record(for: event, calendarName: calendar.name ?? ""),
                  seen.insert(record.itemID).inserted else { continue }
            records.append(record)
        }
    }

    // MARK: - Requests

    private struct Page<Item: Decodable>: Decodable {
        let value: [Item]
        let nextLink: String?

        enum CodingKeys: String, CodingKey {
            case value
            case nextLink = "@odata.nextLink"
        }
    }

    /// Keep the existing year-long windows ordered from today outward.
    private static func windowChunks(now: Date, window: DateInterval) -> [DateInterval] {
        let year: TimeInterval = 365 * 86_400
        let back = now.timeIntervalSince(window.start)
        let ahead = window.end.timeIntervalSince(now)
        var chunks: [DateInterval] = []
        var offset: TimeInterval = 0
        while offset < max(back, ahead) {
            let next = offset + year
            if offset < ahead {
                chunks.append(DateInterval(start: now.addingTimeInterval(offset), end: now.addingTimeInterval(min(next, ahead))))
            }
            if offset < back {
                chunks.append(DateInterval(start: now.addingTimeInterval(-min(next, back)), end: now.addingTimeInterval(-offset)))
            }
            offset = next
        }
        return chunks
    }

    private func events(
        in calendarID: String, window: DateInterval, token: String, owner: String,
        archive: RawArchive.CaptureRun?, consume: ([EventEntry]) -> Void
    ) async throws {
        let iso = ISO8601DateFormatter()
        let encodedID = calendarID.addingPercentEncoding(withAllowedCharacters: .alphanumerics) ?? calendarID
        try await readPages(
            url: "\(AppConfig.microsoftGraphBase)/me/calendars/\(encodedID)/calendarView",
            query: [
                "startDateTime": iso.string(from: window.start),
                "endDateTime": iso.string(from: window.end),
                "$select": CalendarArchivePages.outlookEventFields.joined(separator: ","),
                "$top": "1000",
            ],
            areEvents: true, token: token, owner: owner, archive: archive, consume: consume
        )
    }

    private func readPages<Item: Decodable>(
        url: String, query: [String: String], areEvents: Bool, token: String, owner: String,
        archive: RawArchive.CaptureRun?, consume: ([Item]) -> Void
    ) async throws {
        guard var initial = URLComponents(string: url) else { throw CalendarArchivePages.Failure.invalidContinuation }
        initial.queryItems = query.sorted(by: { $0.key < $1.key }).map { URLQueryItem(name: $0.key, value: $0.value) }
        guard let initialURL = initial.url else { throw CalendarArchivePages.Failure.invalidContinuation }

        try await CalendarArchivePages.follow { cursor in
            let requestURL = try cursor.map { try CalendarArchivePages.outlookURL($0, matching: url) } ?? initialURL
            let (request, data, status) = try await get(requestURL, token: token, owner: owner)
            let scoped = try CalendarArchivePages.outlookBody(data, events: areEvents)
            if let archive {
                await RawArchive.shared.capturePage(
                    archive, request: request, data: scoped, httpStatus: status, bodyFiltered: true
                )
            }
            let page = try JSONDecoder().decode(Page<Item>.self, from: scoped)
            consume(page.value)
            return page.nextLink
        }
    }

    private func get(_ url: URL, token: String, owner: String) async throws -> (URLRequest, Data, Int) {
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 30)
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.setValue("outlook.timezone=\"UTC\"", forHTTPHeaderField: "Prefer")

        for attempt in 0...1 {
            guard AccountScope.current == owner else { throw CalendarArchivePages.Failure.accountChanged }
            let (data, response) = try await URLSession.shared.data(for: request)
            guard AccountScope.current == owner else { throw CalendarArchivePages.Failure.accountChanged }
            let http = response as? HTTPURLResponse
            let status = http?.statusCode ?? 0
            if (200..<300).contains(status) { return (request, data, status) }
            if status == 403 { throw CalendarError.tenantRefused }
            if status == 429, attempt == 0 {
                let wait = Double(http?.value(forHTTPHeaderField: "Retry-After") ?? "") ?? 2
                if wait.isFinite, (0...30).contains(wait) {
                    try await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000))
                    continue
                }
            }
            let detail = (try? JSONSerialization.jsonObject(with: data) as? [String: Any])
                .flatMap { ($0["error"] as? [String: Any])?["message"] as? String }
            let message = detail ?? "Outlook Calendar said \(status)."
            if status == 401, BuildKind.showsDiagnostics {
                let claims = Self.claims(of: token)
                throw CalendarError.server("\(message) | aud=\(claims["aud"] ?? "-") scp=\(claims["scp"] ?? "-")")
            }
            throw CalendarError.server(message)
        }
        throw CalendarArchivePages.Failure.unreadablePage
    }

    // MARK: - Normalization

    /// Nil for anything that is not an arranged, readable event.
    static func record(for event: EventEntry, calendarName: String) -> DistilledRecord? {
        if event.isCancelled == true { return nil }

        // **`private` and `confidential` never reach a title read**, and
        // `personal` joins them for V1. The field exists precisely so the
        // owner's own classification can be honoured, and honouring it costs
        // only the events somebody already marked as not for sharing.
        guard CalendarArchivePages.isNormalOutlookEvent(event.sensitivity) else { return nil }

        let title = (event.subject ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !title.isEmpty else { return nil }
        // Holidays copied into a primary calendar as ordinary events, which no
        // calendar-level test can see. Shared with the other two paths.
        if PublicHolidays.matches(title) { return nil }

        var extras: [String] = []
        extras.append("calendar=\(calendarName)")
        // **Exchange, not caldav.** The Apple path stamps `caldav` for a server
        // calendar; naming the protocol honestly is what lets the Exchange
        // duplication be found later rather than guessed at.
        extras.append("cal_type=exchange")

        // **Said out loud rather than silently defaulted.** An unrecognised
        // zone name means the timestamps on this row are in UTC when they were
        // meant to be somewhere else, which is a wrong hour that looks exactly
        // like a right one. Stamping it is what makes it findable later.
        if let stated = event.start?.timeZone,
           !stated.isEmpty,
           Self.zone(named: stated) == nil {
            extras.append("tz_unresolved=\(stated)")
        }

        // `Calendar.current`, so `weekday` and `hour` mean the same thing here
        // as they do for Apple Calendar. Deriving them in the *event's* zone
        // would be defensible on its own — an evening event is an evening where
        // it happens — but it would make this connector disagree with the other
        // two feeding `ListeningHighlights.shape`, and one definition of
        // "evening" across three calendars is worth more than being right about
        // events somebody attended in another timezone.
        let iso = ISO8601DateFormatter()
        if let start = Self.parse(event.start) {
            extras.append("start=\(iso.string(from: start))")
            let parts = Calendar.current.dateComponents([.weekday, .hour], from: start)
            if let weekday = parts.weekday {
                extras.append("weekday=\(weekday)")
                extras.append("weekend=\((weekday == 1 || weekday == 7) ? 1 : 0)")
            }
            if let hour = parts.hour { extras.append("hour=\(hour)") }

            if let end = Self.parse(event.end) {
                extras.append("end=\(iso.string(from: end))")
                if end > start {
                    extras.append("duration_min=\(Int(end.timeIntervalSince(start) / 60))")
                }
            }
        }

        if event.isAllDay == true { extras.append("all_day=1") }
        if event.seriesMasterId != nil || event.type == "occurrence"
            || event.type == "exception" {
            extras.append("recurring=1")
        }
        if let categories = event.categories, !categories.isEmpty {
            extras.append("categories=\(categories.prefix(6).joined(separator: "|"))")
        }
        if let showAs = event.showAs, !showAs.isEmpty {
            extras.append("show_as=\(showAs)")
        }

        // **No `booked=1`, and this is the honest gap in the source.**
        // `booked` on the other two paths comes from an organiser and a
        // ticketing `url` — the two fields that tell a booking somebody paid
        // for from a reminder they typed. `Calendars.ReadBasic` returns
        // neither, by design, and asking for `Calendars.Read` to get them would
        // also hand over every event body. So every Outlook event resolves to
        // `scheduled`, and the strongest claim the calendar source can make is
        // one this provider cannot make at all. Worth revisiting only if
        // `booked` turns out to carry the source.

        return DistilledRecord(
            source: "outlook_calendar",
            dataType: "event",
            // The series where there is one, so the same weekly event is one
            // row across every occurrence in the window. `iCalUId` is stable
            // across calendars where Graph supplies it.
            itemID: event.seriesMasterId ?? event.iCalUId ?? event.id,
            name: title,
            // Deliberately empty. The other paths put an organiser here; this
            // scope returns none, and inventing a value would make the column
            // mean two things.
            creator: "",
            detail: "",
            extra: extras.joined(separator: ";"),
            collectedAt: Date()
        )
    }

    /// The calendar itself — a container, and the semantic layer treats it as
    /// one: no action, no evidence, captured because it explains the rows.
    static func record(for calendar: CalendarEntry) -> DistilledRecord {
        DistilledRecord(
            source: "outlook_calendar",
            dataType: "calendar",
            itemID: calendar.id,
            name: calendar.name ?? "",
            creator: "",
            detail: "",
            extra: "type=exchange;subscribed=0",
            collectedAt: Date()
        )
    }

    /// Graph sends `2026-08-13T09:00:00.0000000` with the zone in a sibling
    /// field, so the fractional seconds have to be tolerated and the `Z` is
    /// supplied by the `Prefer: outlook.timezone="UTC"` header rather than by
    /// the string.
    /// **The zone is a separate field and must be read, not assumed.**
    ///
    /// Graph writes `dateTime` with no offset in it — `2026-08-20T19:30:00.0000000`
    /// — and states the zone beside it. The first version of this function took
    /// the string alone and appended `Z`, so a 19:30 Hong Kong dinner was stored
    /// as 19:30 UTC: eight hours out, in a field nothing downstream can sanity
    /// check, with `hour=` and `weekday=` derived from it and therefore wrong
    /// too. `EventEntry.When` carried a comment warning of exactly this while
    /// the parse ignored it.
    ///
    /// **`Prefer: outlook.timezone="UTC"` is sent on every request, so in
    /// practice the zone comes back UTC and the naive version would have been
    /// right nearly always** — which is the argument for fixing it rather than
    /// leaving it. A bug that only appears when Microsoft declines a preference
    /// header is one nobody would find.
    static func parse(_ when: EventEntry.When?) -> Date? {
        guard let raw = when?.dateTime, !raw.isEmpty else { return nil }
        // Seven fractional digits, which nothing here reads and which
        // `ISO8601DateFormatter` rejects in some combinations. Seconds are the
        // finest granularity anything downstream asks for.
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy-MM-dd'T'HH:mm:ss"
        formatter.timeZone = zone(named: when?.timeZone) ?? .gmt
        return formatter.date(from: String(raw.prefix(19)))
    }

    /// The access token's own claims, for diagnosing a refusal.
    ///
    /// A Microsoft access token is a JWT and its payload is base64url in the
    /// middle segment — readable without verification, which is all that is
    /// wanted here. **Nothing branches on this**: it is only ever put in an
    /// error message, so a token shape that fails to decode costs a diagnosis
    /// rather than a distillation.
    static func claims(of token: String) -> [String: String] {
        let parts = token.split(separator: ".")
        guard parts.count >= 2 else { return [:] }
        var payload = String(parts[1])
            .replacingOccurrences(of: "-", with: "+")
            .replacingOccurrences(of: "_", with: "/")
        while payload.count % 4 != 0 { payload += "=" }
        guard let data = Data(base64Encoded: payload),
              let object = try? JSONSerialization.jsonObject(with: data),
              let dictionary = object as? [String: Any] else { return [:] }
        return dictionary.compactMapValues { value in
            (value as? String) ?? (value as? CustomStringConvertible)?.description
        }
    }

    /// Nil for a zone name this platform does not recognise, which is a real
    /// case: Graph can answer with Windows names like `China Standard Time`
    /// rather than IANA ones. Nil is not treated as UTC silently — the caller
    /// stamps `tz_unresolved=` so a wrong hour is visible in the row instead of
    /// being indistinguishable from a right one.
    static func zone(named name: String?) -> TimeZone? {
        guard let name, !name.isEmpty else { return nil }
        if name.caseInsensitiveCompare("UTC") == .orderedSame { return .gmt }
        return TimeZone(identifier: name) ?? TimeZone(abbreviation: name)
    }
}
