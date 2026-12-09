import SwiftUI
import UniformTypeIdentifiers

enum ActivityExportSource: String, Identifiable, Sendable {
    case netflix, playstation, xbox

    var id: Self { self }
    var name: String { Modality.displayName(forSource: rawValue) }

    var archiveSource: ReplayArchiveSource {
        switch self {
        case .netflix: return .netflixExport
        case .playstation: return .playStationExport
        case .xbox: return .xboxExport
        }
    }

    var instructions: String {
        switch self {
        case .netflix:
            return "Open Viewing activity for your Netflix profile and tap Download all. Choose that CSV here. Repeat for any other profile you want to import."
        case .playstation:
            return "Request your data from PlayStation. Open the workbook and save the gameplay activity worksheet as a CSV. Choose only that CSV here."
        case .xbox:
            return "If you received gameplay data from Xbox, save just that activity as a CSV and choose it here. Microsoft account activity can include only part of your Xbox history."
        }
    }

    var exportLink: (title: String, url: URL) {
        switch self {
        case .netflix:
            return ("Open Netflix Viewing activity", URL(string: "https://www.netflix.com/settings/viewing-history")!)
        case .playstation:
            return ("PlayStation export instructions", URL(string: "https://www.playstation.com/en-us/support/account/data-request/")!)
        case .xbox:
            return ("Microsoft Privacy Dashboard help", URL(string: "https://support.microsoft.com/en-us/accounts-billing/security/view-your-data-on-the-privacy-dashboard")!)
        }
    }
}

struct ActivityExportSheet: View {
    let source: ActivityExportSource
    let owner: String

    @Environment(\.dismiss) private var dismiss
    @State private var isChoosing = false
    @State private var selectedFile: URL?
    @State private var message: String?

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Text(source.instructions)
                    Link(source.exportLink.title, destination: source.exportLink.url)
                }
                Section {
                    Text("Written saves the full CSV in your private cloud archive so it can analyze the data later.")
                    if selectedFile != nil {
                        ProgressView("Saving CSV…")
                    } else {
                        Button("Choose and upload CSV") {
                            isChoosing = true
                        }
                    }
                    if let message { Text(message) }
                }
            }
            .navigationTitle("Import \(source.name)")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                        .disabled(selectedFile != nil)
                }
            }
        }
        .interactiveDismissDisabled(selectedFile != nil)
        .fileImporter(isPresented: $isChoosing, allowedContentTypes: [.commaSeparatedText]) { result in
            switch result {
            case .success(let url):
                message = nil
                selectedFile = url
            case .failure:
                message = "Written couldn’t open the selected file. Try choosing it again."
            }
        }
        .task(id: selectedFile) {
            guard let selectedFile else { return }
            await save(selectedFile)
        }
    }

    private func save(_ url: URL) async {
        defer { selectedFile = nil }
        do {
            let receipt = try await RawArchive.shared.stageActivityCSV(url, source: source.archiveSource, owner: owner)
            await RawArchive.shared.flushReplayArchives()
            try Task.checkCancellation()
            let queued = try await RawArchive.shared.activityExportIsQueued(receipt)
            message = queued
                ? "CSV queued on this device. Written will retry the upload when it’s open and online."
                : "CSV saved to your private cloud archive."
        } catch is CancellationError {
            return
        } catch {
            message = (error as? RawArchive.ActivityExportError)?.errorDescription
                ?? "Written couldn’t read the CSV. Check that it’s available in Files and try again."
        }
    }
}
