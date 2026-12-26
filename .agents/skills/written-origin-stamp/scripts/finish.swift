// Package a portrait print behind a consistent, transparent perforated paper edge.
import AppKit
import ImageIO
import UniformTypeIdentifiers

let args = CommandLine.arguments
guard args.count == 7,
      let source = CGImageSourceCreateWithURL(URL(fileURLWithPath: args[1]) as CFURL, nil),
      let image = CGImageSourceCreateImageAtIndex(source, 0, nil),
      let x = Int(args[3]), let y = Int(args[4]), let w = Int(args[5]), let h = Int(args[6]),
      x >= 0, y >= 0, w > 0, h > 0, x + w <= image.width, y + h <= image.height,
      let printImage = image.cropping(to: CGRect(x: x, y: y, width: w, height: h))
else { fatalError("Supply a source PNG, output PNG and a valid print rectangle in source pixels.") }

let width = 384, height = 576
let ctx = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8,
                    bytesPerRow: width * 4, space: CGColorSpace(name: CGColorSpace.sRGB)!,
                    bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
let paper = CGRect(x: 7, y: 8, width: 370, height: 560)
ctx.setFillColor(CGColor(srgbRed: 0.99, green: 0.94, blue: 0.83, alpha: 1))
ctx.fill(paper)
ctx.interpolationQuality = .high
ctx.draw(printImage, in: paper.insetBy(dx: 14, dy: 15))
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

guard let final = ctx.makeImage(),
      let dest = CGImageDestinationCreateWithURL(URL(fileURLWithPath: args[2]) as CFURL,
                                                UTType.png.identifier as CFString, 1, nil)
else { fatalError("Could not create stamp PNG.") }
CGImageDestinationAddImage(dest, final, nil)
guard CGImageDestinationFinalize(dest) else { fatalError("Could not save stamp PNG.") }
