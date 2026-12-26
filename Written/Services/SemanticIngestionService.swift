import CryptoKit
import Foundation

/// The retired semantic vault transport is disabled independently of Supabase.
/// Submission and replay return before queue access or token lookup. Only
/// explicit disconnect or sign-out can discard previously staged batches.
actor SemanticIngestionService {

    static let shared = SemanticIngestionService()

    private static var destination: URL? {
        AppConfig.semanticIngestionEnabled ? AppConfig.semanticIngestionURL : nil
    }

    /// Serialize the purge with staging so the last cancelled write cannot
    /// race the directory removal and leave a batch for the next connection.
    func discardPendingImports(owner: String) throws {
        guard AccountScope.current == owner else { throw CancellationError() }
        try PendingEnvelopeStore.purge()
    }

    /// What the endpoint says it did — `0053`'s receipt, verbatim.
    ///
    /// `stored` and `duplicates` are the coverage comparison Phase 1 asks for:
    /// a run whose rows are all duplicates has changed nothing, and a run where
    /// `stored` does not match what the legacy path sent is the disagreement
    /// the shadow phase exists to find.
    struct Receipt: Decodable, Equatable, Sendable {
        let ingestionRunID: String
        let received: Int
        let stored: Int
        let duplicates: Int
        let keyRecorded: Bool

        private enum CodingKeys: String, CodingKey {
            case ingestionRunID = "ingestion_run_id"
            case received, stored, duplicates
            case keyRecorded = "key_recorded"
        }
    }

    /// What one flush did. Returned rather than stashed on the actor, because
    /// **a shared `lastError` is not a record of what failed** — whoever writes
    /// it last wins, and a later success erases an earlier failure. Same lesson
    /// `SyncService` records at the top of its own file.
    struct Summary: Equatable, Sendable {
        var batchesSent = 0
        var batchesKept = 0
        var batchesDropped = 0
        var received = 0
        var stored = 0
        var duplicates = 0
        /// The *first* failure, not the last: the one that started the trouble
        /// is the one worth reading.
        var firstFailure: String?

        var isEmpty: Bool { batchesSent == 0 && batchesKept == 0 && batchesDropped == 0 }
    }

    // MARK: - Building and queueing

    /// Stage a run's envelopes and try to send them.
    ///
    /// **Written to disk before anything is sent**, so a force-quit mid-upload
    /// leaves the work to retry rather than losing it — `PendingPhotoStore`'s
    /// lesson, which cost a queue that died with the app.
    /// A scope that was asked for and came back with nothing, because the
    /// endpoint behind it failed. It has no records, so without this it would
    /// leave no trace and the run would merely look smaller.
    /// What the device believed it was sending, recorded beside what actually
    /// landed. **Phase 1's "compare record/source/action coverage", and it has
    /// to come from here** — only the client knows how many rows the same
    /// distillation gave the legacy path, how many envelopes it could build, or
    /// what it could not describe. The server knows only what arrived.
    struct Coverage: Encodable, Equatable, Sendable {
        let legacyRecords: Int
        let envelopes: Int
        let withheldLocalOnly: Int
        let refused: [String: Int]

        private enum CodingKeys: String, CodingKey {
            case legacyRecords = "legacy_records"
            case envelopes
            case withheldLocalOnly = "withheld_local_only"
            case refused
        }
    }

    struct TruncatedScope: Encodable, Equatable, Sendable {
        let dataType: String
        let actionType: String

        private enum CodingKeys: String, CodingKey {
            case dataType = "data_type"
            case actionType = "action_type"
        }
    }

    @discardableResult
    func submit(
        _ envelopes: [SourceEnvelope],
        connector: SemanticSource,
        ingestionID: UUID,
        truncated: [TruncatedScope] = [],
        coverage: Coverage? = nil
    ) async -> Summary {
        guard Self.destination != nil, !envelopes.isEmpty, !Task.isCancelled,
              !SyncService.hasPendingDisconnect(owner: AccountScope.current) else { return Summary() }

        let encoder = JSONEncoder()
        encoder.dateEncodingStrategy = .iso8601

        // Batched to the endpoint's own ceiling. It refuses a larger batch
        // rather than truncating it, which is the right way round — a request
        // that silently dropped its tail would show up as missing rows with
        // nothing anywhere saying so.
        // **The last batch carries `final`, and only the client can say which
        // one that is.** The server finalizes on it: scopes get counted, heads
        // advance, `current_source_items` updates and a worker job is enqueued.
        // A run that never sends it is inert rather than broken — its rows sit
        // in the vault and nothing downstream can see them, which is what every
        // run did before `0055`.
        let batches = envelopes.chunked(into: AppConfig.semanticIngestionBatchSize)
        for (index, slice) in batches.enumerated() {
            guard !Task.isCancelled else { return Summary() }
            guard let body = encode(
                slice, connector: connector, ingestionID: ingestionID,
                isFinal: index == batches.count - 1,
                // Sent with every batch, like the rest of the manifest: the
                // server merges scopes with `do nothing`, so repeating is free
                // and a batch that lands alone still declares them.
                truncated: truncated, coverage: coverage, using: encoder
            ) else { continue }
            PendingEnvelopeStore.stage(body, ingestionID: ingestionID, sequence: index)
        }

        return await flush()
    }

    private func encode(
        _ envelopes: [SourceEnvelope],
        connector: SemanticSource,
        ingestionID: UUID,
        isFinal: Bool,
        truncated: [TruncatedScope] = [],
        coverage: Coverage? = nil,
        using encoder: JSONEncoder
    ) -> Data? {
        guard let records = try? encoder.encode(envelopes) else { return nil }
        // `ingestion_runs.input_hash` is `not null` and is meant to identify
        // what went in. A hash over the encoded records is exactly that, and it
        // is computed here rather than server-side so it describes what this
        // device believed it was sending.
        let inputHash = SHA256.hash(data: records)
            .map { String(format: "%02x", $0) }.joined()

        let payload = Batch(
            ingestionID: ingestionID.uuidString.lowercased(),
            connectorSourceCode: connector.rawValue,
            connectorVersion: Self.connectorVersion,
            inputHash: inputHash,
            records: envelopes,
            isFinal: isFinal,
            truncated: truncated,
            coverage: coverage
        )
        return try? encoder.encode(payload)
    }

    private struct Batch: Encodable {
        let ingestionID: String
        let connectorSourceCode: String
        let connectorVersion: String
        let inputHash: String
        let records: [SourceEnvelope]
        let isFinal: Bool
        let truncated: [TruncatedScope]
        let coverage: Coverage?

        private enum CodingKeys: String, CodingKey {
            case ingestionID = "ingestion_id"
            case connectorSourceCode = "connector_source_code"
            case connectorVersion = "connector_version"
            case inputHash = "input_hash"
            case records
            case isFinal = "final"
            case truncated
            case coverage
        }
    }

    /// The app build that produced the rows, which `ingestion_runs` records so a
    /// bad connector version can be found later without guessing at dates.
    private static let connectorVersion: String = {
        let bundle = Bundle.main
        let short = bundle.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "0"
        let build = bundle.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? "0"
        return "ios-\(short)+\(build)"
    }()

    // MARK: - Sending

    /// Send everything queued, oldest first.
    ///
    /// Safe to call at any time and safe to call twice: the endpoint is
    /// idempotent per record — `0053` collides on
    /// `(user_id, source_code, record_fingerprint)` — so a batch sent twice
    /// stores nothing the second time and says so in its receipt.
    @discardableResult
    func flush() async -> Summary {
        guard Self.destination != nil, !Task.isCancelled else { return Summary() }
        let owner = AccountScope.current
        guard !SyncService.hasPendingDisconnect(owner: owner) else { return Summary() }

        var summary = Summary()
        let pending = PendingEnvelopeStore.load()
        guard !pending.isEmpty else { return summary }

        // **Not guarded on the stored token.** `accessToken` is a cache, and a
        // cold launch has none until `restoreSession()` has been round the
        // network — so somebody can be legitimately signed in with it empty.
        guard let token = await SupabaseAuth.shared.validAccessToken() else {
            summary.batchesKept = pending.count
            summary.firstFailure = await SupabaseAuth.shared.lastTokenFailure?.message
                ?? "not signed in"
            return summary
        }

        for batch in pending {
            guard !Task.isCancelled, AccountScope.current == owner else { return summary }
            let response = await send(batch.body, token: token)
            guard !Task.isCancelled, AccountScope.current == owner else { return summary }
            switch response {
            case .success(let receipt):
                PendingEnvelopeStore.clear(batch.id)
                summary.batchesSent += 1
                summary.received += receipt.received
                summary.stored += receipt.stored
                summary.duplicates += receipt.duplicates

            case .permanent(let reason):
                // **Dropped rather than retried, and the distinction is the
                // whole reason this queue drains.** A batch the endpoint will
                // never accept — a malformed envelope, an expired grant, a
                // source it does not know — fails identically on every launch,
                // so keeping it means uploading the same rejection forever and
                // a queue that grows without bound.
                PendingEnvelopeStore.clear(batch.id)
                summary.batchesDropped += 1
                if summary.firstFailure == nil { summary.firstFailure = reason }

            case .transient(let reason):
                // Offline, rate-limited, or the endpoint is having a bad day.
                // Kept, and the rest of the queue is left alone: sending them
                // now would spend the same failure several more times.
                summary.batchesKept = pending.count - summary.batchesSent - summary.batchesDropped
                if summary.firstFailure == nil { summary.firstFailure = reason }
                return summary
            }
        }
        return summary
    }

    private enum SendResult {
        case success(Receipt)
        /// No retry will help.
        case permanent(String)
        /// A retry might.
        case transient(String)
    }

    private func send(_ body: Data, token: String) async -> SendResult {
        guard let url = Self.destination else {
            // A disabled destination must never acknowledge or discard a pending batch.
            return .transient("Legacy ingestion is disabled.")
        }
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        request.httpBody = body
        request.timeoutInterval = 30

        do {
            let (data, response) = try await URLSession.shared.data(for: request)
            guard let http = response as? HTTPURLResponse else {
                return .transient("no response")
            }
            switch http.statusCode {
            case 200:
                guard let receipt = try? JSONDecoder().decode(Receipt.self, from: data) else {
                    // The rows are stored — the endpoint answered 200 — so this
                    // batch must not be sent again on the strength of a receipt
                    // we could not read. Dropped, and the reason recorded.
                    return .permanent("stored, but the receipt could not be read")
                }
                return .success(receipt)

            // **401 is transient, and that is not the obvious reading.** The
            // token expired or had not been refreshed yet; the batch is fine
            // and the next flush will have a fresh one. Treating it as
            // permanent would throw away a distillation because somebody
            // reopened the app after an hour.
            case 401, 408, 429, 500...599:
                return .transient("ingestion endpoint returned \(http.statusCode)")

            default:
                // **The endpoint says why; say it.** The first real device
                // request came back "refused the batch (400)" and the reason —
                // a missing `data_type` — was sitting unread in the response
                // body. A status code alone turns a one-line contract mismatch
                // into a hunt, which is this codebase's recurring defect
                // wearing yet another hat.
                let detail = String(data: data, encoding: .utf8)
                    .flatMap { $0.isEmpty ? nil : $0 } ?? "no detail"
                return .permanent(
                    "ingestion endpoint refused the batch (\(http.statusCode)): \(detail)"
                )
            }
        } catch {
            return .transient(error.localizedDescription)
        }
    }
}

#if DEBUG
extension SemanticIngestionService {

    /// Old launch arguments must never fetch credentials or send a test record.
    func probe() async -> String {
        "Legacy ingestion is disabled."
    }
}
#endif

private extension Array {
    /// Fixed-size slices, last one short. Nothing in the standard library does
    /// this and three callers would each write it slightly differently.
    func chunked(into size: Int) -> [[Element]] {
        guard size > 0 else { return [self] }
        return stride(from: 0, to: count, by: size).map {
            Array(self[$0..<Swift.min($0 + size, count)])
        }
    }
}
