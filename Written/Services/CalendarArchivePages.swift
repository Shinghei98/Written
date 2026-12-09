import Foundation

struct CalendarImportReport {
    let records: [DistilledRecord]
    let archiveStaged: Bool
}

enum CalendarArchivePages {
    enum Failure: Error, LocalizedError {
        case accountChanged
        case repeatedContinuation
        case invalidContinuation
        case unreadablePage

        var errorDescription: String? {
            switch self {
            case .accountChanged: return "The Written account changed during calendar import."
            case .repeatedContinuation: return "The calendar service returned the same continuation twice."
            case .invalidContinuation: return "The calendar service returned an invalid continuation."
            case .unreadablePage: return "The calendar service returned an unreadable page."
            }
        }

        static func code(for error: Error) -> String {
            if let failure = error as? Self { return String(describing: failure) }
            let error = error as NSError
            return "\(error.domain):\(error.code)"
        }
    }

    static let googleCalendarFields = "kind,nextPageToken,items(id,summary,primary,accessRole,timeZone)"
    static let googleEventFields = "kind,nextPageToken,timeZone,items(id,summary,location,htmlLink,status,"
        + "start,end,organizer(email,displayName,self),recurringEventId,recurrence,originalStartTime,"
        + "eventType,created,updated,visibility,transparency)"

    static let outlookCalendarFields = ["id", "name"]
    static let outlookEventFields = [
        "id", "iCalUId", "subject", "start", "end", "isAllDay", "isCancelled",
        "sensitivity", "categories", "showAs", "type", "seriesMasterId",
    ]

    static func follow(_ read: (String?) async throws -> String?) async throws {
        var cursor: String?
        var visited: Set<String> = []
        repeat {
            try Task.checkCancellation()
            cursor = try await read(cursor)
            if let value = cursor {
                if value.isEmpty { return }
                guard visited.insert(value).inserted else { throw Failure.repeatedContinuation }
            }
        } while cursor != nil
    }

    static func outlookURL(_ continuation: String, matching initialURL: String) throws -> URL {
        guard let candidate = URLComponents(string: continuation),
              let initial = URLComponents(string: initialURL),
              candidate.scheme?.lowercased() == "https",
              candidate.host?.lowercased() == "graph.microsoft.com",
              candidate.port == nil || candidate.port == 443,
              candidate.user == nil, candidate.password == nil, candidate.fragment == nil,
              let target = outlookCalendarPath(candidate.percentEncodedPath),
              let original = outlookCalendarPath(initial.percentEncodedPath), target == original,
              let url = candidate.url else {
            throw Failure.invalidContinuation
        }
        return url
    }

    private static func outlookCalendarPath(_ path: String) -> [String]? {
        let components = path.split(separator: "/").map(String.init)
        guard components.count >= 3, components[0] == "v1.0" else { return nil }
        let offset: Int
        switch components[1].lowercased() {
        case "me": offset = 2
        case "users": offset = 3
        default: return nil
        }
        let endpoint = Array(components.dropFirst(offset))
        guard endpoint.first?.lowercased() == "calendars" else { return nil }
        if endpoint.count == 1 { return ["calendars"] }
        if endpoint.count == 3, endpoint[2].lowercased() == "calendarview",
           let calendarID = endpoint[1].removingPercentEncoding {
            return ["calendars", calendarID, "calendarview"]
        }
        return nil
    }

    static func isNormalOutlookEvent(_ sensitivity: String?) -> Bool {
        (sensitivity ?? "normal").lowercased() == "normal"
    }

    /// Preserve the requested provider values while enforcing Outlook's existing
    /// private-event and field exclusions before an archive reaches disk.
    static func outlookBody(_ data: Data, events: Bool) throws -> Data {
        guard let page = try JSONSerialization.jsonObject(with: data) as? [String: Any],
              let rows = page["value"] as? [[String: Any]] else { throw Failure.unreadablePage }
        let allowed = Set(events ? outlookEventFields : outlookCalendarFields)
        let archived = rows.compactMap { row -> [String: Any]? in
            if events {
                if let value = row["sensitivity"], !(value is String), !(value is NSNull) { return nil }
                guard isNormalOutlookEvent(row["sensitivity"] as? String) else { return nil }
            }
            var selected = row.filter { allowed.contains($0.key) }
            for key in ["start", "end"] {
                if let timestamp = selected[key] as? [String: Any] {
                    selected[key] = timestamp.filter { $0.key == "dateTime" || $0.key == "timeZone" }
                } else if selected[key] != nil {
                    selected.removeValue(forKey: key)
                }
            }
            return selected
        }
        var result: [String: Any] = [
            "value": archived,
            "written_excluded_count": rows.count - archived.count,
        ]
        for key in ["@odata.context", "@odata.nextLink"] {
            result[key] = page[key] as? String
        }
        return try JSONSerialization.data(withJSONObject: result, options: [.sortedKeys])
    }

    static func ranges(count: Int, pageSize: Int = 100) -> [Range<Int>] {
        stride(from: 0, to: count, by: pageSize).map { $0..<min($0 + pageSize, count) }
    }
}
