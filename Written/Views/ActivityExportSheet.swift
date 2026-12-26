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

    var fileImportInstructions: String? {
        switch self {
        case .netflix:
            return nil
        case .playstation:
            return "Request your data from PlayStation. Open the workbook and save the gameplay activity worksheet as a CSV. Choose only that CSV here."
        case .xbox:
            return "If you received gameplay data from Xbox, save just that activity as a CSV and choose it here. Microsoft account activity can include only part of your Xbox history."
        }
    }

    var exportLink: (title: String, url: URL) {
        switch self {
        case .netflix:
            return ("Netflix export instructions", URL(string: "https://help.netflix.com/en/node/101917")!)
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
    @State private var browserDownload: URL?
    @State private var browserWork: ContinuedWork?
    @State private var downloadingNetflix = false
    @State private var netflixReceipt: RawArchive.ActivityReceipt?
    @State private var status: ImportStatus?

    private enum ImportStatus {
        case saved, queued, failed(String)

        var message: String {
            switch self {
            case .saved: return "CSV saved to your private cloud archive."
            case .queued: return "CSV queued on this device. Written will retry the upload when it’s open and online."
            case .failed(let message): return message
            }
        }
    }

    var body: some View {
        NavigationStack {
            Group {
                if source == .netflix, selectedFile == nil, status == nil {
                    netflixSignIn
                } else {
                    importStatus
                }
            }
            .navigationTitle("Import \(source.name)")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button(downloadingNetflix ? "Cancel" : "Done") { dismiss() }
                        .disabled(selectedFile != nil)
                }
            }
        }
        .interactiveDismissDisabled(selectedFile != nil)
        .fileImporter(isPresented: $isChoosing, allowedContentTypes: [.commaSeparatedText]) { result in
            switch result {
            case .success(let url):
                netflixReceipt = nil
                status = nil
                selectedFile = url
            case .failure:
                status = .failed("Written couldn’t open the selected file. Try choosing it again.")
            }
        }
        .onDisappear {
            if let browserDownload { removeBrowserDownload(browserDownload) }
        }
        .task(id: selectedFile) {
            guard let selectedFile else { return }
            await save(selectedFile)
        }
        .onReceive(NotificationCenter.default.publisher(for: RawArchive.netflixArchiveChanged)) { _ in
            if source == .netflix {
                Task { @MainActor in await refreshNetflixReceipt() }
            }
        }
    }

    private var netflixSignIn: some View {
        NetflixViewingHistoryBrowser(
            onDownloading: {
                netflixReceipt = nil
                downloadingNetflix = true
            },
            onDownload: { file, work in
                downloadingNetflix = false
                browserDownload = file
                browserWork = work
                selectedFile = file
            },
            onFailure: {
                downloadingNetflix = false
                status = .failed("Written couldn’t download this history from Netflix.")
            }
        )
        .overlay(alignment: .bottom) {
            if downloadingNetflix {
                ProgressView("Downloading Netflix viewing history…")
                    .padding(12)
                    .background(.regularMaterial, in: Capsule())
                    .padding()
                    .allowsHitTesting(false)
            }
        }
    }

    private var importStatus: some View {
        Form {
            if let instructions = source.fileImportInstructions {
                Section {
                    Text(instructions)
                    Link(source.exportLink.title, destination: source.exportLink.url)
                }
            }
            Section {
                if selectedFile != nil {
                    ProgressView("Saving CSV…")
                } else if source != .netflix {
                    Text("Written saves the full CSV in your private cloud archive so it can analyze the data later.")
                    Button("Choose and upload CSV") { isChoosing = true }
                }
                if let status { Text(status.message) }
                if source == .netflix, case .failed = status {
                    Button("Open Netflix again") { status = nil }
                    Button("Choose an existing CSV") { isChoosing = true }
                    Link(source.exportLink.title, destination: source.exportLink.url)
                }
            }
        }
    }

    private func removeBrowserDownload(_ url: URL) {
        guard browserDownload == url else { return }
        try? FileManager.default.removeItem(at: url.deletingLastPathComponent())
        browserDownload = nil
    }

    @MainActor
    private func refreshNetflixReceipt() async {
        guard let receipt = netflixReceipt,
              (try? await RawArchive.shared.netflixDownloadIsSaved(receipt)) == true,
              selectedFile == nil else { return }
        archiveSaved()
    }

    private func archiveSaved() {
        if case .saved = status { return }
        status = .saved
        PushService.finished(.archiveSaved, owner: owner)
    }

    private func save(_ url: URL) async {
        let automaticNetflix = browserDownload == url && source == .netflix
        var confirmed = false
        defer {
            removeBrowserDownload(url)
            browserWork?.end(success: confirmed)
            browserWork = nil
            selectedFile = nil
        }
        do {
            let receipt: RawArchive.ActivityReceipt
            if automaticNetflix {
                receipt = try await RawArchive.shared.stageNetflixDownload(url, owner: owner)
                netflixReceipt = receipt
            } else {
                receipt = try await RawArchive.shared.stageActivityCSV(url, source: source.archiveSource, owner: owner)
            }
            removeBrowserDownload(url)
            browserWork?.report(0.9, subtitle: "Saving the CSV")
            await RawArchive.shared.flushReplayArchives()
            try Task.checkCancellation()
            if automaticNetflix {
                confirmed = try await RawArchive.shared.netflixDownloadIsSaved(receipt)
                if !confirmed {
                    try await Task.sleep(for: .seconds(2))
                    await RawArchive.shared.flushReplayArchives()
                    confirmed = try await RawArchive.shared.netflixDownloadIsSaved(receipt)
                }
            } else {
                let queued = try await RawArchive.shared.activityExportIsQueued(receipt)
                confirmed = !queued
            }
            try Task.checkCancellation()
            if confirmed { archiveSaved() } else { status = .queued }
        } catch is CancellationError {
            return
        } catch {
            let fallback = browserDownload == nil
                ? "Written couldn’t read the CSV. Check that it’s available in Files and try again."
                : "Written couldn’t save the Netflix CSV. Try opening Netflix again."
            status = .failed((error as? RawArchive.ActivityExportError)?.errorDescription ?? fallback)
        }
    }
}
