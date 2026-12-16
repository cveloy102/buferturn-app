// Approved "Копии" mark, identical image to the Windows and Linux clients.
import CoreGraphics
import Foundation
import ImageIO

let input = URL(fileURLWithPath: #filePath).deletingLastPathComponent().appendingPathComponent("Copies.png")
guard let source = CGImageSourceCreateWithURL(input as CFURL, nil),
      let icon = CGImageSourceCreateImageAtIndex(source, 0, nil)
else { throw CocoaError(.fileReadCorruptFile) }

func render(_ pixels: Int, to destination: URL) throws {
    guard let rgb = CGColorSpace(name: CGColorSpace.sRGB),
          let ctx = CGContext(data: nil, width: pixels, height: pixels, bitsPerComponent: 8,
                              bytesPerRow: 0, space: rgb, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)
    else { throw CocoaError(.fileWriteUnknown) }
    ctx.interpolationQuality = .high
    let size = CGFloat(pixels)
    // Keep a small optical inset on macOS, never rescale the status bar template.
    let inset = round(size * 0.06)
    ctx.draw(icon, in: CGRect(x: inset, y: inset, width: size - 2*inset, height: size - 2*inset))
    guard let image = ctx.makeImage(),
          let file = CGImageDestinationCreateWithURL(destination as CFURL, "public.png" as CFString, 1, nil)
    else { throw CocoaError(.fileWriteUnknown) }
    CGImageDestinationAddImage(file, image, nil)
    guard CGImageDestinationFinalize(file) else { throw CocoaError(.fileWriteUnknown) }
}

let output = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
for points in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let basename = "icon_\(points)x\(points)" + (scale == 1 ? "" : "@2x")
        try render(points * scale, to: output.appendingPathComponent(basename + ".png"))
    }
}
