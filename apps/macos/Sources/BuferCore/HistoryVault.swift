import Foundation
#if canImport(CryptoKit)
import CryptoKit
#else
import Crypto
#endif

/// Separate from the server pairing. Key material is never written to the history directory.
public protocol VaultSecret: Sendable {
    func loadKey() throws -> Data?
    func storeKey(_ key: Data) throws
    func removeKey() throws
}

/// A single authenticated, bounded snapshot. File presence is the opt-in flag.
/// No metadata, pairing, plaintext, remote IDs or pending uploads are persisted separately.
public actor HistoryVault {
    private let file: URL
    private let secret: any VaultSecret
    private static let aad = Data("BuferTURN/macOS/history/v1".utf8)
    private static let limit = Limits.total + 64 * 1024
    private struct Saved: Codable {
        let when: Date
        let kind: UInt8
        let payload: Data
    }

    /// The caller supplies an application-specific directory, not a shared container.
    public init(directory: URL, secret: any VaultSecret) {
        self.file = directory.appendingPathComponent("history-v1.sealed")
        self.secret = secret
    }

    private var exists: Bool { FileManager.default.fileExists(atPath: file.path) }

    public func enable(_ history: History, now: Date = Date()) throws {
        guard !exists else { throw Problem.archive }
        let key = SymmetricKey(size: .bits256)
        let raw = key.withUnsafeBytes { Data($0) }
        // Fail closed. No archive directory (even an empty one) before Keychain succeeds.
        try secret.storeKey(raw)
        do {
            guard try secret.loadKey() == raw else { throw Problem.keychain }
            try write(history, with: key, now: now)
        } catch {
            if !exists { try? secret.removeKey() }
            throw error
        }
    }

    public func load(now: Date = Date()) throws -> History? {
        guard exists else { return nil } // No keychain access when the user has not opted in.
        let key = try currentKey()
        let info = try file.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey])
        guard info.isRegularFile == true, info.isSymbolicLink != true,
              let length = info.fileSize, (29...Self.limit).contains(length) else { throw Problem.archive }
        let handle = try FileHandle(forReadingFrom: file)
        defer { try? handle.close() }
        guard let encrypted = try handle.read(upToCount: Self.limit + 1), encrypted.count == length,
              let box = try? AES.GCM.SealedBox(combined: encrypted),
              let plain = try? AES.GCM.open(box, using: key, authenticating: Self.aad),
              let decoded = try? PropertyListDecoder().decode([Saved].self, from: plain),
              decoded.count <= Limits.count else { throw Problem.archive }
        var result = History()
        var bytes = 0
        for saved in decoded.reversed() {
            guard now.timeIntervalSince(saved.when) < Limits.age else { continue }
            guard let kind = Kind(rawValue: saved.kind) else { throw Problem.archive }
            let clip = try Clip(kind: kind, payload: saved.payload)
            try clip.checkForSecret()
            bytes += clip.envelopeSize
            guard bytes <= Limits.total else { throw Problem.archive }
            result.insert(clip, now: min(now, saved.when))
        }
        // Do not leave copies past the TTL after an offline period.
        if result.rows.count != decoded.count { try write(result, with: key, now: now) }
        return result
    }

    public func save(_ history: History, now: Date = Date()) throws {
        guard exists else { throw Problem.archive }
        try write(history, with: currentKey(), now: now)
    }

    public func disable() throws {
        if exists { try FileManager.default.removeItem(at: file) }
        try secret.removeKey()
    }

    private func currentKey() throws -> SymmetricKey {
        guard let key = try secret.loadKey(), key.count == 32 else { throw Problem.keychain }
        return SymmetricKey(data: key)
    }

    private func write(_ history: History, with key: SymmetricKey, now: Date) throws {
        var current = history
        current.prune(now: now)
        let rows = try current.rows.map { row -> Saved in
            try row.clip.checkForSecret()
            return Saved(when: row.date, kind: row.clip.kind.rawValue, payload: row.clip.payload)
        }
        let encoder = PropertyListEncoder()
        encoder.outputFormat = .binary
        let plain = try encoder.encode(rows)
        let box = try AES.GCM.seal(plain, using: key, authenticating: Self.aad)
        guard let encrypted = box.combined, encrypted.count <= Self.limit else { throw Problem.archive }
        let manager = FileManager.default
        var directory = file.deletingLastPathComponent()
        try manager.createDirectory(at: directory, withIntermediateDirectories: true,
                                    attributes: [.posixPermissions: 0o700])
        let info = try directory.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
        guard info.isDirectory == true, info.isSymbolicLink != true else { throw Problem.archive }
        try manager.setAttributes([.posixPermissions: 0o700], ofItemAtPath: directory.path)
        #if os(macOS)
        var flags = URLResourceValues()
        flags.isExcludedFromBackup = true
        try? directory.setResourceValues(flags)
        #endif
        try encrypted.write(to: file, options: .atomic)
        try manager.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
    }
}
