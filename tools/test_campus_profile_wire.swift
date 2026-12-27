import Foundation

/// Capture the actual iOS arguments at the mocked PostgREST boundary. The
/// SQL test supplies generated JPEG bytes. No device assets are accessed.
extension CampusProfileChecks {
    static func emitSyntheticImport(_ request: PersonalityImportWindow.Request) async throws {
        let doc = try ChatGPTImport.parse("""
        ## 1. What I’ve come to understand about you
        You play chess in a local club on Friday nights.
        ## 2. 30 things a friend would tell you about me
        1. He takes a folding chess set to the park every weekend.
        ## 3. My everyday writing voice
        Voice basis — insufficient
        """)
        let record = ChatGPTDistiller.record(doc, id: request.importID, provider: .chatGPT)
        #if WRITTEN_CAMPUS_STUDENT
        let build = "92"
        #else
        let build = "91"
        #endif
        let marker = try UploadProbe.marker(owner: request.owner, build: build)
        var arguments = [String: Any]()
        var pages = [[String: Any]]()
        for (name, count) in [("solo", 0), ("empty", 0), ("one", 1), ("paged", 501)] {
            let scope = CampusProfile.Scope(request: request, connections: name == "solo" ? [] : ["photos"])
            let manifest = try await PhotoManifest.snapshot(assetCount: count, rows: { indices in
                indices.map { index -> PhotoManifest.Row in
                    let item = PhotoObject(identifier: "synthetic-\(index)", modified: nil, receipts: [:])
                    return ["file": item.file, "kind": "captured", "favourite": true,
                            "pixels": "100x100", "created": "2025-01-01T00:00:00Z"]
                }
            }, stage: { id, page, rows in
                pages.append(["id": id.uuidString.lowercased(), "page": page, "rows": rows])
            })
            _ = try await CampusProfile.call(.request, scope: scope, manifest: manifest)
            precondition(PostgREST.calls.last == "request_campus_profile")
            arguments[name] = PostgREST.arguments
        }
        let wire = try JSONSerialization.data(withJSONObject: [
            "owner": request.owner, "batch": request.importID.uuidString.lowercased(),
            "marker": String(decoding: marker, as: UTF8.self), "row": UploadProbe.row(for: record),
            "requests": arguments, "pages": pages
        ], options: [.sortedKeys])
        print(String(decoding: wire, as: UTF8.self))
    }
}
