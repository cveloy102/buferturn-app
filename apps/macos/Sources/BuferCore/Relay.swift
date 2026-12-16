import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

public struct Metadata: Identifiable, Codable, Equatable {
    public let id: String
    public let createdAt: Int64
    public let size: Int
    public var date: Date { Date(timeIntervalSince1970: Double(createdAt) / 1000) }

    static func validID(_ value: String) -> Bool {
        guard value.utf8.count == 36, let uuid = UUID(uuidString: value),
              uuid.uuidString.lowercased() == value else { return false }
        let bytes = uuid.uuid
        return bytes.6 >> 4 == 4 && bytes.8 >> 6 == 2
    }

    static func decodeList(_ data: Data, now: Date) throws -> [Metadata] {
        struct Snapshot: Decodable { let items: [Metadata] }
        guard data.count <= Limits.maxList,
              let rows = try? JSONDecoder().decode(Snapshot.self, from: data).items,
              rows.count <= Limits.count else { throw Problem.invalidResponse }
        var seen = Set<String>()
        var total = 0
        var latest = Int64.max
        for item in rows {
            guard validID(item.id), seen.insert(item.id).inserted,
                  (30...Limits.maxEnvelope).contains(item.size),
                  item.createdAt > 0, item.createdAt <= latest else { throw Problem.invalidResponse }
            total += item.size
            latest = item.createdAt
        }
        guard total <= Limits.total else { throw Problem.invalidResponse }
        return rows.filter { now.timeIntervalSince($0.date) < Limits.age }
    }
}

public struct Relay {
    public typealias Transport = (URLRequest, Int) async throws -> (Int, Data)
    public let pairing: Pairing
    private let perform: Transport

    public init(pairing: Pairing, perform: @escaping Transport) {
        self.pairing = pairing
        self.perform = perform
    }

    private func request(_ method: String, _ id: String? = nil, body: Data? = nil,
                         limit: Int, expected: Set<Int>) async throws -> Data {
        var url = pairing.base.appendingPathComponent("v1").appendingPathComponent("clips")
        if let id {
            guard Metadata.validID(id) else { throw Problem.invalid }
            url.appendPathComponent(id)
        }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 15)
        request.httpMethod = method
        request.httpShouldHandleCookies = false
        request.setValue("Bearer " + pairing.token, forHTTPHeaderField: "Authorization")
        request.setValue("identity", forHTTPHeaderField: "Accept-Encoding")
        if let body {
            request.httpBody = body
            request.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
        }
        let (status, data) = try await perform(request, limit)
        switch status {
        case 401, 403: throw Problem.rejected
        case 404: throw Problem.missing
        case 409: throw Problem.conflict
        case 413: throw Problem.oversized
        case 429, 500..<600: throw Problem.unavailable
        default:
            guard expected.contains(status), data.count <= limit else { throw Problem.invalidResponse }
            return data
        }
    }

    public func list(now: Date = Date()) async throws -> [Metadata] {
        let data = try await request("GET", limit: Limits.maxList, expected: [200])
        return try Metadata.decodeList(data, now: now)
    }

    public func get(_ item: Metadata) async throws -> Clip {
        let data = try await request("GET", item.id, limit: item.size, expected: [200])
        guard data.count == item.size else { throw Problem.invalidResponse }
        return try pairing.open(data, id: item.id)
    }

    func put(id: String, envelope: Data) async throws {
        _ = try await request("PUT", id, body: envelope, limit: 1024, expected: [201, 204])
    }

    public func delete(_ item: Metadata) async throws {
        _ = try await request("DELETE", item.id, limit: 1024, expected: [204])
    }
}

/// All clipboard access flows through two explicit user actions. No observation or background sync.
@MainActor
public final class Desk {
    public private(set) var history = History()
    public private(set) var remote: [Metadata] = []
    public private(set) var pairing: Pairing?
    private let board: Pasteboard
    private var relay: Relay?
    private var connectionID = UUID()
    private struct Upload {
        let remoteID: String
        let body: Data
    }
    private var pending: [String: Upload] = [:]
    private var sentIDs: [String: String] = [:]
    // A one-step upload is not a local-history insertion. Keep only the sealed
    // envelope until the server confirms the PUT or the user discards its retry.
    private var sharedUpload: Upload?
    private var activeShare: UUID?
    public var hasPendingShare: Bool { sharedUpload != nil }


    public init(board: Pasteboard) { self.board = board }

    public func configure(_ relay: Relay?) {
        connectionID = UUID()
        self.relay = relay
        pairing = relay?.pairing
        remote = []
        pending = [:]
        sentIDs = [:]
        activeShare = nil
        sharedUpload = nil
        for item in history.rows { history.markSent(item.id, sent: false) }
    }

    public func prune(now: Date = Date()) {
        history.prune(now: now)
        let expired = Set(remote.filter { now.timeIntervalSince($0.date) >= Limits.age }.map(\.id))
        remote.removeAll { expired.contains($0.id) }
        for (localID, remoteID) in sentIDs where expired.contains(remoteID) {
            history.markSent(localID, sent: false)
            sentIDs.removeValue(forKey: localID)
        }
        let alive = Set(history.rows.map(\.id))
        pending = pending.filter { alive.contains($0.key) }
        sentIDs = sentIDs.filter { alive.contains($0.key) }
    }

    public func capture() async throws -> String {
        let clip = try await board.read()
        return try save(clip)
    }

    /// An independent local snapshot, never created by refreshing a server list.
    @discardableResult
    public func save(_ clip: Clip, from item: Metadata? = nil) throws -> String {
        prune()
        try clip.checkForSecret()
        if let item, !remote.contains(item) { throw Problem.missing }
        let id = history.insert(clip)
        if let item {
            pending[id] = nil
            sentIDs[id] = item.id
            history.markSent(id)
        }
        prune()
        return id
    }

    public func copy(_ clip: Clip) throws { try board.write(clip) }

    public func remove(_ id: String) {
        history.remove(id)
        sentIDs.removeValue(forKey: id)
        pending.removeValue(forKey: id)
    }

    /// Only restore before the first local edit, never resurrect entries after a user's deletion.
    public func restoreLocal(_ saved: History, now: Date = Date()) throws {
        guard history.rows.isEmpty else { throw Problem.archive }
        history = saved
        prune(now: now)
    }

    public func clearLocal() {
        history = History()
        pending = [:]
        sentIDs = [:]
    }

    public func send(_ id: String) async throws {
        prune()
        guard let relay else { throw Problem.invalidServer }
        guard let entry = history.rows.first(where: { $0.id == id }) else { throw Problem.missing }
        if entry.sent { return }
        try entry.clip.checkForSecret()
        // Keep exactly the same ID and ciphertext if the HTTP response is lost.
        if pending[id] == nil {
            let remoteID = UUID().uuidString.lowercased()
            pending[id] = Upload(remoteID: remoteID, body: try relay.pairing.seal(entry.clip, id: remoteID))
        }
        guard let upload = pending[id] else { throw Problem.missing }
        try await relay.put(id: upload.remoteID, envelope: upload.body)
        guard pending[id]?.remoteID == upload.remoteID else { return }
        pending.removeValue(forKey: id)
        sentIDs[id] = upload.remoteID
        history.markSent(id)
    }

    public func pasteToFeed(retry: Bool = false) async throws {
        guard let relay else { throw Problem.invalidServer }
        guard activeShare == nil, retry == (sharedUpload != nil) else { throw Problem.conflict }
        let current = connectionID
        let request = UUID()
        activeShare = request
        defer { if activeShare == request { activeShare = nil } }
        if !retry {
            let clip = try await board.read()
            try Task.checkCancellation()
            guard current == connectionID else { throw Problem.missing }
            let id = UUID().uuidString.lowercased()
            let pairing = relay.pairing
            let sealed = try await Task.detached(priority: .userInitiated) {
                try pairing.seal(clip, id: id)
            }.value
            try Task.checkCancellation()
            guard current == connectionID else { throw Problem.missing }
            sharedUpload = Upload(remoteID: id, body: sealed)
        }
        guard let upload = sharedUpload else { throw Problem.missing }
        do {
            try await relay.put(id: upload.remoteID, envelope: upload.body)
        } catch {
            if current == connectionID, let problem = error as? Problem,
               [.conflict, .oversized, .rejected, .missing].contains(problem) { sharedUpload = nil }
            throw error
        }
        guard current == connectionID else { throw Problem.missing }
        sharedUpload = nil
    }

    public func cancelShareRetry() {
        guard activeShare == nil else { return }
        sharedUpload = nil
    }

    public func refresh() async throws {
        guard let relay else { throw Problem.invalidServer }
        let current = connectionID
        let rows = try await relay.list()
        try Task.checkCancellation()
        guard current == connectionID else { throw Problem.missing }
        remote = rows
        let visible = Set(remote.map(\.id))
        for (localID, remoteID) in sentIDs where !visible.contains(remoteID) {
            history.markSent(localID, sent: false)
            sentIDs.removeValue(forKey: localID)
        }
    }

    public func preview(_ item: Metadata) async throws -> Clip {
        guard let relay, remote.contains(item) else { throw Problem.missing }
        let current = connectionID
        let clip = try await relay.get(item)
        try Task.checkCancellation()
        prune()
        guard current == connectionID, remote.contains(item) else { throw Problem.missing }
        return clip
    }

    public func delete(_ item: Metadata) async throws {
        guard let relay, remote.contains(item) else { throw Problem.missing }
        let current = connectionID
        try await relay.delete(item)
        guard current == connectionID else { throw Problem.missing }
        remote.removeAll { $0.id == item.id }
        for (localID, remoteID) in sentIDs where remoteID == item.id {
            history.markSent(localID, sent: false)
            sentIDs.removeValue(forKey: localID)
        }
    }
}
