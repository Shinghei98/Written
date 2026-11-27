import SwiftUI

/// **What Written read from Google, exactly as it was read — staging only.**
///
/// Built for Google's OAuth verification (2026-11-21): the reviewer asked to
/// see "the full operational functionality of every requested scope", and the
/// Memories page cannot show that for Calendar — a calendar row reaches it only
/// after server-side classification and extraction, which do not run on a
/// fresh connection. This page reads `DistillViewModel.records` directly, so
/// it shows the moment a distill lands.
///
/// Reached from Settings → Connected accounts, and only where
/// `BuildKind.showsDiagnostics` is true (Debug and TestFlight), which is also
/// where the Google sources are offered. Nothing here writes anything.
struct GoogleDataView: View {
    @ObservedObject var viewModel: DistillViewModel

    private var calendars: [DistilledRecord] {
        viewModel.records
            .filter { $0.source == "google_calendar" && $0.dataType == "calendar" }
            .sorted { ($0.name, $0.itemID) < ($1.name, $1.itemID) }
    }

    private var events: [DistilledRecord] {
        viewModel.records
            .filter { $0.source == "google_calendar" && $0.dataType == "event" }
            // Booked first, then by start; ties broken on id because
            // `Array.sort` is not stable.
            .sorted {
                let a = ($0.extraValue("booked") == "1" ? 0 : 1, $0.extraValue("start") ?? "", $0.itemID)
                let b = ($1.extraValue("booked") == "1" ? 0 : 1, $1.extraValue("start") ?? "", $1.itemID)
                return a < b
            }
    }

    private static let youTubeGroups: [(label: String, type: String)] = [
        ("Subscriptions", "subscription"),
        ("Liked videos", "liked_video"),
        ("Your playlists", "playlist"),
    ]

    private var youTube: [(label: String, rows: [DistilledRecord])] {
        let all: [DistilledRecord] = viewModel.records.filter { $0.source == "youtube" }
        var groups: [(label: String, rows: [DistilledRecord])] = []
        for group in Self.youTubeGroups {
            let rows: [DistilledRecord] = all
                .filter { $0.dataType == group.type }
                .sorted { ($0.name, $0.itemID) < ($1.name, $1.itemID) }
            groups.append((group.label, rows))
        }
        return groups
    }

    var body: some View {
        SettingsSubPage(title: "Read from Google") {
            VStack(alignment: .leading, spacing: 0) {
                note("Everything Written has read from your Google account, as it was read. Read-only: nothing here is ever written back to Google.")

                heading("GOOGLE CALENDAR · CALENDARS")
                if calendars.isEmpty {
                    empty("Not connected.")
                } else {
                    ForEach(calendars) { calendar in
                        let owned = calendar.extraValue("access_role") == "owner"
                        line(calendar.name,
                             owned ? "Yours — events read" : "Not yours — name only, never opened",
                             icon: owned ? "calendar" : "calendar.badge.minus")
                    }
                }

                heading("GOOGLE CALENDAR · EVENTS")
                if events.isEmpty {
                    empty(calendars.isEmpty ? "Not connected." : "No events in calendars you own.")
                } else {
                    ForEach(events.prefix(50)) { event in
                        let booked = event.extraValue("booked") == "1"
                        line(event.name,
                             [Self.day(event.extraValue("start")),
                              booked ? "Booked via \(event.creator)" : nil,
                              event.detail.isEmpty ? nil : event.detail]
                                .compactMap { $0 }.joined(separator: " · "),
                             icon: booked ? "ticket" : "circle")
                    }
                    if events.count > 50 { empty("and \(events.count - 50) more") }
                }

                ForEach(youTube, id: \.label) { group in
                    heading("YOUTUBE · \(group.label.uppercased())")
                    if group.rows.isEmpty {
                        empty("None read.")
                    } else {
                        ForEach(group.rows.prefix(20)) { row in
                            line(row.name, row.creator.isEmpty ? nil : row.creator, icon: "play.rectangle")
                        }
                        if group.rows.count > 20 { empty("and \(group.rows.count - 20) more") }
                    }
                }
            }
        }
    }

    private static func day(_ iso: String?) -> String? {
        guard let iso, let date = ISO8601DateFormatter().date(from: iso) else { return nil }
        return date.formatted(date: .abbreviated, time: .omitted)
    }

    private func heading(_ text: String) -> some View {
        Text(text)
            .font(.system(size: 12, weight: .semibold))
            .tracking(0.8)
            .foregroundStyle(GardenPalette.muted)
            .padding(.top, 24)
            .padding(.bottom, 6)
    }

    private func note(_ text: String) -> some View {
        Text(text)
            .font(.system(size: 13))
            .foregroundStyle(GardenPalette.muted)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.top, 8)
    }

    private func empty(_ text: String) -> some View {
        Text(text)
            .font(.system(size: 14))
            .foregroundStyle(GardenPalette.muted)
            .padding(.vertical, 8)
    }

    private func line(_ title: String, _ subtitle: String?, icon: String) -> some View {
        HStack(alignment: .top, spacing: 12) {
            Image(systemName: icon)
                .font(.system(size: 15))
                .foregroundStyle(GardenPalette.muted)
                .frame(width: 22)
                .padding(.top, 2)
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                    .font(.system(size: 16))
                    .foregroundStyle(GardenPalette.ink)
                if let subtitle, !subtitle.isEmpty {
                    Text(subtitle)
                        .font(.system(size: 13))
                        .foregroundStyle(GardenPalette.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
            Spacer(minLength: 0)
        }
        .padding(.vertical, 8)
    }
}
