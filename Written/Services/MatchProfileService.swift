import Foundation

/// Each RPC checks the current match. Only the card is required to render the grid.
/// A slower school/bio read or a cold interest cache can finish independently.
actor MatchProfileService {

    static let shared = MatchProfileService()

    /// What the viewer brings to the comparison: their own subjects and their
    /// own domains, both already lowercased for matching.
    ///
    /// Passed in rather than read here, because it lives on `DistillViewModel`
    /// and this actor deliberately reads no app state — the same rule
    /// `DiscoveryCardService.Card` follows, so there is one place to look when
    /// asking what leaves the device.
    struct Viewer {
        let subjects: Set<String>
        let domains: Set<String>
    }

    struct Profile: Equatable {
        let personID: String
        let name: String
        let age: Int?
        var school: String?
        let district: String?
        var bio: String?
        let photoPaths: [String]
        let domains: [Ontology.Weight]
        let subjects: [String]
        var highlights: [MatchHighlights.Share] = []
        var captions: [String?] = []
        // nil means the cache needs filling. An empty array is a cache hit.
        let terms: [DiscoveryService.BioTerm]?
    }

    struct Details {
        let school: String?
        let bio: String?
    }

    func details(for personID: String) async -> Details? {
        guard let row = try? await PostgREST.insert(
            "rest/v1/rpc/match_profile", body: ["target": personID],
            prefer: "return=representation"
        ).first else { return nil }
        return Details(school: (row["school"] as? String)?.nonEmptyValue,
                       bio: (row["bio"] as? String)?.nonEmptyValue)
    }

    /// No published card or no current permission both yield an empty result.
    func profile(for personID: String) async throws -> Profile? {
        guard let me = await SupabaseAuth.shared.currentUserID(), me != personID else {
            throw PostgREST.Failure.notSignedIn
        }
        guard let card = try await PostgREST.insert(
            "rest/v1/rpc/match_card", body: ["target": personID],
            prefer: "return=representation"
        ).first, let name = (card["display_name"] as? String)?.nonEmptyValue else { return nil }

        let theirSubjects = (card["interests"] as? [[String: Any]] ?? [])
            .compactMap { $0["subject"] as? String }
        let theirDomains: [Ontology.Weight] = (card["domains"] as? [[String: Any]] ?? [])
            .compactMap { row in
                guard let raw = row["domain"] as? String,
                      let domain = Ontology.Domain(rawValue: raw)
                else { return nil }
                return Ontology.Weight(
                    domain: domain,
                    share: (row["share"] as? NSNumber)?.doubleValue ?? 0
                )
            }

        return Profile(
            personID: personID, name: name, age: (card["age"] as? NSNumber)?.intValue,
            district: (card["district"] as? String)?.nonEmptyValue,
            photoPaths: card["photo_paths"] as? [String] ?? [],
            domains: theirDomains, subjects: theirSubjects, terms: Self.decodeTerms(card)
        )
    }

    private static func decodeTerms(_ row: [String: Any]) -> [DiscoveryService.BioTerm]? {
        guard let raw = row["terms"] as? [[String: Any]] else { return nil }
        return raw.compactMap { term in
            guard let label = (term["label"] as? String)?.nonEmptyValue else { return nil }
            return DiscoveryService.BioTerm(
                label: label, kind: term["kind"] as? String,
                score: (term["score"] as? NSNumber)?.doubleValue ?? 1,
                category: DiscoveryService.BioCategory(wire: term["category"] as? String),
                hub: term["hub"] as? String, block: term["block"] as? String
            )
        }
    }

    /// Only a cache miss needs another request. A refusal means the match or
    /// publication disappeared while this screen was open.
    func captionTerms(for card: Profile) async throws -> [DiscoveryService.BioTerm]? {
        if let hit = card.terms { return hit }
        try Task.checkCancellation()
        guard let row = try await PostgREST.insert(
            "rest/v1/rpc/match_caption_terms", body: ["target": card.personID],
            prefer: "return=representation"
        ).first else { return nil }
        return Self.decodeTerms(row) ?? []
    }

    func highlights(for terms: [DiscoveryService.BioTerm]) -> [MatchHighlights.Share] {
        MatchHighlights.profile(terms)
    }

    func composedCaptions(terms: [DiscoveryService.BioTerm], count: Int) async -> [String?]? {
        guard count > 0, !terms.isEmpty, !Task.isCancelled else { return nil }
        let lines = BioComposer.compose(viewer: await BioComposer.viewerSnapshot(), terms: terms)
        guard !lines.isEmpty else { return nil }
        return (0..<count).map { $0 < lines.count ? lines[$0].text : nil }
    }

    /// One caption per photograph, degrading as the overlap runs out.
    ///
    /// **Subjects first, then domains, then nothing.** Two real libraries share
    /// one or two specific things and almost never six, so captioning every
    /// photo with a subject would mean inventing five of them. The fallback is
    /// the *domain*, which is still true and still about both people — it just
    /// says less. When even that runs out the photograph carries no caption,
    /// because a commonality that does not exist is the one thing this whole
    /// feature must not manufacture.
    ///
    /// Each is used once. Repeating "You both listen to Ado" under three
    /// photographs makes a thin overlap look thinner than it is.
    static func captions(
        theirSubjects: [String],
        theirDomains: [Ontology.Weight],
        viewer: Viewer,
        count: Int
    ) -> [String?] {
        guard count > 0 else { return [] }

        var lines: [String] = []
        var used: Set<String> = []

        for subject in theirSubjects where lines.count < count {
            let key = subject.lowercased()
            guard viewer.subjects.contains(key), !used.contains(key) else { continue }
            used.insert(key)
            lines.append("You both like \(subject).")
        }

        for weight in theirDomains where lines.count < count {
            let key = weight.domain.rawValue.lowercased()
            guard viewer.domains.contains(key), !used.contains(key) else { continue }
            used.insert(key)
            lines.append(weight.domain.sharedLine)
        }

        // Padded with nils rather than truncated: the array is positional, so
        // photograph four keeps its own slot whether or not it has a line.
        return (0..<count).map { $0 < lines.count ? lines[$0] : nil }
    }

    #if DEBUG
    /// `-probe-match <user-uuid>` → call `match_profile` on somebody and report
    /// it beside the authorisation you actually hold over them.
    ///
    /// ```
    /// xcrun simctl launch <device> com.written.datingapp -probe-match <uuid>
    /// ```
    ///
    /// **The RPC's answer alone proves nothing, and that is deliberate in the
    /// function rather than a shortcoming here.** `match_profile` returns zero
    /// rows for a refusal *and* for a match who filled in neither field,
    /// because distinguishing them would tell a caller whether an account
    /// exists. So a probe that only reported "0 rows" could never separate
    /// `0122` working from the target having an empty profile — which is
    /// exactly the ambiguity that made the first attempt to test `0122` on a
    /// device prove nothing.
    ///
    /// The second half is what makes it readable: the like and conversation
    /// rows between the two people, which the caller may read under their own
    /// RLS without any special privilege. Put together:
    ///
    ///     rows 0, like from them `declined`   -> refused. 0122 working.
    ///     rows 0, like from them `pending`    -> a bug, or an empty profile.
    ///     rows 1                              -> authorised, and they filled
    ///                                            something in.
    ///
    /// **For an unambiguous read, probe somebody who has a school or a bio.**
    /// Against an empty profile the first two lines cannot be told apart, and
    /// no amount of reporting here fixes that — the information is not the
    /// caller's to have.
    func probe(target: String) async -> String {
        guard let me = await SupabaseAuth.shared.currentUserID() else {
            return "no access token: you're signed out. A simulator holds no "
                 + "session, so run this on a device."
        }
        if me == target {
            return "target is you: match_profile returns early on me = target."
        }

        var lines: [String] = ["me:     \(me)", "target: \(target)"]

        do {
            let rows = try await PostgREST.insert(
                "rest/v1/rpc/match_profile",
                body: ["target": target],
                prefer: "return=representation"
            )
            if let row = rows.first {
                let school = (row["school"] as? String)?.nonEmptyValue ?? "—"
                let bio = (row["bio"] as? String)?.nonEmptyValue ?? "—"
                lines.append("match_profile: 1 row (school: \(school), bio: \(bio))")
            } else {
                lines.append("match_profile: 0 rows")
            }
        } catch {
            lines.append("match_profile: failed — \(error.localizedDescription)")
        }

        // The authorisation half. Both directions, because which one authorises
        // is the whole question: only a like *from* the target counts.
        let likes = (try? await PostgREST.rows("rest/v1/likes", query: [
            "or": "(and(liker_id.eq.\(me),liked_id.eq.\(target)),"
                + "and(liker_id.eq.\(target),liked_id.eq.\(me)))",
            "select": "liker_id,status",
        ])) ?? []

        if likes.isEmpty {
            lines.append("likes: none either way")
        } else {
            for like in likes {
                let from = (like["liker_id"] as? String) == me ? "you -> them" : "them -> you"
                let status = (like["status"] as? String) ?? "?"
                lines.append("like \(from): \(status)"
                    + ((like["liker_id"] as? String) == target && status == "declined"
                       ? "   <- 0122: this must NOT authorise" : ""))
            }
        }

        let conversations = (try? await PostgREST.rows("rest/v1/conversations", query: [
            "or": "(and(user_a.eq.\(me),user_b.eq.\(target)),"
                + "and(user_a.eq.\(target),user_b.eq.\(me)))",
            "select": "id",
        ])) ?? []
        lines.append("conversation: \(conversations.isEmpty ? "none" : "exists — authorises regardless of the like")")

        return lines.joined(separator: "\n")
    }
    #endif
}

private extension String {
    var nonEmptyValue: String? {
        let trimmed = trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : trimmed
    }
}

#if DEBUG
extension MatchProfileService.Profile {
    /// A filled-in profile for `-chat profile`.
    ///
    /// Six photographs, three domains and a caption list that **runs out on
    /// purpose** — two shared subjects, then two shared domains, then two
    /// photographs with nothing true to say. That degradation is the part most
    /// likely to be wrong and the part a real pair will hit immediately, so the
    /// sample exercises it rather than showing six neat captions.
    static let sample = MatchProfileService.Profile(
        personID: "sample-Ines",
        name: "Inés",
        age: 27,
        school: "HKU | HKUST",
        district: "Sai Ying Pun, Hong Kong",
        bio: "Mostly out by the water",
        photoPaths: (0..<6).map { "sample/\($0).jpg" },
        domains: [
            .init(domain: .music, share: 0.46),
            .init(domain: .playedSport, share: 0.31),
            .init(domain: .travel, share: 0.14),
        ],
        subjects: [],
        highlights: [
            .init(label: "Jazz", kind: .musicGenre, share: 0.22),
            .init(label: "Urban gardening", kind: .concept, share: 0.14),
            .init(label: "Science fiction", kind: .workGenre, share: 0.11)
        ],
        captions: [
            "You both like Ado.",
            "You both like Fujii Kaze.",
            Ontology.Domain.playedSport.sharedLine,
            Ontology.Domain.travel.sharedLine,
            nil,
            nil,
        ],
        // The sample carries no terms: the captions above are what the page
        // draws, and an empty list is the shape a pair with no shared
        // vocabulary presents.
        terms: []
    )
}
#endif
