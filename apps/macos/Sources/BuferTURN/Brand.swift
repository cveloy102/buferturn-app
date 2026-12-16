import SwiftUI
import CoreText

// The terminal palette and the actual typefaces are shared with Windows/Linux.
// Process-local CGFonts avoid duplicate PostScript names across two Inter faces.
enum Brand {
    static func rgb(_ value: Int) -> Color {
        Color(.sRGB, red: Double((value >> 16) & 255) / 255,
              green: Double((value >> 8) & 255) / 255, blue: Double(value & 255) / 255)
    }
    static let ink = rgb(0xE8E4D9)
    static let muted = rgb(0xAAA79F)
    static let back = rgb(0x101010)
    static let card = rgb(0x181818)
    static let selected = rgb(0x242220)
    static let line = rgb(0x353535)
    static let red = rgb(0xF0443E)
    static let coral = rgb(0xFF655F)
    static let mint = rgb(0x8CDBAD)
    static let warning = rgb(0xFF9B91)

    private static let registered: [String: CGFont] = {
        var result = [String:CGFont]()
        for file in ["Inter-Display-Black", "Inter-Medium", "JetBrainsMono-Medium"] {
            var source = Bundle.main.url(forResource: file, withExtension: "ttf", subdirectory: "Fonts")
            guard let url = source, let provider = CGDataProvider(url: url as CFURL), let font = CGFont(provider) else { continue }
            result[file] = font
        }
        return result
    }()

    static let wordmark: Font = font("Inter-Display-Black", 31, fallback: .system(size: 31, weight: .black))

    private static let bodyFonts: [CGFloat: Font] = Dictionary(uniqueKeysWithValues:
        ([10,11,12,13,14,15,16,18,19] as [CGFloat]).map { pt in
            (pt, font("Inter-Medium", pt, fallback: .system(size: pt, weight: .medium)))
        })
    private static let monoFonts: [CGFloat: Font] = Dictionary(uniqueKeysWithValues:
        ([10,11] as [CGFloat]).map { pt in
            (pt, font("JetBrainsMono-Medium", pt, fallback: .system(size: pt, weight: .medium, design: .monospaced)))
        })

    private static func font(_ face: String, _ pt: CGFloat, fallback: Font) -> Font {
        registered[face].map { Font(CTFontCreateWithGraphicsFont($0, pt, nil, nil)) } ?? fallback
    }
    static func body(_ pt: CGFloat = 13) -> Font {
        bodyFonts[pt] ?? font("Inter-Medium", pt, fallback: .system(size: pt, weight: .medium))
    }
    static func mono(_ pt: CGFloat = 11) -> Font {
        monoFonts[pt] ?? font("JetBrainsMono-Medium", pt, fallback: .system(size: pt, weight: .medium, design: .monospaced))
    }
}

struct ActionStyle: ButtonStyle {
    var primary = false
    var compact = false
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        let pressed = configuration.isPressed
        return configuration.label
            .font(Brand.body(primary ? 14 : 12))
            .foregroundStyle(primary ? Brand.back : Brand.ink)
            .padding(.horizontal, compact ? 8 : 13)
            .frame(minHeight: compact ? 30 : (primary ? 43 : 36))
            .background(primary ? (pressed ? Brand.coral : Brand.red) : (pressed ? Brand.selected : Brand.card))
            .clipShape(RoundedRectangle(cornerRadius: 9, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 9, style: .continuous)
                .strokeBorder(primary ? Color.clear : Brand.line, lineWidth: 1))
            .contentShape(Rectangle())
            .opacity(enabled ? 1 : 0.6)
    }
}

struct ToolButton: View {
    let symbol: String
    let label: String
    var size: CGFloat = 29
    var accent = false
    let action: () -> Void
    @State private var hovered = false

    var body: some View {
        Button(action: action) {
            Image(systemName: symbol)
                .font(.system(size: 14, weight: .semibold))
                .foregroundStyle(hovered ? Brand.ink : (accent ? Brand.coral : Brand.muted))
                .frame(width: size, height: size)
                .background(hovered ? Brand.line : Color.clear,
                            in: RoundedRectangle(cornerRadius: 7, style: .continuous))
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .onHover { hovered = $0 }
        .help(label)
        .accessibilityLabel(label)
    }
}

extension View {
    func macCard() -> some View {
        self.padding(13)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(Brand.card, in: RoundedRectangle(cornerRadius: 11, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 11, style: .continuous)
                .strokeBorder(Brand.line, lineWidth: 1))
    }

    func macInput() -> some View {
        self.textFieldStyle(.plain)
            .font(Brand.body())
            .padding(.horizontal, 12)
            .frame(height: 39)
            .background(Brand.card, in: RoundedRectangle(cornerRadius: 8, style: .continuous))
            .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous)
                .strokeBorder(Brand.rgb(0x53514E), lineWidth: 1))
    }
}
