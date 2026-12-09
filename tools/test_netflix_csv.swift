import Foundation

@main
struct NetflixCSVChecks {
    static func main() throws {
        let history = URL(string: "https://www.netflix.com/settings/viewing-history")!
        let export = URL(string: "https://www.netflix.com/viewingactivitycsv?profile=fixture")!
        let request = URLRequest(url: export)
        precondition(NetflixCSVDownload.canHandOff(request, from: history))
        precondition(!NetflixCSVDownload.canHandOff(request, from: URL(string: "https://www.netflix.com/login")))
        precondition(!NetflixCSVDownload.canHandOff(request, from: URL(string: "https://netflix.com/viewingactivity")))
        precondition(!NetflixCSVDownload.canHandOff(
            URLRequest(url: URL(string: "https://www.netflix.com.other.example/viewingactivitycsv")!), from: history))
        var post = request
        post.httpMethod = "POST"
        precondition(!NetflixCSVDownload.canHandOff(post, from: history))
        let blob = URLRequest(url: URL(string: "blob:https://www.netflix.com/synthetic")!)
        precondition(!NetflixCSVDownload.canHandOff(blob, from: history))

        let csvResponse = HTTPURLResponse(url: export, statusCode: 200, httpVersion: nil,
                                         headerFields: ["Content-Type": "text/csv; charset=utf-8"])!
        precondition(NetflixCSVDownload.isCSV(csvResponse))
        let unauthorized = HTTPURLResponse(url: export, statusCode: 403, httpVersion: nil,
                                          headerFields: ["Content-Type": "text/csv"])!
        precondition(!NetflixCSVDownload.isCSV(unauthorized))

        let file = try NetflixCSVDownload.stagingDestination()
        defer { try? FileManager.default.removeItem(at: file.deletingLastPathComponent()) }
        let accepted = [
            Data("\u{FEFF}\"Title\",\"Date\"\r\n\"中文, Example\",12/9/2026\r\n".utf8),
            Data("Titre;Date\nExemple;09/12/2026\n".utf8),
            "標題,日期\n範例,2026/12/09\n".data(using: .utf16)!,
            Data("Title,Date\n".utf8),
        ]
        for bytes in accepted {
            try bytes.write(to: file)
            try NetflixCSVDownload.validate(file)
            let sameBytes = try Data(contentsOf: file)
            precondition(sameBytes == bytes)
        }

        for text in ["<html>Sign in, Netflix</html>", "{\"error\": \"sign in\"}", "Title,Date,Other", "Title;Date;Other", ""] {
            try Data(text.utf8).write(to: file)
            do {
                try NetflixCSVDownload.validate(file)
                preconditionFailure("An invalid Netflix export was accepted")
            } catch NetflixCSVDownload.DownloadError.invalidExport { }
        }
        print("Netflix scope, CSV validation, multilingual headers and exact bytes passed")
    }
}
