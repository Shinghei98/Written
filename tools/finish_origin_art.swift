// macOS worker. swiftc -O tools/finish_origin_art.swift -o finish-origin
// finish-origin input.png output.png "CITY" reference.png [x y width height] [--label-reviewed]
// The optional crop is in pixels from the top left. Only use --label-reviewed
// after a separate reading of the actual print verified its lettering.
import Foundation
import CoreGraphics
import ImageIO
import UniformTypeIdentifiers
import Vision

private let width = 384, height = 576
private let paper = CGRect(x: 7, y: 8, width: 370, height: 560)
private let printRect = paper.insetBy(dx: 14, dy: 15)

private func reject(_ code: String) -> Never {
    FileHandle.standardError.write(Data((code + "\n").utf8))
    exit(1)
}

private func decode(_ url: URL) -> CGImage {
    guard let data = try? Data(contentsOf: url, options: .mappedIfSafe),
          data.count <= 32 * 1024 * 1024,
          let src = CGImageSourceCreateWithData(data as CFData, nil),
          CGImageSourceGetType(src) as String? == UTType.png.identifier,
          CGImageSourceGetCount(src) == 1,
          let props = CGImageSourceCopyPropertiesAtIndex(src, 0, nil) as? [CFString: Any],
          let w = props[kCGImagePropertyPixelWidth] as? Int,
          let h = props[kCGImagePropertyPixelHeight] as? Int,
          (342...4096).contains(w), (530...4096).contains(h),
          (props[kCGImagePropertyOrientation] as? Int ?? 1) == 1,
          let image = CGImageSourceCreateImageAtIndex(src, 0, [kCGImageSourceShouldCacheImmediately: true] as CFDictionary),
          CGImageSourceGetStatusAtIndex(src, 0) == .statusComplete
    else { reject("invalid-png") }
    return image
}

private func canvas(_ w: Int, _ h: Int) -> CGContext {
    guard let ctx = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8,
                              bytesPerRow: w * 4, space: CGColorSpace(name: CGColorSpace.sRGB)!,
                              bitmapInfo: CGBitmapInfo.byteOrder32Big.rawValue |
                                CGImageAlphaInfo.premultipliedLast.rawValue)
    else { reject("canvas-unavailable") }
    ctx.interpolationQuality = .high
    return ctx
}

// Compare broad ink coverage at the common print size, not exact pixels or
// landmark geometry. Allow the new scene to move and resize the sun and skyline.
private struct Ink {
    var sky = 0, foreground = 0, vermilion = 0, lettering = 0
    var tallStroke = 0

    init(_ image: CGImage) {
        let w = Int(printRect.width), h = Int(printRect.height)
        let ctx = canvas(w, h)
        ctx.draw(image, in: CGRect(origin: .zero, size: printRect.size))
        defer { withExtendedLifetime(ctx) {} } // The context owns the sampled buffer.
        let bytes = ctx.data!.assumingMemoryBound(to: UInt8.self)
        var left = 0, right = 0, top = 0, bottom = 0, stroke = 0
        for y in 0..<h {
            var letters = 0
            for x in 0..<w {
                let p = bytes + 4 * (y * w + x)
                let r = Int(p[0]), g = Int(p[1]), b = Int(p[2])
                if p[3] < 250 { reject("transparent-print") }
                if r > 220 && g > 205 && b > 175 {
                    if x < 2 { left += 1 }
                    if x >= w - 2 { right += 1 }
                    if y < 2 { top += 1 }
                    if y >= h - 2 { bottom += 1 }
                }
                if y < h / 3 && r > 175 && r > g + 20 && r > b + 60 { sky += 1 }
                if r > 173 && r > g + 92 && r > b + 102 && g < 133 { vermilion += 1 }
                if y > 2 * h / 3 {
                    if r < 95 && g < 171 && b < 170 && g > r + 13 && b > r + 10 { foreground += 1 }
                    if x < 3 * w / 4 && r > 192 && g > 170 && b > 118 {
                        letters += 1
                    }
                }
            }
            lettering += letters
            stroke = letters >= 6 ? stroke + 1 : 0
            tallStroke = max(tallStroke, stroke)
        }
        // Full-bleed prints only. Never wrap a second paper border around one
        // the model drew. A reviewed crop can remove it without guessing bounds.
        if max(left, right) > h * 18 / 10 || max(top, bottom) > w * 18 / 10 {
            reject("border-in-print")
        }
    }

    func validate(against sample: Ink) {
        guard sample.sky > 0, sample.foreground > 0, sample.vermilion > 0, sample.lettering > 0,
              sky * 4 >= sample.sky, foreground * 4 >= sample.foreground,
              vermilion * 6 >= sample.vermilion else { reject("palette-mismatch") }
        guard tallStroke >= 12, lettering * 10 >= sample.lettering else { reject("label-missing") }
    }
}

private func spelling(_ value: String) -> String {
    value.folding(options: [.diacriticInsensitive, .caseInsensitive, .widthInsensitive],
                  locale: Locale(identifier: "en_US_POSIX")).filter(\.isLetter)
}

private func verifyLabel(_ image: CGImage, _ expected: String) {
    // No custom dictionary or autocorrection. Vision cannot see the target.
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.usesLanguageCorrection = false
    request.minimumTextHeight = 0.022
    do {
        try VNImageRequestHandler(cgImage: image).perform([request])
    } catch { reject("ocr-unavailable") }
    let lines = (request.results ?? []).filter { $0.boundingBox.midY < 0.42 }
    guard let left = lines.map(\.boundingBox.minX).min(), left < 0.24 else { reject("label-missing") }
    // Vision reports text in reading order, so stacked names and word breaks
    // can be compared as one string without accepting partial matches.
    let actual = lines.compactMap { $0.topCandidates(1).first?.string }.joined()
    guard spelling(actual) == expected else { reject("label-mismatch") }
}

private func finish(_ printImage: CGImage, output: URL) {
    // Same geometry as .agents/skills/written-origin-stamp/scripts/finish.swift.
    let ctx = canvas(width, height)
    ctx.setFillColor(CGColor(srgbRed: 0.99, green: 0.94, blue: 0.83, alpha: 1))
    ctx.fill(paper)
    ctx.draw(printImage, in: printRect)
    ctx.setBlendMode(.clear)
    let radius: CGFloat = 6.6
    func perforate(_ x: CGFloat, _ y: CGFloat) {
        ctx.fillEllipse(in: CGRect(x: x - radius, y: y - radius, width: 2 * radius, height: 2 * radius))
    }
    for i in 0...13 {
        let x = paper.minX + paper.width * CGFloat(i) / 13
        perforate(x, paper.minY)
        perforate(x, paper.maxY)
    }
    for i in 1..<20 {
        let y = paper.minY + paper.height * CGFloat(i) / 20
        perforate(paper.minX, y)
        perforate(paper.maxX, y)
    }
    let data = NSMutableData()
    guard let image = ctx.makeImage(),
          let dest = CGImageDestinationCreateWithData(data, UTType.png.identifier as CFString, 1, nil)
    else { reject("encode-failed") }
    CGImageDestinationAddImage(dest, image, nil)
    guard CGImageDestinationFinalize(dest) else { reject("encode-failed") }
    do {
        try (data as Data).write(to: output, options: .atomic)
    } catch { reject("write-failed") }
}

private func run() {
    var args = Array(CommandLine.arguments.dropFirst())
    let reviewed = args.last == "--label-reviewed"
    if reviewed { args.removeLast() }
    guard args.count == 4 || args.count == 8 else { reject("usage") }
    let city = spelling(args[2])
    guard !city.isEmpty, args[2].unicodeScalars.count <= 128 else { reject("invalid-city") }
    let input = URL(fileURLWithPath: args[0]).standardizedFileURL
    let output = URL(fileURLWithPath: args[1]).standardizedFileURL
    let reference = URL(fileURLWithPath: args[3]).standardizedFileURL
    guard input != output, reference != output else { reject("output-collision") }
    let stamp = decode(reference)
    guard stamp.width == width, stamp.height == height,
          let sample = stamp.cropping(to: printRect) else { reject("invalid-reference") }
    var printImage = decode(input)
    if args.count == 8 {
        guard let x = Int(args[4]), let y = Int(args[5]), let w = Int(args[6]), let h = Int(args[7]),
              x >= 0, y >= 0, w >= 342, h >= 530, x <= printImage.width - w, y <= printImage.height - h,
              let crop = printImage.cropping(to: CGRect(x: x, y: y, width: w, height: h))
        else { reject("invalid-crop") }
        printImage = crop
    }
    guard (0.59...0.73).contains(Double(printImage.width) / Double(printImage.height))
    else { reject("wrong-proportions") }
    Ink(printImage).validate(against: Ink(sample))
    if !reviewed { verifyLabel(printImage, city) }
    finish(printImage, output: output)
    print("ok")
}

run()
