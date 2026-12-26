// From the repo root on macOS:
// swiftc Written/Models/DistilledRecord.swift Written/Services/{CSVExporter,ReplayArchiveFormat,AmazonOrderSnapshot,ActivityArchive}.swift tools/test_pet_capture.swift -o /tmp/pet-capture && /tmp/pet-capture
import Foundation
import ImageIO
import UniformTypeIdentifiers

/// Exercise real Swift page boundaries and Python reassembly without a retailer
/// session, personal photo, network connection or model call.
@main enum PetCaptureChecks {
    static func png(side: Int) -> Data {
        let bitmap = CGContext(data: nil, width: side, height: side, bitsPerComponent: 8, bytesPerRow: side * 4,
                               space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)!
        // Incompressible pixels force a split into two 1 MiB archive pages.
        let pixels = bitmap.data!.assumingMemoryBound(to: UInt32.self)
        var state: UInt32 = 389
        for index in 0..<(side * side) {
            state = state &* 1_664_525 &+ 1_013_904_223
            pixels[index] = state >> 8
        }
        let bytes = NSMutableData()
        let destination = CGImageDestinationCreateWithData(bytes, UTType.png.identifier as CFString, 1, nil)!
        CGImageDestinationAddImage(destination, bitmap.makeImage()!, nil)
        precondition(CGImageDestinationFinalize(destination))
        return bytes as Data
    }

    static func main() throws {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: directory) }
        let raw = png(side: 720)
        let photo = SavedPetPortrait.validated(raw)!
        precondition(photo.contentType == "image/png" && photo.bytes == raw && raw.count > 1_048_576)
        precondition(SavedPetPortrait.validated(png(side: 32)) == nil)
        precondition(SavedPetPortrait.validated(Data("invalid".utf8)) == nil)
        precondition(SavedPetPortrait.validated(Data(count: SavedPetPortrait.byteLimit + 1)) == nil)
        let image = directory.appendingPathComponent("fixture.png")
        try photo.bytes.write(to: image)

        for source in [OrderHistorySource.chewy, .petsmart] {
            let profile = SavedPetProfile(id: source == .chewy ? "pet-7" : nil, species: "Dog", breed: "Collie",
                                          birthday: nil, age: nil, sex: nil, weight: nil, weightUnit: nil, color: "Sable")
            let pet = AmazonOrderSnapshot.Purchase(order: "", asin: "", title: "Ari, Jr.", date: "", petProfile: profile)
            let csv = directory.appendingPathComponent("capture.csv")
            let rows = AmazonOrderSnapshot.csvHeader(for: source) + pet.csvRow(for: source)
            try Data(rows.utf8).write(to: csv)
            let capture = ActivityArchive.Portrait(filename: image.lastPathComponent, petRecordID: pet.id,
                                                   petName: pet.title, contentType: photo.contentType)
            let id = UUID()
            let key = ReplayArchiveFormat.runKey(source: source.archiveSource, id: id, startedAt: .now)
            let manifest = ReplayArchiveFormat.manifestName(runKey: key)
            var files = [String]()
            try ActivityArchive.stage(csv: csv, source: source.archiveSource, runID: id,
                                      coverage: AmazonOrderSnapshot.Coverage.accountHistory.rawValue,
                                      portraits: [(capture, image)], portraitFailures: 0) { payload, filename in
                let json = try JSONSerialization.data(withJSONObject: payload, options: [.sortedKeys])
                try ReplayArchiveFormat.gzip(json)!.write(to: directory.appendingPathComponent(filename))
                files.append(filename)
            }
            precondition(files.count == 4 && files.last == manifest)
            var pending = Set(files)
            for page in files.dropLast().reversed() {
                precondition(!ReplayArchiveFormat.canUpload(manifest, withPending: pending))
                precondition(ReplayArchiveFormat.canUpload(page, withPending: pending))
                pending.remove(page)
            }
            precondition(ReplayArchiveFormat.canUpload(manifest, withPending: pending))
            let previous = ReplayArchiveFormat.manifestName(runKey: ReplayArchiveFormat.runKey(
                source: source.archiveSource, id: UUID(), startedAt: .now))
            pending.insert(previous)
            precondition(!ReplayArchiveFormat.canUpload(manifest, withPending: pending, latestPetManifest: manifest))
            precondition(ReplayArchiveFormat.canUpload(previous, withPending: pending, latestPetManifest: manifest))
            pending.remove(previous)
            precondition(ReplayArchiveFormat.canUpload(manifest, withPending: pending, latestPetManifest: manifest))
        }

        let worker = Process()
        worker.executableURL = URL(fileURLWithPath: "/usr/bin/env")
        worker.arguments = ["python3.12", "-B", "-c", """
            from pathlib import Path
            import sys
            from tools.pet_reference import select_reference
            root = Path(sys.argv[1])
            for vendor, key in [('chewy', 'pet-7'), ('petsmart', 'Ari, Jr.|Dog')]:
                manifest, = root.glob(vendor + '_orders__*__manifest.json.gz')
                row = dict(source=vendor, item_id=key, name='Ari, Jr.', creator='Dog',
                           detail='Dog · Collie', color='Sable', manifest=manifest.name)
                read = lambda name: (root / name).read_bytes()
                assert select_reference([row], read) == ('Dog · Collie · Sable', read('fixture.png'))
                assert select_reference([dict(row, item_id='another')], read) is None
                assert select_reference([dict(row, manifest=None)], read) == ('Dog · Collie · Sable', None)
                manifest.with_name(manifest.name.replace('manifest', 'page-3')).unlink()
                try:
                    select_reference([row], read)
                except FileNotFoundError:
                    pass
                else:
                    raise AssertionError('Missing portrait page silently changed to description')
            """, directory.path]
        try worker.run()
        worker.waitUntilExit()
        precondition(worker.terminationStatus == 0)
        print("Swift and Python verified both retailers, multi-page portrait hashes, manifest order, identity and missing pages.")
    }
}
