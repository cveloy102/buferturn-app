import Foundation
import Testing
@testable import BuferCore

private struct EnrollmentVector: Decodable {
    let invitationCode: String
    let invitationBearer: String
    let deviceCode: String
    let deviceBearer: String
    let deviceDigestHex: String

    static func load() throws -> Self {
        var path = URL(fileURLWithPath: #filePath)
        for _ in 0..<5 { path.deleteLastPathComponent() }
        return try JSONDecoder().decode(Self.self, from: Data(contentsOf: path.appendingPathComponent("protocol/pairing-v2.json")))
    }
}

private func syntheticCode(_ prefix: String = "dt2") -> String {
    func bytes() -> String { Data((0..<32).map { _ in UInt8.random(in: 0...255) }).base64URL }
    return prefix + "." + bytes() + "." + bytes()
}

private struct Vectors: Decodable {
    let pairingCode: String
    let token: String
    let items: [Item]

    struct Item: Decodable {
        let id: String
        let kind: UInt8
        let payloadBase64: Data
        let envelopeBase64: Data
        let size: Int
    }

    static func load() throws -> Vectors {
        var path = URL(fileURLWithPath: #filePath)
        for _ in 0..<5 { path.deleteLastPathComponent() }
        return try JSONDecoder().decode(Self.self, from: Data(contentsOf: path.appendingPathComponent("protocol/vectors.json")))
    }
}

@MainActor private final class FakeBoard: BuferCore.Pasteboard {
    var reads = 0
    var writes: [Clip] = []
    let clip: Clip

    init(_ clip: Clip) { self.clip = clip }
    func read() throws -> Clip { reads += 1; return clip }
    func write(_ clip: Clip) throws { writes.append(clip) }
}

@Suite(.serialized) final class BuferCoreTests {
    let server = "https://relay.example.test/bufer/"
    @Test
    func testSharedVectorsAndIntegrity() throws {
        let vectors = try Vectors.load()
        let v2 = try EnrollmentVector.load()
        let pairing = try Pairing(server: server, code: v2.deviceCode)
        #expect(throws: (any Error).self) { _ = try Pairing(server: server, code: vectors.pairingCode) }
        #expect(pairing.token == v2.deviceBearer)
        #expect(pairing.token != vectors.token)
        #expect(Set(vectors.items.map(\.kind)) == [1, 2])
        for item in vectors.items {
            let envelope = item.envelopeBase64
            let clip = try Clip(kind: #require(Kind(rawValue: item.kind)), payload: item.payloadBase64)
            #expect(clip.envelopeSize == item.size)
            #expect(try pairing.open(envelope, id: item.id) == clip)
            #expect(try pairing.seal(clip, id: item.id, nonce: .init(data: envelope.prefix(12))) == envelope)
            #expect(throws: (any Error).self) { _ = try pairing.open(envelope, id: UUID().uuidString.lowercased()) }
            var changed = envelope
            changed[changed.count - 1] ^= 1
            #expect(throws: (any Error).self) { _ = try pairing.open(changed, id: item.id) }
            let other = try Pairing(server: server, code: syntheticCode())
            #expect(throws: (any Error).self) { _ = try other.open(envelope, id: item.id) }
        }
    }

    @Test
    func testPairingValidation() throws {
        let code = syntheticCode()
        #expect(code != syntheticCode())
        _ = try Pairing(server: server, code: code)
        for good in ["https://[::1]:8443", "https://server.example.test/prefix-2/v1/", "https://127.0.0.1:7777"] {
            _ = try Pairing(server: good, code: code)
        }
        for bad in ["http://host", "https://user:pw@host", "https://host?key",
                    "https://host:", "https://host:0", "https://host:99999", "https://bad..test",
                    "https://host.invalid/prefix@user", "https://[::1]evil", "https://-host.invalid",
                    "https://host#frag", "https://host/../evil", "https://host/%2F", "https://"] {
            #expect(throws: (any Error).self) { _ = try Pairing(server: bad, code: code) }
        }
        for bad in [String(code.dropLast()), code + "=", "ct1." + String(repeating: "B", count: 43)] {
            #expect(throws: (any Error).self) { _ = try Pairing(server: server, code: bad) }
        }
    }

    @Test
    func testClipValidation() throws {
        #expect(throws: (any Error).self) { _ = try Clip(kind: .text, payload: Data()) }
        #expect(throws: (any Error).self) { _ = try Clip(kind: .text, payload: Data([255])) }
        #expect(throws: (any Error).self) { _ = try Clip(kind: .text, payload: Data([65, 0, 66])) }
        #expect(throws: (any Error).self) { _ = try Clip(kind: .text, payload: Data(repeating: 65, count: Limits.payload + 1)) }
        #expect(throws: (any Error).self) { _ = try Clip(kind: .png, payload: Data(repeating: 0, count: 64)) }
        let vectors = try Vectors.load()
        var bomb = try #require(vectors.items.first(where: { $0.kind == 2 })).payloadBase64
        bomb[16] = 255
        #expect(throws: (any Error).self) { _ = try Clip(kind: .png, payload: bomb) }
    }

    @Test
    func testHistoryDeduplicationCountAgeAndEncryptedByteBounds() throws {
        let now = Date()
        var history = History()
        for index in 0...55 {
            let clip = try Clip(kind: .text, payload: Data(String(index).utf8))
            let first = history.insert(clip, now: now)
            #expect(history.insert(clip, now: now) == first)
        }
        #expect(history.rows.count == 50)
        history.prune(now: now.addingTimeInterval(Limits.age))
        #expect(history.rows.isEmpty)
        for char in UInt8(65)...69 {
            history.insert(try Clip(kind: .text, payload: Data(repeating: char, count: Limits.payload)), now: now)
        }
        #expect(history.rows.count == 4)
    }

    @Test
    func testSnapshotRejectsMalformedOrOversizedRecords() throws {
        let vectors = try Vectors.load()
        let valid = vectors.items[0].id
        let now = Date(timeIntervalSince1970: 1234)
        func data(_ id: String, _ size: Int = 30, _ count: Int = 1) throws -> Data {
            let row: [String: Any] = ["id": id, "createdAt": 1234000, "size": size]
            return try JSONSerialization.data(withJSONObject: ["items": Array(repeating: row, count: count)])
        }
        #expect(try Metadata.decodeList(data(valid), now: now).count == 1)
        #expect(try Metadata.decodeList(data(valid), now: now.addingTimeInterval(Limits.age)).count == 0)
        for id in ["../other", valid.uppercased(), valid.replacingOccurrences(of: "4677", with: "3677")] {
            #expect(throws: (any Error).self) { _ = try Metadata.decodeList(data(id), now: now) }
        }
        #expect(throws: (any Error).self) { _ = try Metadata.decodeList(data(valid, 30, 2), now: now) }
        #expect(throws: (any Error).self) { _ = try Metadata.decodeList(data(valid, 29), now: now) }
        #expect(throws: (any Error).self) { _ = try Metadata.decodeList(data(valid, Limits.maxEnvelope + 1), now: now) }
        #expect(throws: (any Error).self) { _ = try Metadata.decodeList(Data(repeating: 32, count: Limits.maxList + 1), now: now) }
    }

    @Test
    @MainActor func testManualClipboardRoundTripAndIdempotentUpload() async throws {
        let vectors = try Vectors.load()
        let item = vectors.items[1]
        let code = try Pairing(server: server, code: EnrollmentVector.load().deviceCode)
        let board = FakeBoard(try Clip(kind: .text, payload: Data("local".utf8)))
        let desk = Desk(board: board)
        var puts = [Data]()
        var putIDs = [String]()
        var deleted = false
        let relay = Relay(pairing: code) { request, limit in
            #expect(request.value(forHTTPHeaderField: "Authorization") == "Bearer " + code.token)
            #expect(request.url!.absoluteString.hasPrefix(self.server + "v1/clips"))
            #expect(!(request.httpShouldHandleCookies))
            switch request.httpMethod {
            case "PUT":
                #expect(request.value(forHTTPHeaderField: "Content-Type") == "application/octet-stream")
                let body = try #require(request.httpBody)
                puts.append(body)
                putIDs.append(try #require(request.url?.lastPathComponent))
                if puts.count == 1 { throw Problem.unavailable }
                return (201, Data())
            case "DELETE":
                #expect(request.url?.lastPathComponent == item.id)
                deleted = true
                return (204, Data())
            default:
                if request.url?.lastPathComponent == item.id {
                    #expect(limit == item.size)
                    return (200, item.envelopeBase64)
                }
                #expect(limit == Limits.maxList)
                let row: [String: Any] = ["id": item.id, "createdAt": Int64(Date().timeIntervalSince1970 * 1000), "size": item.size]
                return (200, try JSONSerialization.data(withJSONObject: ["items": [row]]))
            }
        }
        desk.configure(relay)
        try await desk.refresh()
        let row = try #require(desk.remote.first)
        let png = try await desk.preview(row)
        #expect(png.kind == .png)
        #expect(board.reads == 0)
        #expect(board.writes.isEmpty)
        #expect(desk.history.rows.isEmpty)
        try desk.copy(png)
        #expect(board.writes == [png])
        try await desk.delete(row)
        #expect(deleted && desk.remote.isEmpty)
        let id = try await desk.capture()
        #expect(board.reads == 1)
        #expect(puts.isEmpty)
        do { try await desk.send(id); Issue.record("failed request should surface") }
        catch Problem.unavailable {}
        try await desk.send(id)
        try await desk.send(id)
        #expect(puts.count == 2)
        #expect(puts.first == puts.last)
        #expect(putIDs.first == putIDs.last)
        #expect(try code.open(puts[0], id: putIDs[0]) == board.clip)
        desk.configure(nil)
        desk.configure(relay)
        try await desk.send(id)
        #expect(putIDs.first != putIDs.last)
        #expect(desk.history.rows[0].sent)
        desk.clearLocal()
        #expect(desk.history.rows.isEmpty)
    }

    @Test
    func testRedirectOrBadResponseIsNotAccepted() async throws {
        let config = try Pairing(server: server, code: syntheticCode())
        for response in [(302, Data()), (200, Data(repeating: 0, count: Limits.maxList + 1))] {
            let relay = Relay(pairing: config) { _, _ in response }
            do { _ = try await relay.list(); Issue.record("invalid response") }
            catch Problem.invalidResponse {}
        }
    }
}

#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
extension BuferCoreTests {
    @Test
    func testProtectedCodesAndBoundedExcerpt() throws {
        let code = syntheticCode()
        let pairing = try Pairing(server: server, code: code)
        for value in [code, syntheticCode("ct2"), "  ct2.invalid", "  dt2.invalid",
                      "Сообщение: " + syntheticCode("ct2"), try Vectors.load().pairingCode, "Ваша строка: \(code)!", "\n\t\(code)\r\n", "ct1.invalid \(code)"] {
            let clip = try Clip(kind: .text, payload: Data(value.utf8))
            #expect(throws: Problem.concealed) { try clip.checkForSecret() }
            #expect(throws: (any Error).self) { _ = try pairing.seal(clip, id: UUID().uuidString.lowercased()) }
        }
        let text = "Видимый текст\u{202E}\t\n" + String(repeating: "😎", count: 300)
        let clip = try Clip(kind: .text, payload: Data(text.utf8))
        let excerpt = Excerpt(clip)
        #expect(excerpt.needsReview)
        #expect(excerpt.text.count <= 85)
        #expect(!(excerpt.text.contains("\u{202E}")))
        #expect(!(excerpt.text.contains("\u{FFFD}")))
        #expect(clip.payload == Data(text.utf8))
        let plain = try Clip(kind: .text, payload: Data("Привет".utf8))
        #expect(!(Excerpt(plain).needsReview))
        #expect(Excerpt(plain).text == "Привет")
    }

    @Test
    func testOnlyOneStillPNG() throws {
        let png = try #require(Vectors.load().items.first { $0.kind == 2 }).payloadBase64
        _ = try Clip(kind: .png, payload: png)
        #expect(throws: (any Error).self) { _ = try Clip(kind: .png, payload: png + png) }
        var oversizedChunk = png
        oversizedChunk[33] = 0xff
        #expect(throws: (any Error).self) { _ = try Clip(kind: .png, payload: oversizedChunk) }
        var animated = png
        animated.insert(contentsOf: [0,0,0,0,97,99,84,76,0,0,0,0], at: 33)
        #expect(throws: (any Error).self) { _ = try Clip(kind: .png, payload: animated) }
    }

    @Test
    @MainActor func testExplicitLocalSaveDoesNotWriteClipboardAndSurvivesServerDeletion() async throws {
        let vectors = try Vectors.load()
        let input = vectors.items[0]
        let code = try Pairing(server: server, code: EnrollmentVector.load().deviceCode)
        let board = FakeBoard(try Clip(kind: .text, payload: Data("local".utf8)))
        let desk = Desk(board: board)
        let now = Int64(Date().timeIntervalSince1970 * 1000)
        let metadata: [String: Any] = ["id": input.id, "size": input.size, "createdAt": now]
        let list = try JSONSerialization.data(withJSONObject: ["items": [metadata]])
        desk.configure(Relay(pairing: code) { request, _ in
            if request.httpMethod == "DELETE" { return (204, Data()) }
            return (200, request.url?.lastPathComponent == input.id ? input.envelopeBase64 : list)
        })
        try await desk.refresh()
        let row = try #require(desk.remote.first)
        let preview = try await desk.preview(row)
        #expect(desk.history.rows.isEmpty)
        let saved = try desk.save(preview, from: row)
        #expect(try desk.save(preview, from: row) == saved)
        #expect(desk.history.rows.count == 1)
        #expect(desk.history.rows.first?.sent == true)
        try await desk.delete(row)
        #expect(desk.remote.isEmpty)
        #expect(desk.history.rows.first?.clip == preview)
        #expect(desk.history.rows.first?.sent == false)
        #expect(throws: (any Error).self) { _ = try desk.save(preview, from: row) }
        #expect(board.reads == 0)
        #expect(board.writes.count == 0)
    }
}

extension BuferCoreTests {
    @Test
    func testV2EnrollmentUsesDerivedProofAndOnePerDeviceKey() async throws {
        let fixture = try EnrollmentVector.load()
        let enrollment = try Enrollment(server: server, invitation: fixture.invitationCode, random: Data(64..<96))
        var sent = [Data]()
        let transport: Relay.Transport = { request, _ in
            #expect(request.httpMethod == "PUT")
            #expect(request.url?.absoluteString == self.server + "v1/device")
            #expect(request.value(forHTTPHeaderField: "Content-Type") == "application/octet-stream")
            #expect(request.value(forHTTPHeaderField: "Authorization") == "Bearer " + fixture.invitationBearer)
            #expect(!(request.httpShouldHandleCookies))
            let body = try #require(request.httpBody)
            #expect(body == Data(fixture.deviceDigestHex.utf8))
            sent.append(body)
            if sent.count == 1 { throw Problem.unavailable }
            return (204, Data())
        }
        do { _ = try await enrollment.activate(perform: transport); Issue.record("Must report network loss") }
        catch Problem.unavailable {}
        let device = try await enrollment.activate(perform: transport)
        #expect(sent.first == sent.last)
        #expect(device.code == fixture.deviceCode)
        #expect(device.token == fixture.deviceBearer)
        #expect(device.fingerprint == String(fixture.deviceDigestHex.prefix(12)))
        let other = try Enrollment(server: server, invitation: fixture.invitationCode)
        let first = try await other.activate { _, _ in (201, Data()) }
        #expect(first.fingerprint != device.fingerprint)
        let original = try Clip(kind: .text, payload: Data("Привет".utf8))
        let id = UUID().uuidString.lowercased()
        #expect(try device.open(first.seal(original, id: id), id: id) == original)
    }

    @Test
    func testOnlyCanonicalDistinctV2SecretsAccepted() throws {
        let fixture = try EnrollmentVector.load()
        let first = String(fixture.invitationCode.split(separator: ".")[1])
        for bad in [fixture.deviceCode, try Vectors.load().pairingCode, "ct2.\(first).\(first)",
                    "ct2.\(first)." + String(repeating: "B", count: 43),
                    fixture.invitationCode + "=", fixture.invitationCode + "."] {
            #expect(throws: (any Error).self) { _ = try Enrollment(server: server, invitation: bad) }
        }
        #expect(throws: (any Error).self) { _ = try Pairing(server: server, code: fixture.invitationCode) }
        #expect(throws: (any Error).self) { _ = try Pairing(server: server, code: "dt2.\(first).\(first)") }
        #expect(throws: (any Error).self) { _ = try Enrollment(server: server + fixture.invitationCode, invitation: fixture.invitationCode) }
    }
}

extension BuferCoreTests {
    @Test
    @MainActor func testExpiredRemoteItemDoesNotLeaveLocalCopyMarkedSent() async throws {
        let config = try Pairing(server: server, code: syntheticCode())
        let now = Date()
        let id = UUID().uuidString.lowercased()
        let clip = try Clip(kind: .text, payload: Data("Save near expiry".utf8))
        let age = Int64(now.addingTimeInterval(-Limits.age + 120).timeIntervalSince1970 * 1000)
        let data = try config.seal(clip, id: id)
        let entry: [String: Any] = ["id": id, "size": data.count, "createdAt": age]
        let index = try JSONSerialization.data(withJSONObject: ["items": [entry]])
        let board = FakeBoard(clip)
        let desk = Desk(board: board)
        desk.configure(Relay(pairing: config) { request, _ in
            (200, request.url?.lastPathComponent == id ? data : index)
        })
        try await desk.refresh()
        let item = try #require(desk.remote.first)
        let preview = try await desk.preview(item)
        try desk.save(preview, from: item)
        #expect(desk.history.rows.first?.sent == true)
        desk.prune(now: now.addingTimeInterval(121))
        #expect(desk.remote.isEmpty)
        #expect(desk.history.rows.first?.sent == false)
        #expect(desk.history.rows.first?.clip == clip)
        #expect(board.writes.isEmpty)
    }
}
