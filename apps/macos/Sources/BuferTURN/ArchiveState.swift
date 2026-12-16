import BuferCore
import Foundation

/// Tracks local-disk consent separately from connection settings. Do not retry
/// writing a locked archive implicitly or replace unseen history with new captures.
@MainActor
final class ArchiveState {
    enum Mode { case off, enabled, readFailed, writeFailed }
    let vault: HistoryVault?
    private(set) var mode: Mode = .off
    private var storedIDs: [String] = []

    init(vault: HistoryVault?) { self.vault = vault }

    var needsAttention: Bool { mode == .readFailed || mode == .writeFailed }

    func changed(_ desk: Desk) -> Bool {
        mode == .enabled && storedIDs != desk.history.rows.map(\.id)
    }

    func restore(_ desk: Desk) async throws {
        guard let vault, desk.history.rows.isEmpty else { return }
        do {
            if let history = try await vault.load() {
                try desk.restoreLocal(history)
                storedIDs = history.rows.map(\.id)
                mode = .enabled
            } else {
                storedIDs.removeAll()
                mode = .off
            }
        } catch {
            mode = .readFailed
            throw Problem.archive
        }
    }

    func enable(_ desk: Desk) async throws {
        guard mode == .off, let vault else { throw Problem.archive }
        let history = desk.history
        do {
            try await vault.enable(history)
            storedIDs = history.rows.map(\.id)
            mode = .enabled
        } catch {
            // A locked Keychain must leave opt-in off. Never fall back to plaintext.
            throw (error as? Problem ?? Problem.archive)
        }
    }

    func persist(_ desk: Desk, retry: Bool = false) async throws {
        guard let vault else { return }
        if needsAttention && !retry { throw Problem.archive }
        guard changed(desk) || (retry && mode == .writeFailed) else { return }
        let history = desk.history
        do {
            try await vault.save(history)
            storedIDs = history.rows.map(\.id)
            mode = .enabled
        } catch {
            mode = .writeFailed
            throw Problem.archive
        }
    }

    func disable() async throws {
        guard let vault else { return }
        do {
            try await vault.disable()
            storedIDs.removeAll()
            mode = .off
        } catch {
            mode = .readFailed
            throw Problem.archive
        }
    }
}
