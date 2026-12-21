// Local diagnostic for a folder of the owner's own originals or tester JPEGs.
// swiftc -D DEBUG Written/Services/OwnerPhotoLocation.swift tools/owner_photo_locations.swift -o /tmp/owner-photo-locations
// /tmp/owner-photo-locations --private-output /private/path/new.json /private/path/originals
// Never feed this private sidecar to a model or upload it to Written.
import CryptoKit
import Foundation
import ImageIO

@main
enum OwnerPhotoLocationTool {
    static func main() {
        do { try run() } catch {
            FileHandle.standardError.write(Data("""
            Expected --private-output NEW.json OWNER_IMAGE_DIRECTORY
            Use a new private file and a local folder of images without links. No files were replaced.

            """.utf8))
            exit(1)
        }
    }

    private static func run() throws {
        let args = CommandLine.arguments
        guard args.count == 4, args[1] == "--private-output" else { throw CocoaError(.fileReadInvalidFileName) }
        let output = URL(fileURLWithPath: args[2])
        let dir = URL(fileURLWithPath: args[3], isDirectory: true).standardizedFileURL
        let props = try dir.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
        guard props.isDirectory == true, props.isSymbolicLink != true else { throw CocoaError(.fileReadNoPermission) }
        // Keep this independent of LaunchServices, including in a headless shell.
        let extensions: Set<String> = ["jpg", "jpeg", "heic", "heif", "png", "tif", "tiff", "dng",
                                       "webp", "gif", "avif", "cr2", "cr3", "nef", "arw", "raf", "rw2", "orf"]
        let files = try FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil,
                                                               options: [.skipsHiddenFiles])
            .filter { extensions.contains($0.pathExtension.lowercased()) }
            .sorted { $0.lastPathComponent < $1.lastPathComponent }
        guard !files.isEmpty else { throw CocoaError(.fileNoSuchFile) }
        var photos = [OwnerPhotoLocation.Fields]()
        var located = 0, gps = 0, unreadable = 0, places = 0
        for file in files {
            let values = try file.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .isUbiquitousItemKey,
                                                            .ubiquitousItemDownloadingStatusKey])
            guard values.isRegularFile == true, values.isSymbolicLink != true else { throw CocoaError(.fileReadNoPermission) }
            let available = values.isUbiquitousItem != true || values.ubiquitousItemDownloadingStatus == .current
                || values.ubiquitousItemDownloadingStatus == .downloaded
            let original: OwnerPhotoLocation.Fields = autoreleasepool {
                guard available else { return ["status": "not_local"] }
                return OwnerPhotoLocation.original(CGImageSourceCreateWithURL(file as CFURL, nil))
            }
            if original["status"] as? String != "read" { unreadable += 1 }
            if original["coordinate"] != nil { located += 1 }
            if original["gps"] != nil { gps += 1 }
            if original["iptc_places"] != nil { places += 1 }
            let name = file.lastPathComponent
            var row: OwnerPhotoLocation.Fields = ["original": original]
            if name.range(of: #"^[0-9a-f]{32}\.jpg$"#, options: .regularExpression) != nil {
                row["file"] = name   // exact join to a tester manifest
            } else {
                row["filename_sha256"] = SHA256.hash(data: Data(name.utf8)).map { String(format: "%02x", $0) }.joined()
            }
            photos.append(row)
        }
        umask(0o077)
        let data = try JSONSerialization.data(withJSONObject: ["schema": "owner-photo-locations-v1", "photos": photos],
                                              options: [.sortedKeys])
        try data.write(to: output, options: .withoutOverwriting)
        print("\(photos.count) images, \(located) valid coordinates, \(gps) GPS blocks, \(places) IPTC place records, \(unreadable) unreadable or offline")
    }
}
