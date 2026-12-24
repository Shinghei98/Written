import AppKit
import CoreText
import ImageIO
import UniformTypeIdentifiers

enum RenderError: Error { case usage, missingFont, outputFailed }

let args = CommandLine.arguments
guard args.count == 3 else { throw RenderError.usage }
let hobby = args[1].split(whereSeparator: \.isWhitespace).joined(separator: " ")
    .trimmingCharacters(in: CharacterSet(charactersIn: ".,!?"))
    .uppercased(with: Locale(identifier: "en_US_POSIX"))
guard !hobby.isEmpty else { throw RenderError.usage }

guard let font = NSFont(name: "Impact", size: 180) else { throw RenderError.missingFont }
let words = ["EAT,", "SLEEP,", hobby + ",", "REPEAT."]
let lines = words.map { word in
    CTLineCreateWithAttributedString(NSAttributedString(string: word, attributes: [
        .font: font, .foregroundColor: NSColor.black
    ]))
}
let bounds = lines.map { CTLineGetBoundsWithOptions($0, .useGlyphPathBounds) }
let baselineStep = ceil(font.capHeight * 1.15)
let padding = CGFloat(12)
let width = Int(ceil(bounds.map(\.width).max()! + 2 * padding))
let top = bounds.enumerated().map { $0.element.maxY - CGFloat($0.offset) * baselineStep }.max()!
let bottom = bounds.enumerated().map { $0.element.minY - CGFloat($0.offset) * baselineStep }.min()!
let height = Int(ceil(top - bottom + 2 * padding))

guard let context = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8,
                              bytesPerRow: 0, space: CGColorSpaceCreateDeviceRGB(),
                              bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
else { throw RenderError.outputFailed }
context.clear(CGRect(x: 0, y: 0, width: width, height: height))
context.setShouldSmoothFonts(false)
context.setShouldAntialias(true)
for (index, line) in lines.enumerated() {
    context.textPosition = CGPoint(x: padding - bounds[index].minX,
                                   y: padding - bottom - CGFloat(index) * baselineStep)
    CTLineDraw(line, context)
}

let url = URL(fileURLWithPath: args[2]) as CFURL
guard let image = context.makeImage(),
      let output = CGImageDestinationCreateWithURL(url, UTType.png.identifier as CFString, 1, nil)
else { throw RenderError.outputFailed }
CGImageDestinationAddImage(output, image, nil)
guard CGImageDestinationFinalize(output) else { throw RenderError.outputFailed }
