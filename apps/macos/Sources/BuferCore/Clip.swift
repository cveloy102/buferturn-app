import Foundation

public enum Limits {
    public static let count = 50
    public static let payload = 5 * 1024 * 1024
    public static let total = 25 * 1024 * 1024
    public static let overhead = 12 + 1 + 16
    public static let maxEnvelope = payload + overhead
    public static let maxList = 32 * 1024
    public static let age: TimeInterval = 7 * 24 * 60 * 60
}

public enum Problem: Error, LocalizedError, Equatable {
    case empty, concealed, invalid, oversized, invalidCode, invalidServer, invalidResponse
    case multiple, file, changed, archive, expiredInvitation, loginItem
    case unavailable, rejected, conflict, missing, clipboard, keychain, integrity
    public var errorDescription: String? {
        switch self {
        case .empty: return "Скопируйте текст или картинку."
        case .concealed: return "Пропущено: защищённая запись или код подключения."
        case .multiple: return "Скопируйте один текст или одно изображение за раз."
        case .file: return "Файлы не читаются. Скопируйте сам текст или изображение."
        case .archive: return "Архив Mac недоступен. Изменения только в памяти. Проверьте настройки."
        case .changed: return "Буфер изменился. Нажмите «Вставить» ещё раз."
        case .invalid: return "Нужен текст или корректное изображение."
        case .oversized: return "Лимит: 5 МиБ, до 16 Мп на изображение."
        case .invalidCode: return "Нужен одноразовый код ct2. Проверьте его целиком."
        case .expiredInvitation: return "Код использован или истёк. Запросите новый код ct2."
        case .loginItem: return "Не удалось изменить автозапуск. Проверьте настройки macOS."
        case .invalidServer: return "Нужен HTTPS-адрес без пароля и параметров."
        case .invalidResponse: return "Неверный ответ сервера."
        case .unavailable: return "Сервер недоступен. Проверьте сеть и HTTPS."
        case .rejected: return "Доступ отозван. Подключите устройство заново с новым кодом."
        case .conflict: return "Такая запись уже существует на сервере."
        case .missing: return "Запись удалена или устарела. Лента обновится автоматически."
        case .clipboard: return "Нет доступа к буферу. Повторите ещё раз."
        case .keychain: return "Нет доступа к Связке ключей."
        case .integrity: return "Не удалось расшифровать запись."
        }
    }
}

public enum Kind: UInt8, Sendable { case text = 1, png = 2 }

public struct Clip: Equatable, Sendable {
    public let kind: Kind
    public let payload: Data
    public var envelopeSize: Int { payload.count + Limits.overhead }

    public init(kind: Kind, payload: Data) throws {
        guard !payload.isEmpty else { throw Problem.empty }
        guard payload.count <= Limits.payload else { throw Problem.oversized }
        switch kind {
        case .text:
            guard !payload.contains(0), String(data: payload, encoding: .utf8) != nil else { throw Problem.invalid }
        case .png:
            // Fast bounds check before passing untrusted data to ImageIO for full decoding.
            let prefix: [UInt8] = [137,80,78,71,13,10,26,10, 0,0,0,13,73,72,68,82]
            guard payload.count >= 57, payload.starts(with: prefix),
                  payload.suffix(12).elementsEqual([0,0,0,0,73,69,78,68,174,66,96,130]) else {
                throw Problem.invalid
            }
            let width = payload.dropFirst(16).prefix(4).reduce(0) { ($0 << 8) | Int($1) }
            let height = payload.dropFirst(20).prefix(4).reduce(0) { ($0 << 8) | Int($1) }
            try Self.checkPixels(width: width, height: height)
            try Self.checkPNGChunks(payload)
        }
        // Normalize slice indices: authenticated payloads arrive as Data.dropFirst().
        self.kind = kind
        self.payload = Data(payload)
    }

    // Check framing before invoking ImageIO. Some decoders silently flatten APNG,
    // or accept a second file after IEND. The wire format permits one still image.
    private static func checkPNGChunks(_ data: Data) throws {
        let bytes = Data(data)
        var offset = 8
        var sawPixels = false
        while offset <= bytes.count - 12 {
            let count = bytes[offset..<(offset+4)].reduce(0) { ($0 << 8) | Int($1) }
            guard count <= bytes.count - offset - 12 else { throw Problem.invalid }
            let type = bytes[(offset+4)..<(offset+8)]
            offset += count + 12
            if type.elementsEqual("IEND".utf8) {
                guard sawPixels, count == 0, offset == bytes.count else { throw Problem.invalid }
                return
            }
            if type.elementsEqual("IDAT".utf8) { sawPixels = true }
            guard !type.elementsEqual("acTL".utf8), !type.elementsEqual("fcTL".utf8),
                  !type.elementsEqual("fdAT".utf8) else { throw Problem.invalid }
        }
        throw Problem.invalid
    }

    /// Keep a pairing code out of history and uploads even inside a larger pasted message.
    /// The caller still needs to check unmarked passwords and other private text.
    public func checkForSecret() throws {
        guard kind == .text else { return }
        let stripped = payload.drop(while: { $0 == 32 || (9...13).contains($0) })
        for marker in ["ct1.", "ct2.", "dt2."] {
            let prefix = Data(marker.utf8)
            if stripped.starts(with: prefix) { throw Problem.concealed }
            var remainder = payload[...]
            while let match = remainder.range(of: prefix) {
                remainder = remainder[match.upperBound...]
                guard remainder.count >= 43 else { break }
                let candidate = remainder.prefix(43)
                if candidate.allSatisfy({ (65...90).contains($0) || (97...122).contains($0)
                    || (48...57).contains($0) || $0 == 45 || $0 == 95 }) {
                    throw Problem.concealed
                }
            }
        }
    }

    public static func checkPixels(width: Int, height: Int) throws {
        guard width > 0, height > 0 else { throw Problem.invalid }
        guard width <= 16_384, height <= 16_384, width * height <= 16_777_216 else {
            throw Problem.oversized
        }
    }
}

@MainActor
public protocol Pasteboard {
    func read() async throws -> Clip
    func write(_ clip: Clip) throws
}

public struct Entry: Identifiable, Sendable {
    public let id: String
    public let clip: Clip
    public let date: Date
    public var sent: Bool
}

public struct History: Sendable {
    public private(set) var rows: [Entry] = []

    public init() {}

    @discardableResult
    public mutating func insert(_ clip: Clip, now: Date = Date()) -> String {
        prune(now: now)
        if let latest = rows.first, latest.clip == clip { return latest.id }
        let id = UUID().uuidString.lowercased()
        rows.insert(Entry(id: id, clip: clip, date: now, sent: false), at: 0)
        var size = 0
        rows = Array(rows.prefix(Limits.count).prefix {
            size += $0.clip.envelopeSize
            return size <= Limits.total
        })
        return id
    }

    public mutating func prune(now: Date = Date()) {
        rows.removeAll { now.timeIntervalSince($0.date) >= Limits.age }
    }

    public mutating func remove(_ id: String) { rows.removeAll { $0.id == id } }

    public mutating func markSent(_ id: String, sent: Bool = true) {
        if let index = rows.firstIndex(where: { $0.id == id }) { rows[index].sent = sent }
    }
}
