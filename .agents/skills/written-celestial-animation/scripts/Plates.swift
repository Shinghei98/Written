import Foundation
import SwiftUI
import CoreGraphics
import ImageIO
import UniformTypeIdentifiers

private func canvas(width: Int, height: Int) -> CGContext {
    let context = CGContext(
        data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 4 * width,
        space: CGColorSpace(name: CGColorSpace.sRGB)!,
        bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
    )!
    context.clear(CGRect(x: 0, y: 0, width: width, height: height))
    context.translateBy(x: 0, y: CGFloat(height))
    context.scaleBy(x: 1, y: -1)
    return context
}

private func writePNG(_ context: CGContext, named name: String) {
    let url = URL(fileURLWithPath: name + ".png")
    let type = UTType.png.identifier as CFString
    guard let destination = CGImageDestinationCreateWithURL(url as CFURL, type, 1, nil),
          let image = context.makeImage() else { fatalError("Cannot create \(name).png") }
    CGImageDestinationAddImage(destination, image, nil)
    guard CGImageDestinationFinalize(destination),
          let source = CGImageSourceCreateWithURL(url as CFURL, nil),
          let saved = CGImageSourceCreateImageAtIndex(source, 0, nil),
          saved.width == context.width, saved.height == context.height,
          saved.bitsPerPixel == 32, [.last, .premultipliedLast, .first, .premultipliedFirst].contains(saved.alphaInfo)
    else { fatalError("Invalid RGBA export for \(name).png") }
    print("\(name).png  \(saved.width) × \(saved.height) RGBA")
}

@main private struct Plates {
    @MainActor static func main() {
        precondition(Rose.Wash.glazes.allSatisfy { $0 != nil }, "Cannot load RoseGlazes.jpg")
        // Start at the garden's In bloom framing, in a 440 × 956 point viewport.
        let rose = canvas(width: 1320, height: 2868)
        rose.scaleBy(x: 3, y: 3)
        rose.translateBy(x: 220, y: 444)
        rose.scaleBy(x: 1.035, y: 1.035)
        rose.translateBy(x: -638, y: 70)
        Rose.draw(on: rose, bud: 1, bloom: 1, onSapling: false)
        writePNG(rose, named: "rose")
        // Sample the same petal geometry at earlier stages to vary the silhouettes in the field.
        for (name, amount) in [("bud", 0.37), ("cup", 0.56), ("opening", 0.78)] {
            let stage = canvas(width: 880, height: 1912)
            stage.scaleBy(x: 2, y: 2)
            stage.translateBy(x: 220, y: 444)
            stage.scaleBy(x: 1.035, y: 1.035)
            stage.translateBy(x: -638, y: 70)
            Rose.draw(on: stage, bud: 1, bloom: amount, onSapling: false)
            writePNG(stage, named: name)
        }

        let card = canvas(width: 1200, height: 1920)
        card.scaleBy(x: 4, y: 4)
        let frame = CGRect(x: 0, y: 0, width: 300, height: 480)
        let corners = RoundedRectangle(cornerRadius: 17, style: .continuous)
        card.addPath(corners.path(in: frame).cgPath)
        card.clip()
        CelestialCardBack(c: card).draw()
        writePNG(card, named: "card")
    }
}

