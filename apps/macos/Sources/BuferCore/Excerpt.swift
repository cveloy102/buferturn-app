import Foundation

/// A bounded, plain-text summary. Clipboard bytes are never edited; invisible
/// controls are made visible so the label cannot disguise a different payload.
public struct Excerpt: Equatable {
    public let text: String
    public let needsReview: Bool

    public init(_ clip: Clip) {
        guard clip.kind == .text else { text = "PNG"; needsReview = false; return }
        let bytes = clip.payload
        var end = min(512, bytes.count)
        // Do not split a scalar in a UTF-8 sequence at the display boundary.
        while end < bytes.count && end > 0 && bytes[end] & 0xC0 == 0x80 { end -= 1 }
        var rendered = ""
        var modified = false
        for scalar in String(decoding: bytes.prefix(end), as: UTF8.self).unicodeScalars {
            switch scalar.value {
            case 10: rendered += " ↵ "; modified = true
            case 13: rendered += " ␍ "; modified = true
            case 9: rendered += " ⇥ "; modified = true
            case 0...31, 127...159, 0x061C, 0x200B, 0x200E...0x200F,
                 0x2028...0x202E, 0x2066...0x2069, 0xFEFF:
                rendered += "⟦U+\(String(scalar.value, radix: 16, uppercase: true))⟧"
                modified = true
            default: rendered.unicodeScalars.append(scalar)
            }
        }
        let shortened = bytes.count > end || rendered.count > 84
        if shortened { rendered = String(rendered.prefix(84)) + "…" }
        if rendered.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            rendered = "Пробелы · \(bytes.count) Б"
            modified = true
        }
        self.text = rendered
        self.needsReview = shortened || modified || bytes.count > 40
    }
}
