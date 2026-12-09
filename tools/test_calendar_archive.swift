import Foundation

@main
struct CalendarArchiveChecks {
    static func main() async throws {
        let ranges = CalendarArchivePages.ranges(count: 801)
        precondition(ranges.flatMap { $0 } == Array(0..<801))
        precondition(ranges.count == 9)
        precondition(CalendarArchivePages.ranges(count: 0).isEmpty)

        var read = 0
        try await CalendarArchivePages.follow { cursor in
            let page = cursor.flatMap(Int.init) ?? 0
            read += 1
            return page < 23 ? String(page + 1) : nil
        }
        precondition(read == 24)
        do {
            try await CalendarArchivePages.follow { _ in "repeated" }
            preconditionFailure("Repeated provider cursor should fail")
        } catch CalendarArchivePages.Failure.repeatedContinuation {}
        let outlook = "https://graph.microsoft.com/v1.0/me/calendars/fixture/calendarView"
        let continuation = "https://graph.microsoft.com/v1.0/users/owner/calendars/fixture/calendarview?%24skip=1000"
        let accepted = try CalendarArchivePages.outlookURL(continuation, matching: outlook)
        precondition(accepted.absoluteString == continuation)
        let encoded = "https://graph.microsoft.com/v1.0/me/calendars/id%2Fone/calendarView"
        let encodedNext = try CalendarArchivePages.outlookURL(encoded + "?%24skip=1000", matching: encoded)
        precondition(encodedNext.absoluteString.hasSuffix("calendarView?%24skip=1000"))
        for invalid in [
            "https://untrusted.invalid/v1.0/me/calendars/fixture/calendarView",
            "https://graph.microsoft.com:8443/v1.0/me/calendars/fixture/calendarView",
            "https://graph.microsoft.com/v1.0/me/calendars/different/calendarView",
            "https://graph.microsoft.com/v1.0/me/messages",
        ] {
            do {
                _ = try CalendarArchivePages.outlookURL(invalid, matching: outlook)
                preconditionFailure("Unexpected continuation accepted")
            } catch CalendarArchivePages.Failure.invalidContinuation {}
        }

        let body = Data(#"""
        {"value":[
          {"id":"event","subject":"排练; cello=1","sensitivity":"normal","body":{"content":"excluded"},
           "attendees":[{"email":"excluded"}],"categories":["Music","Friends"],
           "start":{"dateTime":"2026-12-08T18:30:00.125","timeZone":"UTC","extra":"excluded"},
           "end":{"dateTime":"2026-12-08T20:00:00.000","timeZone":"UTC"}},
          {"id":"private","subject":"excluded","sensitivity":"private"},
          {"id":"personal","subject":"excluded","sensitivity":"personal"},
          {"id":"confidential","subject":"excluded","sensitivity":"confidential"}
        ],"@odata.nextLink":"next"}
        """#.utf8)
        let scoped = try CalendarArchivePages.outlookBody(body, events: true)
        let page = try JSONSerialization.jsonObject(with: scoped) as? [String: Any]
        let events = page?["value"] as? [[String: Any]]
        precondition(events?.count == 1 && page?["written_excluded_count"] as? Int == 3)
        precondition(page?["@odata.nextLink"] as? String == "next")
        let event = events?.first
        precondition(event?["subject"] as? String == "排练; cello=1")
        precondition(event?["categories"] as? [String] == ["Music", "Friends"])
        let start = event?["start"] as? [String: String]
        precondition(start == ["dateTime": "2026-12-08T18:30:00.125", "timeZone": "UTC"])
        precondition(event?["body"] == nil && event?["attendees"] == nil)

        for source in [ReplayArchiveSource.appleCalendar, .googleCalendar, .outlookCalendar] {
            let key = ReplayArchiveFormat.runKey(source: source, id: UUID(), startedAt: Date())
            let page = ReplayArchiveFormat.pageName(runKey: key, number: 1)
            let manifest = ReplayArchiveFormat.manifestName(runKey: key)
            precondition(ReplayArchiveFormat.isRunObject(page, source: source))
            precondition(ReplayArchiveFormat.isRunObject(manifest, source: source))
            precondition(!ReplayArchiveFormat.isRunObject("\(source.filenamePrefix)events__1600000000125.json.gz", source: source))
            precondition(!ReplayArchiveFormat.canUpload(manifest, withPending: [page, manifest]))
        }
        print("Calendar pagination, continuation scoping, raw metadata, and archive format checks passed")
    }
}
