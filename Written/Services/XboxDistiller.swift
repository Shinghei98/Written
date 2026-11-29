import Foundation

/// **Xbox — the Games branch, by OAuth** (owner, 2026-11-28: "check oauth
/// first"). Microsoft's own sign-in sheet with the `XboxLive.signin` scope on
/// the same app registration Outlook uses — **no password in Written**. The
/// Microsoft token is traded for an Xbox user token, then an XSTS token, and
/// those read the title history: every game the account has played on Xbox,
/// PC or cloud, with when it was last played, achievements and gamerscore,
/// and the title's genres and publisher.
///
/// The token chain is the one Xbox's own apps and every Xbox companion use;
/// `titlehub` is not a documented public API, so **expect to adjust when it
/// changes** — each failure names the step that stopped.
struct XboxDistiller {
    enum XboxError: LocalizedError {
        case noXboxAccount
        case childAccount
        case noGames
        case failed(String)

        var errorDescription: String? {
            switch self {
            case .noXboxAccount: return "That Microsoft account has no Xbox profile yet. Sign in at xbox.com once, then try again."
            case .childAccount: return "That Xbox account is a child account, which needs a parent's permission to share."
            case .noGames: return "That Xbox account hasn't played any games yet."
            case .failed(let message): return message
            }
        }
    }

    let oauth: OAuthPKCEService

    @MainActor
    func distill() async throws -> [DistilledRecord] {
        let access = try await oauth.validAccessToken()
        let user = try await userToken(access)
        let xsts = try await xstsToken(user)
        let titles = try await titleHistory(xsts)
        return try Self.records(titles: titles, gamertag: xsts.gamertag, collectedAt: Date())
    }

    private struct XSTS { let token: String, uhs: String, xuid: String, gamertag: String }

    private func post(_ url: String, _ body: [String: Any], step: String) async throws -> [String: Any] {
        var request = URLRequest(url: URL(string: url)!)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue("1", forHTTPHeaderField: "x-xbl-contract-version")
        request.httpBody = try JSONSerialization.data(withJSONObject: body)
        let (data, response) = try await URLSession.shared.data(for: request)
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        let json = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] ?? [:]
        guard status == 200 else {
            // XSTS names why an account cannot be used.
            switch json["XErr"] as? Int {
            case 2_148_916_233: throw XboxError.noXboxAccount
            case 2_148_916_238: throw XboxError.childAccount
            default: throw XboxError.failed("Xbox refused the sign-in (\(step), \(status)).")
            }
        }
        return json
    }

    private func userToken(_ access: String) async throws -> String {
        let json = try await post("https://user.auth.xboxlive.com/user/authenticate", [
            "Properties": ["AuthMethod": "RPS", "SiteName": "user.auth.xboxlive.com", "RpsTicket": "d=\(access)"],
            "RelyingParty": "http://auth.xboxlive.com", "TokenType": "JWT",
        ], step: "user token")
        guard let token = json["Token"] as? String else { throw XboxError.failed("Xbox didn't answer (user token).") }
        return token
    }

    private func xstsToken(_ user: String) async throws -> XSTS {
        let json = try await post("https://xsts.auth.xboxlive.com/xsts/authorize", [
            "Properties": ["SandboxId": "RETAIL", "UserTokens": [user]],
            "RelyingParty": "http://xboxlive.com", "TokenType": "JWT",
        ], step: "XSTS")
        let claims = ((json["DisplayClaims"] as? [String: Any])?["xui"] as? [[String: Any]])?.first ?? [:]
        guard let token = json["Token"] as? String, let uhs = claims["uhs"] as? String,
              let xuid = claims["xid"] as? String else {
            throw XboxError.failed("Xbox didn't answer (XSTS).")
        }
        return XSTS(token: token, uhs: uhs, xuid: xuid, gamertag: claims["gtg"] as? String ?? "")
    }

    private func titleHistory(_ xsts: XSTS) async throws -> [[String: Any]] {
        let url = "https://titlehub.xboxlive.com/users/xuid(\(xsts.xuid))/titles/titlehistory/decoration/achievement,image,detail,stats"
        var request = URLRequest(url: URL(string: url)!)
        request.setValue("XBL3.0 x=\(xsts.uhs);\(xsts.token)", forHTTPHeaderField: "Authorization")
        request.setValue("2", forHTTPHeaderField: "x-xbl-contract-version")
        request.setValue("en-US", forHTTPHeaderField: "Accept-Language")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        let (data, response) = try await URLSession.shared.data(for: request)
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard status == 200,
              let json = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else {
            throw XboxError.failed("Couldn't read your Xbox games (title history, \(status)).")
        }
        return json["titles"] as? [[String: Any]] ?? []
    }

    static func records(titles: [[String: Any]], gamertag: String, collectedAt: Date) throws -> [DistilledRecord] {
        let games = titles.filter { ($0["type"] as? String ?? "Game") == "Game" }
        guard !games.isEmpty else { throw XboxError.noGames }
        let iso = ISO8601DateFormatter()
        iso.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        let month = DateFormatter()
        month.locale = Locale(identifier: "en_US_POSIX")
        month.dateFormat = "MMM yyyy"

        var records: [DistilledRecord] = [DistilledRecord(
            source: "xbox", dataType: "profile", itemID: gamertag.isEmpty ? "me" : gamertag,
            name: gamertag.isEmpty ? "Xbox profile" : gamertag, creator: "",
            detail: "\(games.count) game\(games.count == 1 ? "" : "s") played",
            extra: "games=\(games.count)", collectedAt: collectedAt)]

        for title in games {
            var fields: [String: Any] = [:]
            for key in ["titleId", "pfn", "bingId", "serviceConfigId", "windowsPhoneProductId", "modernTitleId", "mediaItemType"] {
                if let v = title[key] { fields[key] = v }
            }
            if let devices = title["devices"] { fields["devices"] = devices }
            let achievement = title["achievement"] as? [String: Any] ?? [:]
            for (k, v) in achievement { fields["achievement_\(k)"] = v }
            let history = title["titleHistory"] as? [String: Any] ?? [:]
            let lastPlayedRaw = history["lastTimePlayed"] as? String
            if let lastPlayedRaw { fields["last_played"] = lastPlayedRaw }
            let detail = title["detail"] as? [String: Any] ?? [:]
            for key in ["genres", "publisherName", "developerName", "releaseDate", "capabilities", "minAge"] {
                if let v = detail[key] { fields[key] = v }
            }
            let lastPlayed = lastPlayedRaw.flatMap { iso.date(from: $0) ?? ISO8601DateFormatter().date(from: $0) }
            records.append(DistilledRecord(
                source: "xbox", dataType: "played_game",
                itemID: "\(title["titleId"] ?? title["name"] ?? "")",
                name: title["name"] as? String ?? "Game",
                creator: detail["publisherName"] as? String ?? "",
                detail: lastPlayed.map { "Last played \(month.string(from: $0))" } ?? "Played",
                extra: ExtraFields.make(fields), collectedAt: collectedAt))
        }
        return records
    }
}
