import Foundation
import Testing
@testable import BuferCore

/// Only one HistoryVault operation is awaited at a time; no OS keychain or personal files.
private final class FakeSecret: VaultSecret, @unchecked Sendable {
    var value: Data?
    var accessible = true
    var accessCount = 0

    func loadKey() throws -> Data? {
        accessCount += 1
        guard accessible else { throw Problem.keychain }
        return value
    }

    func storeKey(_ key: Data) throws {
        accessCount += 1
        guard accessible else { throw Problem.keychain }
        value = key
    }

    func removeKey() throws {
        guard accessible else { throw Problem.keychain }
        value = nil
    }
}

@Suite(.serialized) final class HistoryVaultTests {
    private let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    private let secret = FakeSecret()
    private var file: URL { directory.appendingPathComponent("history-v1.sealed") }
    private func open() -> HistoryVault { HistoryVault(directory: directory, secret: secret) }

    deinit {
        do {
            if FileManager.default.fileExists(atPath: directory.path) {
                try FileManager.default.removeItem(at: directory)
            }
        } catch { Issue.record("Could not remove temporary test archive") }
    }

    @Test
    func testMemoryOnlyDoesNotReadKeychainAndRefusesSavingWithoutIt() async throws {
        secret.accessible = false
        let vault = open()
        let empty = try await vault.load()
        #expect(empty == nil)
        #expect(secret.accessCount == 0)
        do { try await vault.enable(History()); Issue.record("Missing Keychain access") }
        catch Problem.keychain {}
        #expect(!(FileManager.default.fileExists(atPath: directory.path)))
    }

    @Test
    func testEncryptedRelaunchWithoutRemoteStateAndExpiryOnDisk() async throws {
        let when = Date(timeIntervalSince1970: 1_800_000_000)
        let first = try Clip(kind: .text, payload: Data("Synthetic text! Буфер".utf8))
        let second = try Clip(kind: .text, payload: Data("More synthetic text".utf8))
        var history = History()
        let firstID = history.insert(first, now: when)
        history.markSent(firstID)
        history.insert(second, now: when.addingTimeInterval(10))
        let vault = open()
        try await vault.enable(history, now: when.addingTimeInterval(10))
        let ciphertext = try Data(contentsOf: file)
        #expect(ciphertext.range(of: first.payload) == nil)
        #expect(ciphertext.range(of: second.payload) == nil)
        #expect(secret.value?.count == 32)
        #expect(ciphertext.range(of: try #require(secret.value)) == nil)
        let mode = try FileManager.default.attributesOfItem(atPath: file.path)[.posixPermissions] as? NSNumber
        #expect(mode?.intValue == 0o600)
        let relaunched = try await open().load(now: when.addingTimeInterval(100))
        let entries = try #require(relaunched?.rows)
        #expect(entries.map(\.clip) == [second, first])
        #expect(entries.allSatisfy { !$0.sent })
        #expect(entries.last?.id != firstID)
        let pruned = try await open().load(now: when.addingTimeInterval(Limits.age))
        #expect(pruned?.rows.map(\.clip) == [second])
        let oldClock = try await open().load(now: when.addingTimeInterval(100))
        #expect(oldClock?.rows.map(\.clip) == [second], "Expired payload must be removed from the file")
        try await vault.save(History(), now: when)
        let cleared = try await open().load(now: when)
        #expect(cleared?.rows.isEmpty == true)
        try await vault.disable()
        #expect(secret.value == nil)
        #expect(!(FileManager.default.fileExists(atPath: file.path)))
    }

    @Test
    func testLockedStoreAndTamperedArchiveAreNeverSilentlyReplaced() async throws {
        let vault = open()
        var history = History()
        history.insert(try Clip(kind: .text, payload: Data("test".utf8)))
        try await vault.enable(history)
        let first = try Data(contentsOf: file)
        secret.accessible = false
        do { try await vault.save(History()); Issue.record("Key required") }
        catch Problem.keychain {}
        #expect(try Data(contentsOf: file) == first)
        secret.accessible = true
        var changed = first
        changed[changed.endIndex - 1] ^= 0x40
        try changed.write(to: file)
        do { _ = try await open().load(); Issue.record("Tampered data accepted") }
        catch Problem.archive {}
        do { try await open().enable(History()); Issue.record("Corrupt archive overwritten") }
        catch Problem.archive {}
        #expect(try Data(contentsOf: file) == changed)
        try await vault.disable()
        #expect(secret.value == nil)
    }

    @Test
    func testBoundedHistoryPersistsAndRewritesWithFreshNonce() async throws {
        let vault = open()
        var history = History()
        for value in 1...65 { history.insert(try Clip(kind: .text, payload: Data(String(value).utf8))) }
        try await vault.enable(history)
        let first = try Data(contentsOf: file)
        try await vault.save(history)
        let second = try Data(contentsOf: file)
        #expect(first.prefix(12) != second.prefix(12))
        let saved = try await open().load()
        #expect(saved?.rows.count == Limits.count)
        #expect(saved?.rows.map(\.clip) == history.rows.map(\.clip))
        #expect(try FileManager.default.contentsOfDirectory(atPath: directory.path) == [file.lastPathComponent])
    }
}
